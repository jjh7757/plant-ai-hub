"""05 비파괴검사의 묶음·촬영·판독·확정 — MES 05 7.7절, 7.8절, 5.4·5.5·5.15절, 6.5절 `qi_nde`·`qi_nde_joint`.

세션 규약은 `mes/core.py` 머리말과 같다(커밋하지 않는다). 이 파일은 `mes.core`를 import하지 않는다.

## 흐름

```
[검사 묶음 새로](nde_batch_create, QI.NDE.READ 또는 QI.NDE.SHOOT) → 검사 기록(검사형태 비파괴검사, 검사방식 검사원, 검사주체 자체) `작성` + qi_nde + 이음 행(판독결과 미판독)
[촬영 기록](nde_shots, QI.NDE.SHOOT)  — 이음마다 필름·영상 번호, 장수, 촬영 일시, 디지털 영상 첨부. 장비 계측기 gauge_valid
[판독](nde_reads, QI.NDE.READ + 7.8절 자격)  — 판독결과(합격·불합격·보류, 일부 검사면 면제), 불합격이면 불량유형★, 지시 위치·크기·수
[묶음 확정](insp_services.insp_confirm → prepare_confirm → apply_joints) — 모든 이음 판독, 이음마다 04 joint_set_inspected(같은 트랜잭션, 거절이면 전체 되돌림)
```

- RT 영상 AI 선판독(AI 09, `nde_ai.py`): 촬영 기록 저장 때 새 영상마다 `qi_nde_ai` 행과 IF-AI-26을 쌓고(`qi.ai_rt_enabled`), 판독 저장은 POP에서 무작위 확인에 뽑힌 영상의
  확대 보기를 열었는지 본다. 묶음 확정 때 `nde_ai.on_confirm`(`insp_services._confirm`)이 엇갈림을 적는다. `qi_nde_joint`의 칸은 바꾸지 않는다.
- 대상 이음은 04 `joint_nde_targets(검사 작업지시, 방법)`의 것만(7.7절 "대상"). 묶음 하나 = 방법 하나, 차수·시점은 섞여도 된다.
- 판독 자격(7.8절): `cert_services.inspector_qualified(판독자, 방법, 검사일)`. 거짓이면 403 `QI_READER_NOT_QUALIFIED`("판독 자격 없음 — {사유}").
  확정 때의 판독 근거 자격·레벨을 `qi_nde.reader_cert_seq`·`reader_level`에 남긴다.
- `qi.nde_media_required`(기본 사용)면 RT·UT 이음은 필름·영상 번호가 있어야 판독을 저장하고, 기록매체가 디지털이면 영상 첨부도 있어야 한다.
- 일부 검사(7.7절): 묶음 `extent_pct`는 서버가 04 요구 범위에서 넣는다. 면제는 그 이음의 요구 범위가 100% 미만일 때만, 확정은 판독한 이음 ≥ 1과 무리별 수(`_check_extent`).
- 항목 줄(검사항목 = 방법) 하나: 항목판정 = 불합격 이음이 있으면 불합격, 아니고 보류면 보류, 아니면 합격. 이음 합격·불합격·면제 수를 요약 칸에(7.7절 ②).
- 정정: 정정중이면 이음의 판독을 다시 넣고 [정정 확정] — 04에 같은 `insp_seq`로 다시 반영(04 7.10절 2의 정정 경로).
- 취소: `insp_cancel`이 `unapply_joints`로 이음마다 `보류`로 다시 넣어 04의 판정을 뺀다(정함).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound

from ..md.models import MdDefectType, MdInspItem
from ..sy.services import env_bool
from ..wo.models import WoWorkorder
from . import insp_services as ins
from . import nde_ai
from .cert_services import inspector_qualified
from .common import Actor, cd, claim, files_in, nm, now, put_files, row, sess, to_date, to_dt
from .models import QiInsp, QiInspGauge, QiInspItem, QiItp, QiItpAct, QiNde, QiNdeJoint

NDE_METHODS = ("RT", "UT", "MT", "PT", "VT")
MEDIA_METHODS = ("RT", "UT")
READ_JUDGES = ("합격", "불합격", "보류", "면제")

__all__ = [
    "nde_batch_create", "nde_batch_update", "nde_shots", "nde_reads", "prepare_confirm", "apply_joints", "unapply_joints", "nde_batch_view",
    "batches_of_wo", "nde_targets", "reader_check", "batch_counts",
]


def _wd():
    from ..wd import services as wd_s

    return wd_s


def _method(insp_item_seq: Any, s: Session) -> MdInspItem:
    it = s.get(MdInspItem, int(insp_item_seq)) if insp_item_seq not in (None, "") else None
    if it is None or it.insp_item_cd not in NDE_METHODS:
        raise Invalid("방법(RT·UT·MT·PT·VT)을 고르십시오.", [FieldError("head", None, "insp_item_seq", "비파괴검사 방법이 아닙니다.")], code="bad_value")
    return it


def nde_targets(wo_seq: int, insp_item_seq: int | None, s: Session) -> list[dict]:
    """04 `joint_nde_targets(작업지시, 방법)` — 검사할 수 있는 이음(대기·보류, 그 차수 용접 완료)."""
    return _wd().joint_nde_targets(wo_seq, insp_item_seq, session=s)


def _act_for(wo: WoWorkorder, method: MdInspItem, s: Session) -> QiItpAct | None:
    """그 작업지시 공정의 ITP 활동 중 검사항목이 이 방법인 것(없으면 None — 포인트 없이 기록만)."""
    from .itp_services import itp_effective, itp_of_plan

    itp = itp_of_plan(wo.plan_seq, s)
    if not itp_effective(itp, s):
        return None
    return s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.is_void == False,  # noqa: E712
                                            QiItpAct.insp_item_seq == method.insp_item_seq, QiItpAct.proc_seq == wo.proc_seq)
                     .order_by(QiItpAct.sort_no)).first()


def _nde(i: QiInsp, s: Session) -> QiNde:
    n = s.get(QiNde, i.insp_seq)
    if n is None:
        raise Conflict("비파괴검사 묶음이 아닙니다.", code="bad_form")
    return n


def _batch(insp_seq: Any, s: Session, *, editable: bool = True) -> tuple[QiInsp, QiNde]:
    i = ins.load(insp_seq, s)
    if nm(i.insp_form, s) != "비파괴검사":
        raise Conflict("비파괴검사 묶음이 아닙니다.", code="bad_form")
    if editable and nm(i.status, s) not in ins.EDITABLE:
        raise Conflict(f"{nm(i.status, s)} 묶음은 고칠 수 없습니다(정정을 먼저 하십시오).", code="not_editable")
    return i, _nde(i, s)


def _joint_rows(i: QiInsp, s: Session) -> list[QiNdeJoint]:
    return list(s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq).order_by(QiNdeJoint.joint_no, QiNdeJoint.repair_rev)))


HUNDRED = Decimal("100")


def required_extent(j: QiNdeJoint, method_seq: int, s: Session) -> Decimal:
    """그 이음·차수·시점의 04 요구 범위(%) — 04 `wd_joint_nde`를 읽기만 한다(`joint_nde_targets`는 대기·보류만 줘서 확정·정정 뒤에는 못 쓴다).
    요구 행을 못 찾으면(요구에 없던 방법) 100으로 본다 — 닫는 쪽(면제 불가)."""
    from ..wd.models import WdJointNde

    v = s.scalars(select(WdJointNde.extent_pct).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == j.repair_rev,
                                                      WdJointNde.insp_item_seq == method_seq, WdJointNde.stage == j.stage)
                  .order_by(WdJointNde.nde_seq.desc())).first()
    return Decimal(v) if v is not None else HUNDRED


def _sync_extent(i: QiInsp, n: QiNde, s: Session) -> None:
    """묶음 범위 칸 = 이음들의 04 요구 범위 중 가장 작은 값(서버가 정한다 — 클라이언트 값은 믿지 않는다)."""
    rows = _joint_rows(i, s)
    n.extent_pct = min((required_extent(j, n.insp_item_seq, s) for j in rows), default=HUNDRED)


def _media_kind(v: Any, s: Session) -> str | None:
    return ins._code("5513", v, s)


def _gauge(gauge_no: str | None, d, s: Session, plant_seq: int, crew_seq: int | None, warnings: list[str]) -> list[dict]:
    if not gauge_no:
        return []
    return ins._gauge_rows([{"gauge_no": gauge_no, "use_role": "NDE 장비"}], d, s,
                           notify_ctx={"where": "비파괴검사", "plant_seq": plant_seq, "crew_seq": crew_seq}, warnings=warnings)


def _busy_joints(s: Session, *, except_insp: int | None = None) -> set[tuple[int, int]]:
    """작성 중·정정 중인 다른 묶음에 든 이음 (joint_seq, repair_rev)."""
    q = (select(QiNdeJoint.joint_seq, QiNdeJoint.repair_rev).join(QiInsp, QiInsp.insp_seq == QiNdeJoint.insp_seq)
         .where(QiInsp.status.in_([cd("5509", "작성", s), cd("5509", "정정중", s)])))
    if except_insp is not None:
        q = q.where(QiNdeJoint.insp_seq != except_insp)
    return {(a, b) for a, b in s.execute(q)}


def nde_batch_create(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[검사 묶음 새로](5.4절): `wo_seq`★, `insp_item_seq`★(방법), `joints`★[{joint_seq, repair_rev?}](04 대상에서, `all: true`면 대상 모두),
    `req_seq`, `std_doc_rev_seq`·`std_text`(절차서), `technique`, `gauge_no`(장비), `media_kind`(5513, 기본 디지털(CR·DR)), `extent_pct`(받아도 쓰지 않는다 — 04 요구 범위 중 가장 작은 값을 서버가 넣는다), `shoot_cust_seq`, `insp_date`(기본 오늘), `result_seq`(POP 열린 실적). 반환 `nde_batch_view`."""
    s = sess(session)
    if actor is not None and not (actor.can(ins.FUNC_READ, s) or actor.can(ins.FUNC_SHOOT, s)):
        raise Forbidden("검사 묶음을 만들 권한(QI.NDE.READ·QI.NDE.SHOOT)이 없습니다.", func_cd=ins.FUNC_READ)
    wo = s.get(WoWorkorder, int(data["wo_seq"])) if data.get("wo_seq") not in (None, "") else None
    if wo is None:
        raise Invalid("작업지시를 고르십시오.", [FieldError("head", None, "wo_seq", "필수 항목입니다.")], code="need_wo")
    method = _method(data.get("insp_item_seq"), s)
    targets = {(t["joint_seq"], t["repair_rev"]): t for t in nde_targets(wo.wo_seq, method.insp_item_seq, s)}
    # 다른 작성 중 묶음에 이미 든 이음은 뺀다
    busy = _busy_joints(s)
    picks = []
    if data.get("all"):
        picks = [t for k, t in targets.items() if k not in busy]
    else:
        for n, x in enumerate(data.get("joints") or []):
            js = int(x["joint_seq"]) if isinstance(x, dict) else int(x)
            rev = x.get("repair_rev") if isinstance(x, dict) else None
            cand = [t for (jj, rr), t in targets.items() if jj == js and (rev in (None, "") or rr == int(rev))]
            if not cand:
                raise Invalid("검사 대상이 아닌 이음입니다(용접 완료·검사 대기인 이음만).", [FieldError("joints", n, "joint_seq", "대상이 아닙니다.")],
                              code="not_target", joint_seq=js)
            if (cand[0]["joint_seq"], cand[0]["repair_rev"]) in busy:
                raise Conflict(f"{cand[0]['joint_no']}은(는) 다른 작성 중 묶음에 들어 있습니다.", code="duplicate")
            picks.append(cand[0])
    if not picks:
        raise Invalid("대상 이음을 하나 이상 고르십시오.", [FieldError("joints", None, "joint_seq", "필수 항목입니다.")], code="QI_NO_TARGET")
    d = ins.resolve_date(data.get("insp_date"), wo=wo, cur=None, actor=actor, s=s)
    warnings: list[str] = []
    gauges = _gauge(data.get("gauge_no"), d, s, wo.plant_seq, actor.crew_seq if actor else None, warnings)
    media = _media_kind(data.get("media_kind"), s) or cd("5513", "디지털(CR·DR)", s)
    extent = min(Decimal(str(t["extent_pct"] or 100)) for t in picks)  # 요구 범위는 04가 정한다 — 받은 `extent_pct`는 쓰지 않는다(7.7절)
    act = _act_for(wo, method, s)
    i = ins.insp_new(wo=wo, form="비파괴검사", mode="검사원", stage="해당없음", party="자체", d=d, s=s, actor=actor, act=act,
                     req_seq=int(data["req_seq"]) if data.get("req_seq") else None, inspector_seq=None,
                     result_seq=data.get("result_seq"), repair_rev=max(t["repair_rev"] for t in picks))
    s.add(QiNde(insp_seq=i.insp_seq, insp_item_seq=method.insp_item_seq, std_doc_rev_seq=data.get("std_doc_rev_seq"),
                std_text=(data.get("std_text") or None) and str(data["std_text"])[:100], technique=(data.get("technique") or None) and str(data["technique"])[:100],
                media_kind=media, extent_pct=extent, shoot_cust_seq=data.get("shoot_cust_seq")))
    unjudged = cd("5514", "미판독", s)
    for t in picks:
        s.add(QiNdeJoint(insp_seq=i.insp_seq, joint_seq=t["joint_seq"], repair_rev=t["repair_rev"], joint_no=t["joint_no"], stage=t["stage"],
                         judge=unjudged))
    s.flush()
    if gauges:
        ins.set_gauges(i, gauges, s)
    out = nde_batch_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def nde_batch_update(insp_seq: int, data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """묶음 머리·대상 고치기(05-07 저장, 작성·정정중): `std_doc_rev_seq`, `std_text`, `technique`, `gauge_no`, `media_kind`,
    `shoot_cust_seq`, `insp_date`, `remark`, `add_joints`[{joint_seq, repair_rev?}], `remove_joints`[{joint_seq, repair_rev}](판독 전만)."""
    s = sess(session)
    i, n = _batch(insp_seq, s)
    ins.need(actor, ins.FUNC_READ, s, "검사 묶음을 고칠")
    warnings: list[str] = []
    if data.get("insp_date") or (actor is not None and actor.channel == "POP"):
        i.insp_date = ins.resolve_date(data.get("insp_date"), wo=s.get(WoWorkorder, i.wo_seq), cur=i.insp_date, actor=actor, s=s,
                                       editable=nm(i.status, s) == "작성")
    for k, ln in (("std_text", 100), ("technique", 100)):
        if k in data:
            setattr(n, k, (data[k] or None) and str(data[k])[:ln])
    if "std_doc_rev_seq" in data:
        n.std_doc_rev_seq = data.get("std_doc_rev_seq") or None
    if data.get("media_kind"):
        n.media_kind = _media_kind(data["media_kind"], s) or n.media_kind
    if "shoot_cust_seq" in data:
        n.shoot_cust_seq = data.get("shoot_cust_seq") or None
    if "remark" in data:
        i.remark = (data.get("remark") or None) and str(data["remark"])[:500]
    if "gauge_no" in data:
        g = _gauge(data.get("gauge_no"), i.insp_date, s, i.plant_seq, actor.crew_seq if actor else None, warnings)
        ins.set_gauges(i, g, s)
    if data.get("remove_joints"):
        for x in data["remove_joints"]:
            r = s.get(QiNdeJoint, (i.insp_seq, int(x["joint_seq"]), int(x.get("repair_rev") or 0)))
            if r is None:
                continue
            if nm(r.judge, s) != "미판독" or r.j04_result:
                raise Conflict(f"{r.joint_no}은(는) 판독됐거나 04에 반영돼 뺄 수 없습니다.", code="bad_state")
            s.delete(r)
    if data.get("add_joints"):
        targets = {(t["joint_seq"], t["repair_rev"]): t for t in nde_targets(i.wo_seq, n.insp_item_seq, s)}
        busy = _busy_joints(s, except_insp=i.insp_seq)
        for x in data["add_joints"]:
            js, rev = int(x["joint_seq"]), x.get("repair_rev")
            cand = [t for (jj, rr), t in targets.items() if jj == js and (rev in (None, "") or rr == int(rev))]
            if not cand:
                raise Invalid("검사 대상이 아닌 이음입니다.", [FieldError("joints", None, "joint_seq", "대상이 아닙니다.")], code="not_target")
            t = cand[0]
            if (t["joint_seq"], t["repair_rev"]) in busy:
                raise Conflict(f"{t['joint_no']}은(는) 다른 작성 중 묶음에 들어 있습니다.", code="duplicate")
            if s.get(QiNdeJoint, (i.insp_seq, t["joint_seq"], t["repair_rev"])) is None:
                s.add(QiNdeJoint(insp_seq=i.insp_seq, joint_seq=t["joint_seq"], repair_rev=t["repair_rev"], joint_no=t["joint_no"], stage=t["stage"],
                                 judge=cd("5514", "미판독", s)))
    s.flush()
    if not _joint_rows(i, s):
        raise Invalid("묶음에 이음이 하나 이상 있어야 합니다.", code="QI_NO_TARGET")
    i.repair_rev = max(j.repair_rev for j in _joint_rows(i, s))
    _sync_extent(i, n, s)
    s.flush()
    out = nde_batch_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def nde_shots(insp_seq: int, rows: list[dict], *, actor: Actor | None = None, result_seq: int | None = None,
              session: Session | None = None) -> dict:
    """[촬영 기록](5.4절, QI.NDE.SHOOT): `rows`[{joint_seq, repair_rev?, media_no, media_cnt, shot_at(기본 지금), files[{name, data_b64}] 또는
    attach_group_seq}]. 촬영자 = 처리하는 사람, `result_seq` = 촬영 실적(POP은 열린 실적). 장비 계측기가 지금 무효면 409 `QI_GAUGE_INVALID`."""
    s = sess(session)
    i, n = _batch(insp_seq, s)
    ins.need(actor, ins.FUNC_SHOOT, s, "촬영을 기록할")
    ins.need_row(actor, ins.FUNC_SHOOT, s.get(WoWorkorder, i.wo_seq), s)
    warnings: list[str] = []
    g = s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)).first()
    if g is not None:
        ins._gauge_rows([{"gauge_no": g.gauge_no, "use_role": g.use_role}], now().date(), s,
                        notify_ctx={"where": "비파괴검사 촬영", "plant_seq": i.plant_seq, "crew_seq": actor.crew_seq if actor else None},
                        warnings=warnings)
    errs = Errors()
    t0 = now()
    done = 0
    for k, x in enumerate(rows or []):
        r = _jrow(i, x, s)
        if r is None:
            errs.add("rows", k, "joint_seq", "이 묶음의 이음이 아닙니다.")
            continue
        if r.j04_result and nm(i.status, s) == "작성":
            errs.add("rows", k, "joint_seq", "이미 04에 반영된 이음입니다.")
            continue
        media_no = str(x.get("media_no") or "").strip() or r.media_no
        if not media_no:
            errs.add("rows", k, "media_no", "필름·영상 번호를 넣으십시오.")
            continue
        r.media_no = media_no[:50]
        r.media_cnt = int(x["media_cnt"]) if x.get("media_cnt") not in (None, "") else (r.media_cnt or len(media_no.split(",")))
        r.shot_at = to_dt(x.get("shot_at"), "촬영 일시", field="shot_at", block="rows") or t0
        r.shot_by = actor.worker_seq if actor else r.shot_by
        grp = x.get("attach_group_seq") or r.attach_group_seq
        grp = put_files(x.get("files"), group=int(grp) if grp else None, grade=i.sec_grade, table="qi_nde_joint", seq=i.insp_seq, s=s)
        if grp:
            r.attach_group_seq = int(grp)
        nde_ai.enqueue_new_images(i, n, r, s)  # AI 09: RT면 새 영상마다 선판독 요청 IF-AI-26(설정이 꺼져 있으면 아무것도 안 한다)
        n.shoot_from = min(n.shoot_from or r.shot_at, r.shot_at)
        n.shoot_to = max(n.shoot_to or r.shot_at, r.shot_at)
        done += 1
    errs.raise_if_any()
    if result_seq:
        n.shoot_result_seq = result_seq
    ins._log(i, "촬영", s, actor, changes=[{"field": "shots", "before": None, "after": done}])
    s.flush()
    out = nde_batch_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def _jrow(i: QiInsp, x: dict, s: Session) -> QiNdeJoint | None:
    if not x or x.get("joint_seq") in (None, ""):
        return None
    js = int(x["joint_seq"])
    if x.get("repair_rev") not in (None, ""):
        return s.get(QiNdeJoint, (i.insp_seq, js, int(x["repair_rev"])))
    return s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.joint_seq == js)
                     .order_by(QiNdeJoint.repair_rev.desc())).first()


def reader_check(worker_seq: int | None, method_seq: int, d, s: Session) -> dict:
    """7.8절 판독 자격. 거짓이면 403 `QI_READER_NOT_QUALIFIED`("판독 자격 없음 — {사유}")."""
    if not worker_seq:
        raise Forbidden("판독자(작업자)가 없습니다.", code="QI_READER_NOT_QUALIFIED")
    q = inspector_qualified(worker_seq, method_seq, d, session=s)
    if not q["ok"]:
        raise Forbidden(f"판독 자격 없음 — {q['message']}", code="QI_READER_NOT_QUALIFIED", detail={"message": q["message"]})
    return q


def _defect(v: Any, s: Session) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, int) or (isinstance(v, str) and v.isdigit()):
        d = s.get(MdDefectType, int(v))
        if d is not None:
            return d.defect_type_seq
    d = s.scalars(select(MdDefectType).where((MdDefectType.defect_type_cd == str(v)) | (MdDefectType.defect_type_name == str(v)))).first()
    return d.defect_type_seq if d else None


def nde_reads(insp_seq: int, rows: list[dict], *, actor: Actor | None = None, result_seq: int | None = None,
              session: Session | None = None) -> dict:
    """[판독](P05-05·05-07, QI.NDE.READ + 7.8절 자격): `rows`[{joint_seq, repair_rev?, judge★(합격·불합격·보류, 범위 < 100%면 면제도),
    defect_type_seq 또는 defect_type_cd(불합격이면★), ind_location, ind_size_mm, ind_cnt, note}]. 이음 행만 바꾼다 — 04 반영은 묶음 확정 때(5.5절 ③)."""
    s = sess(session)
    i, n = _batch(insp_seq, s)
    ins.need(actor, ins.FUNC_READ, s, "판독할")
    method = s.get(MdInspItem, n.insp_item_seq)
    reader = actor.worker_seq if actor else None
    if actor is not None and actor.who is not None:
        reader_check(reader, n.insp_item_seq, now().date(), s)
    need_media = env_bool("qi.nde_media_required", True, session=s) and method.insp_item_cd in MEDIA_METHODS
    digital = nm(n.media_kind, s) in ("디지털(CR·DR)", "전자기록(UT)")
    errs = Errors()
    t = now()
    for k, x in enumerate(rows or []):
        r = _jrow(i, x, s)
        if r is None:
            errs.add("rows", k, "joint_seq", "이 묶음의 이음이 아닙니다.")
            continue
        jname = nm(ins._code("5514", x.get("judge"), s, allowed=READ_JUDGES), s)
        if jname is None:
            errs.add("rows", k, "judge", "판독결과(합격·불합격·보류)를 고르십시오.")
            continue
        if jname == "면제" and required_extent(r, n.insp_item_seq, s) >= HUNDRED:
            errs.add("rows", k, "judge", f"{r.joint_no}: 요구 범위가 100%인 이음은 면제할 수 없습니다(면제는 요구 범위 100% 미만에서 뽑히지 않은 이음만).")
            continue
        if need_media and jname != "면제":
            if not r.media_no:
                errs.add("rows", k, "media_no", f"{r.joint_no}: 촬영 기록(필름·영상 번호)이 먼저입니다.")
                continue
            if digital and not files_in(r.attach_group_seq, s):
                errs.add("rows", k, "attach_group_seq", f"{r.joint_no}: 디지털 영상 첨부가 먼저입니다.")
                continue
        if actor is not None and actor.channel == "POP" and jname != "면제":  # AI 09 5.3절 무작위 확인(AI 표시가 있는 POP에서만)
            lack = nde_ai.check_zoom(i.insp_seq, r.joint_seq, r.repair_rev, r.joint_no, s)
            if lack:
                errs.add("rows", k, "judge", lack)
                continue
        dt = _defect(x.get("defect_type_seq") or x.get("defect_type_cd"), s)
        if jname == "불합격" and dt is None:
            errs.add("rows", k, "defect_type_seq", "불합격이면 불량유형은 필수입니다.")
            continue
        size = x.get("ind_size_mm")
        try:
            size = Decimal(str(size)) if size not in (None, "") else None
        except InvalidOperation:
            errs.add("rows", k, "ind_size_mm", "크기는 숫자입니다.")
            continue
        r.judge = cd("5514", jname, s)
        r.defect_type_seq = dt if jname == "불합격" else None
        r.ind_location = (x.get("ind_location") or None) and str(x["ind_location"])[:100]
        r.ind_size_mm = size
        r.ind_cnt = int(x["ind_cnt"]) if x.get("ind_cnt") not in (None, "") else None
        r.note = (x.get("note") or None) and str(x["note"])[:200]
        r.read_by, r.read_at = reader, t
        if result_seq:
            r.read_result_seq = result_seq
    errs.raise_if_any()
    if reader:
        n.reader_seq = reader
    ins._log(i, "판독", s, actor, changes=[{"field": "reads", "before": None, "after": len(rows or [])}])
    s.flush()
    return nde_batch_view(i.insp_seq, session=s)


def batch_counts(i: QiInsp, s: Session) -> dict:
    out = {"합격": 0, "불합격": 0, "보류": 0, "면제": 0, "미판독": 0}
    for j in _joint_rows(i, s):
        out[nm(j.judge, s) or "미판독"] = out.get(nm(j.judge, s) or "미판독", 0) + 1
    return out


def _check_extent(rows: list[QiNdeJoint], n: QiNde, s: Session) -> None:
    """일부 검사의 면제 검사(7.7절 "일부 검사"): 판독된 이음이 하나 이상, 면제는 그 이음의 04 요구 범위가 100% 미만인 것만, 같은 (시점, 요구 범위)
    무리마다 판독한 이음 수 ≥ 올림(무리 크기 × 요구 범위 / 100). 7.7절은 뽑는 방식(같은 용접사·같은 날 …)을 정하지 않아 수만 본다(12절)."""
    from math import ceil

    if not any(nm(j.judge, s) != "면제" for j in rows):
        raise Conflict("판독한 이음이 하나도 없는 묶음은 확정할 수 없습니다(전부 면제).", code="no_read_joint")
    bad, groups = [], {}
    for j in rows:
        req = required_extent(j, n.insp_item_seq, s)
        ex = nm(j.judge, s) == "면제"
        if ex and req >= HUNDRED:
            bad.append(j.joint_no)
        g = groups.setdefault((j.stage, req), [0, 0])
        g[0] += 1
        g[1] += 0 if ex else 1
    if bad:
        raise Conflict("요구 범위가 100%인 이음은 면제할 수 없습니다: " + ", ".join(bad[:10]), code="exempt_not_allowed", joints=bad)
    for (stage, req), (total, read) in groups.items():
        need = max(1, ceil(Decimal(total) * req / HUNDRED))
        if read < need:
            raise Conflict(f"요구 범위 {format(req.normalize(), 'f')}% 무리({total}개)는 {need}개 이상 판독해야 합니다(지금 {read}개).", code="extent_short",
                           need=need, read=read, total=total)


def prepare_confirm(i: QiInsp, actor: Actor | None, s: Session) -> list[str]:
    """묶음 확정의 조건과 항목 줄(7.7절 "묶음 확정" ②): 모든 이음 판독, 판독 자격(확정 때 값을 남김), 항목 줄 하나(방법) + 이음 수 요약."""
    n = _nde(i, s)
    rows = _joint_rows(i, s)
    if not rows:
        raise Invalid("묶음에 이음이 없습니다.", code="QI_NO_TARGET")
    left = [j.joint_no for j in rows if nm(j.judge, s) == "미판독"]
    if left:
        raise Conflict(f"판독하지 않은 이음이 있습니다: {', '.join(left[:10])}" + (f" 외 {len(left) - 10}" if len(left) > 10 else ""),
                       code="unread", joints=left)
    _check_extent(rows, n, s)
    reader = (actor.worker_seq if actor and actor.worker_seq else None) or n.reader_seq or max((j.read_by or 0 for j in rows), default=0) or None
    q = reader_check(reader, n.insp_item_seq, i.insp_date, s)
    n.reader_seq, n.reader_cert_seq, n.reader_level = reader, q["cert_seq"], q["level"]
    i.inspector_seq = reader
    c = batch_counts(i, s)
    judge = ins.judge_of(["불합격" if c["불합격"] else None, "보류" if c["보류"] else None, "합격"])
    method = s.get(MdInspItem, n.insp_item_seq)
    ins.set_items(i, [{"insp_item": method, "result_value": f"{c['합격']}/{c['불합격']}/{c['면제']}"[:50], "item_judge": cd("6034", judge, s),
                       "joint_pass": c["합격"], "joint_fail": c["불합격"], "joint_exempt": c["면제"], "note": None, "sort_no": 1}], s)
    return []


def _call_04(i: QiInsp, n: QiNde, j: QiNdeJoint, verdict: str, s: Session) -> dict:
    return _wd().joint_set_inspected(j.joint_seq, {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_item_seq": n.insp_item_seq,
                                                   "insp_date": i.insp_date, "repair_rev": j.repair_rev, "stage": j.stage}, verdict, session=s)


def _open_repair_of(j: QiNdeJoint, res: dict) -> dict | None:
    """04가 돌려준 `open_repair`(앞 차수 판정이 바뀌었는데 뒤 차수 보수가 `대기`로 열려 있음)를 응답용으로. 부적합 쪽이 `joint_cancel_repair`로 닫는다."""
    o = res.get("open_repair")
    return {"joint_seq": j.joint_seq, "joint_no": j.joint_no, **o} if o else None


def apply_joints(i: QiInsp, s: Session) -> list[dict]:
    """이음마다 04 `joint_set_inspected`(같은 트랜잭션, 7.7절 ①). 하나라도 거절(`ok` 거짓)이면 409 `joint_rejected`(`detail.rejected[]`) — 확정 전체를 되돌린다.
    반환: 04가 알려 준 `open_repair`들(`insp_confirm`이 응답의 `open_repair`·`warnings`로 올린다)."""
    n = _nde(i, s)
    rejected, opens = [], []
    for j in _joint_rows(i, s):
        res = _call_04(i, n, j, nm(j.judge, s), s)
        if not res.get("ok"):
            rejected.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "code": res.get("code"), "message": res.get("message")})
            continue
        j.j04_result = (res.get("to_status_name") or res.get("to_status") or "")[:20]
        o = _open_repair_of(j, res)
        if o:
            opens.append(o)
    if rejected:
        raise Conflict("04가 이음 판정 반영을 거절해 확정하지 않았습니다: " + ", ".join(f"{r['joint_no']}({r['code']})" for r in rejected),
                       code="joint_rejected", rejected=rejected)
    s.flush()
    return opens


def unapply_joints(i: QiInsp, s: Session) -> list[dict]:
    """취소(7.5절): 04에 반영한 이음마다 같은 `insp_seq`로 `보류`를 다시 넣어 판정을 뺀다(그 요구는 다시 검사 대상). 04가 하나라도 거절
    (`repair_started` 등)하면 409 `joint_rejected` — 취소 전체가 되돌아간다(확정 때와 같다). 반환: 04가 알려 준 `open_repair`들."""
    n = _nde(i, s)
    nde_ai.clear_mismatch(i, s)
    rejected, opens = [], []
    for j in _joint_rows(i, s):
        if not j.j04_result:
            continue
        res = _call_04(i, n, j, "보류", s)
        if not res.get("ok"):
            rejected.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "code": res.get("code"), "message": res.get("message")})
            continue
        j.j04_result = f"취소:{res.get('to_status_name') or ''}"[:20]
        o = _open_repair_of(j, res)
        if o:
            opens.append(o)
    if rejected:
        raise Conflict("04가 이음 판정 되돌리기를 거절해 취소하지 않았습니다: " + ", ".join(f"{r['joint_no']}({r['code']})" for r in rejected),
                       code="joint_rejected", rejected=rejected)
    s.flush()
    return opens


def open_repair_warnings(opens: list[dict]) -> list[str]:
    return [f"{o['joint_no']}: 앞 차수 판정이 바뀌었는데 뒤 차수 보수(R{o.get('repair_rev')})가 대기로 열려 있습니다 — 부적합 쪽에서 닫으십시오." for o in opens]


# ================================================================ 보기


def nde_batch_view(insp_seq: int, *, session: Session | None = None) -> dict:
    """묶음 한 건(5.4·5.15절): 머리(`insp_row` + qi_nde 칸 + 방법·매체·판독 레벨 이름, 장비, 이음 범위, 판정 수)와 `joints[]`."""
    s = sess(session)
    i = ins.load(insp_seq, s)
    n = _nde(i, s)
    m = s.get(MdInspItem, n.insp_item_seq)
    head = ins.insp_row(i, s)
    head.update({k: v for k, v in row(n).items() if k != "insp_seq"})
    g = s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)).first()
    from .common import worker_name

    head.update(method_cd=m.insp_item_cd if m else None, method_name=m.insp_item_name if m else None, media_kind_name=nm(n.media_kind, s),
                reader_level_name=nm(n.reader_level, s), reader_name=worker_name(n.reader_seq, s), gauge_no=g.gauge_no if g else None,
                gauge_valid=g.valid_at_use if g else None, gauge_due=g.due_date_at_use if g else None)
    joints = []
    defects = {d.defect_type_seq: d.defect_type_name for d in s.scalars(select(MdDefectType))}
    for j in _joint_rows(i, s):
        d = row(j)
        d.update(judge_name=nm(j.judge, s), stage_name=nm(j.stage, s), defect_type_name=defects.get(j.defect_type_seq),
                 read_by_name=worker_name(j.read_by, s), shot_by_name=worker_name(j.shot_by, s), files=files_in(j.attach_group_seq, s),
                 rev_text=f"R{j.repair_rev}")
        joints.append(d)
    nde_ai.attach_to_joints(i.insp_seq, joints, s)  # 선판독 칸·정렬 순번(AI 09 5.2절). 판정 칸과 별개의 참고 값이다
    nos = [j["joint_no"] for j in joints]
    head["joint_range"] = joint_range(nos)
    head["counts"] = batch_counts(i, s)
    head["joint_cnt"] = len(joints)
    return {"head": head, "joints": joints}


def joint_range(nos: list[str]) -> str:
    """이음번호 목록 → "HPEV-CW-001 ~ HPEV-CW-030 (30)" 꼴(정함)."""
    if not nos:
        return ""
    ss = sorted(nos)
    return ss[0] if len(ss) == 1 else f"{ss[0]} ~ {ss[-1]} ({len(ss)})"


def batches_of_wo(wo_seq: int, s: Session) -> list[dict]:
    """그 작업지시의 묶음(취소 제외, 최근 순): 검사번호, 방법, 이음 범위, 상태, 판독자, 판정 수."""
    out = []
    form = cd("5512", "비파괴검사", s)
    for i in s.scalars(select(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.insp_form == form, QiInsp.status != cd("5509", "취소", s))
                       .order_by(QiInsp.insp_seq.desc())):
        v = nde_batch_view(i.insp_seq, session=s)["head"]
        out.append({k: v.get(k) for k in ("insp_seq", "insp_no", "status", "status_name", "method_cd", "method_name", "joint_range", "joint_cnt",
                                          "counts", "reader_name", "reader_level_name", "judge_name", "insp_date", "media_kind_name", "gauge_no")})
    return out
