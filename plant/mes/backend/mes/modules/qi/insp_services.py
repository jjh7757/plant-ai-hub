"""05 검사 기록 — MES 05 7.5절(상태·판정·정정), 7.6절(자주·순회와 초·중·종), 7.4절(입회확인 기록), 6.5절 `qi_insp`·`qi_insp_item`·`qi_insp_gauge`·`qi_insp_log`.

세션 규약은 `mes/core.py` 머리말과 같다(커밋하지 않는다). 거절은 `plant_common.errors`(코드는 `code`). 이 파일은 `mes.core`를 import하지 않는다.
비파괴검사 묶음(`nde_services`)·수압시험(`hydro_services`)은 이 파일의 만들기·확정·정정·취소를 같이 쓴다.

## 상태 (5509, 4.3절)

```
(저장) 작성 ─[확정]→ 확정(IF-MES-07 순번 1) ─[정정]→ 정정중 ─[정정 확정]→ 확정(같은 번호, correct_cnt + 1, IF-MES-07 순번 + 1)
작성 ─[삭제]→ 행을 지움(번호는 다시 쓰지 않음).   확정 ─[취소](QI.CORRECT, 사유★)→ 취소(IF-MES-07 항목 0줄)
```

## 확정의 한 트랜잭션 (7.5절)

조건 → 판정 계산 → (비파괴검사면 이음마다 04 `joint_set_inspected`, 거절이면 전체 되돌림) → 상태 `확정` → 포인트 실행 `완료`(`point_complete`) →
요청 갱신(`req_mark_done`) → IF-MES-07(`outbound.enqueue_insp`) → `qi_insp_log` → 불합격이면 `QI-REJECT`와 부적합 자동 초안(`ncr_create(…, "초안")`).

- 조건: 항목 하나 이상(서류검토는 항목 없이 머리 판정으로 — 정함), 모든 항목판정, 검사자(자체) 또는 입회자(외부), 쓴 계측기가 모두 검사일에 유효
  (`gauge_valid`, 막음은 `cl.block_expired`), 자주·순회·검사원 공정검사·수압은 그 공정의 필수 검사항목(공정별검사항목의 **그 검사주체 줄**)이 모두 있다(7.6절, 비파괴 묶음은 그 방법만 — 12절).
  입회확인 기록은 이음·수압 처리를 다시 하지 않는다(원 기록의 것). 확정은 저장점 안에서 돌아 거절이면 중간 쓰기가 남지 않는다.
- 판정: 항목 중 하나라도 불합격 → 불합격, 아니고 보류 → 보류, 모두 합격 → 합격.
- 정정 확정: `trv_reopen_for_insp`(7.17절), 이 기록을 가리키는 확정 입회확인 기록에 "자체 정정됨 — 입회자 재확인 필요" 표시와 `QI-WITNESS-RECHECK`(7.4절).
- 검사일(`resolve_date`)·행 조건(`need_row`)·부적합이 붙은 검사의 취소(`ncr_state`)는 12절 2026-12-10 행.
- 부적합 자동 초안은 `nc.services.ncr_create`를 **`_ncr_draft` 한 곳에서만** 부른다. 거절(`NcReject`)이면 경고와 품질책임자 알림(`NC-DRAFT`)을 남기고
  확정은 그대로다(검사 기록은 사실이다). 확정 뒤 `nc.services.ncr_on_inspected`(재검사 판정 반영), 정정 확정·취소 뒤 `ncr_on_insp_corrected`
  (불합격이 아니게 된 부적합을 `부적합아님`으로 닫음)를 부른다 — 05 부적합 구현(2026-12-10).

## 기능 권한 (8.2절)

| 기록 | 입력·확정 |
|---|---|
| 자주검사 | `QI.SELF`(+ POP은 그 실적에 든 사람 — `pop/insp.py`가 본다) |
| 순회·검사원(공정검사·서류검토) | `QI.INSPECT` |
| 비파괴검사 | 촬영 `QI.NDE.SHOOT`, 판독·확정 `QI.NDE.READ` |
| 수압시험 | `QI.HYDRO` |
| 입회확인 | `QI.WITNESS.PROXY`(`request_services.witness_save`가 보고 훅을 부른다) |
| 정정 | 검사자 본인은 확정 뒤 `qi.correct_days` 안에 그 입력 기능으로, 그 밖은 `QI.CORRECT` |
| 취소 | `QI.CORRECT`(품질책임자) |
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound

from ..md.models import MdDefectType, MdInspItem, MdWorker
from ..md.services import md_proc_insp_items
from ..sy.services import env_int, next_no
from ..wo.models import WoWorkorder
from . import point_services as ps
from .common import (
    PARTY_COLS, Actor, cd, claim, files_in, free_witness_remark, free_witness_text, group_users, leader_user, nm, notify, now, put_files, row,
    sess, to_date,
)
from .models import QiInsp, QiInspGauge, QiInspItem, QiInspLog, QiItp, QiItpAct, QiItpPointRun, QiNde, QiNdeJoint, QiHydro, QiHydroStep

log = logging.getLogger("mes.qi")

FUNC_SELF, FUNC_INSPECT, FUNC_CORRECT = "QI.SELF", "QI.INSPECT", "QI.CORRECT"
FUNC_SHOOT, FUNC_READ, FUNC_HYDRO, FUNC_PROXY = "QI.NDE.SHOOT", "QI.NDE.READ", "QI.HYDRO", "QI.WITNESS.PROXY"
EDITABLE = ("작성", "정정중")
STAGE3 = ("초물", "중물", "종물")
JUDGES = ("합격", "불합격", "보류")

__all__ = [
    "insp_save", "insp_confirm", "insp_correct", "insp_cancel", "insp_delete", "insp_new", "insp_row", "insp_logs", "input_func",
    "judge_of", "witness_confirm_hook", "load", "self_check_save",
]


# ================================================================ 도우미


def load(insp_seq: Any, s: Session) -> QiInsp:
    i = s.get(QiInsp, int(insp_seq)) if insp_seq not in (None, "") else None
    if i is None:
        raise NotFound("없는 검사 기록입니다. 다시 조회하십시오.", code="not_found")
    return i


def _code(major: str, v: Any, s: Session, *, allowed: tuple[str, ...] | None = None) -> str | None:
    """7자리 코드값 또는 이름 → 코드값. 없는 값·허용 밖이면 None."""
    if v in (None, ""):
        return None
    t = str(v).strip()
    name = nm(t, s) if (len(t) == 7 and t.isdigit()) else t
    if not name or (allowed and name not in allowed):
        return None
    try:
        return cd(major, name, s)
    except LookupError:
        return None


def judge_of(names: list[str | None]) -> str | None:
    """7.5절 "판정": 하나라도 불합격 → 불합격, 아니고 보류 → 보류, 모두 합격 → 합격. 비었으면 None."""
    ns = [n for n in names if n]
    if not ns:
        return None
    if "불합격" in ns:
        return "불합격"
    if "보류" in ns:
        return "보류"
    return "합격"


def input_func(i: QiInsp, s: Session) -> str:
    """그 기록의 입력·확정 기능코드(머리말 표)."""
    form, mode = nm(i.insp_form, s), nm(i.mode, s)
    if mode == "입회확인":
        return FUNC_PROXY
    if form == "비파괴검사":
        return FUNC_READ
    if form == "수압시험":
        return FUNC_HYDRO
    if mode == "자주":
        return FUNC_SELF
    return FUNC_INSPECT


def need(actor: Actor | None, func_cd: str, s: Session, what: str) -> None:
    if actor is not None and not actor.can(func_cd, s):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.", func_cd=func_cd)


def _wc_of(wo: WoWorkorder, s: Session) -> int | None:
    """그 작업지시의 워크센터: 작업반이 있으면 그 작업반의 워크센터, 없으면 배분 워크센터."""
    from ..md.models import MdCrew

    c = s.get(MdCrew, wo.crew_seq) if wo.crew_seq else None
    return c.wc_seq if c is not None else wo.disp_wc_seq


def need_row(actor: Actor | None, func_cd: str, wo: WoWorkorder, s: Session) -> None:
    """8.2절 기능 권한의 **행 조건**(2026-12-10). 시스템 호출(`who` 없음)·설치 관리자는 건너뛴다. 위반은 403 `other_crew`.

    - `QI.HYDRO`: 수압시험 기록은 `FOREMAN`이면 그 작업지시의 워크센터 작업반이어야 한다(POP은 단말의 작업반, 관리 화면은 자기가 반장인 작업반).
      `INSPECTOR`·`QAMGR` 그룹에도 들어 있으면 조건이 없다(8.2절 "FOREMAN은 …").
    - `QI.NDE.SHOOT`: 촬영하는 사람은 그 작업지시의 워크센터 작업반 명단(오늘 기준)에 들어 있어야 한다."""
    if actor is None or actor.who is None or func_cd not in (FUNC_HYDRO, FUNC_SHOOT):
        return
    from ..md.models import MdCrew
    from ..md.services import crew_members
    from ..sy.services import effective_groups, is_super

    if is_super(actor.who):
        return
    wc = _wc_of(wo, s)
    if func_cd == FUNC_HYDRO:
        if {g.group_cd for g in effective_groups(actor.worker_seq, session=s)} & {"INSPECTOR", "QAMGR"}:
            return
        mine = {actor.crew_seq} if actor.channel == "POP" else (
            set(s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == actor.worker_seq))) if actor.worker_seq else set())
        mine.discard(None)
        ok = any((c := s.get(MdCrew, x)) is not None and c.wc_seq == wc for x in mine)
        what = "수압시험 워크센터 작업반(반장)이어야 합니다"
    else:
        today = now().date()
        ok = bool(actor.worker_seq) and any(actor.worker_seq in {m["worker_seq"] for m in crew_members(c, today, session=s)}
                                            for c in s.scalars(select(MdCrew.crew_seq).where(MdCrew.wc_seq == wc)))
        what = "비파괴검사 워크센터 작업반 명단에 있어야 합니다"
    if not ok:
        raise Forbidden(f"{func_cd}: {what}(8.2절 행 조건).", func_cd=func_cd, code="other_crew")


def _log(i: QiInsp, event: str, s: Session, actor: Actor | None, *, changes: Any = None, reason: str | None = None,
         seq_no: int | None = None) -> None:
    s.add(QiInspLog(insp_seq=i.insp_seq, event=cd("5522", event, s), changes=json.dumps(changes, ensure_ascii=False, default=str) if changes else None,
                    reason=(reason or None) and reason[:200], seq_no=seq_no, by_user=actor.user_seq if actor else None,
                    by_worker=actor.worker_seq if actor else None, term_seq=actor.term_seq if actor else None, at=now()))
    s.flush()


def _num(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None


def item_auto_judge(it: MdInspItem, value: Any) -> str | None:
    """수치 항목(판정방식 `N`)의 범위 판정(5.3절 "수치 항목은 범위로 판정을 미리 채운다"). 범위가 없거나 값이 숫자가 아니면 None."""
    if (it.judge_kind or "").strip() != "N":
        return None
    v = _num(value)
    if v is None or (it.lower_limit is None and it.upper_limit is None):
        return None
    if it.lower_limit is not None and v < Decimal(it.lower_limit):
        return "불합격"
    if it.upper_limit is not None and v > Decimal(it.upper_limit):
        return "불합격"
    return "합격"


def _act_of(i_or_wo: Any, act_seq: Any, s: Session) -> QiItpAct | None:
    if act_seq in (None, ""):
        return None
    a = s.get(QiItpAct, int(act_seq))
    if a is None or a.is_void:
        raise Invalid("없는 ITP 활동입니다.", [FieldError("head", None, "act_seq", "없는 활동입니다.")], code="bad_value")
    itp = s.get(QiItp, a.itp_seq)
    if itp is None or itp.plan_seq != i_or_wo.plan_seq:
        raise Invalid("다른 생산계획의 ITP 활동입니다.", [FieldError("head", None, "act_seq", "이 작업지시의 ITP 활동이 아닙니다.")], code="bad_value")
    return a


def witness_kind_of(a: QiItpAct | None, party_cd: str, s: Session) -> str | None:
    """활동의 그 주체 포인트(5502) → ERP 입회구분(6033). A·없음이면 None(3.1절)."""
    if a is None:
        return None
    col = {v: k for k, v in PARTY_COLS.items()}.get(nm(party_cd, s) or "")
    kind = nm(getattr(a, col), s) if col else None
    return cd("6033", kind, s) if kind in ("H", "W", "SW", "R") else None


def _gauge_rows(rows: list[dict] | None, d: date, s: Session, *, notify_ctx: dict | None, warnings: list[str]) -> list[dict]:
    """쓴 계측기 확인(7.5절 확정 조건, 5.3절). `gauge_valid`가 막으면(만료·미교정, `cl.block_expired`) 409 `QI_GAUGE_INVALID`. 경고만이면 `warnings`."""
    from ..cl.calib_services import gauge_get
    from ..cl.services import gauge_valid

    out, seen = [], set()
    for n, g in enumerate(rows or []):
        no = str((g or {}).get("gauge_no") or "").strip()
        if not no:
            continue
        if no in seen:
            continue
        seen.add(no)
        gv = gauge_valid(no, d, session=s, notify_ctx=notify_ctx)
        gg = gauge_get(no, session=s)
        if gg is None:
            raise Invalid(f"등록되지 않은 계측기 {no}입니다.", [FieldError("gauges", n, "gauge_no", "없는 계측기입니다.")], code="bad_value")
        if not gv["valid"]:
            if gv["block"]:
                raise Conflict(f"계측기 {no}: {gv['message']} — 쓸 수 없습니다.", code="QI_GAUGE_INVALID",
                               detail={"gauge_no": no, "message": gv["message"],
                                       "due_date": gv["due_date"].isoformat() if gv.get("due_date") else None})
            warnings.append(f"계측기 {no}: {gv['message']}(경고만 — 막기 설정 꺼짐)")
        out.append({"gauge": gg, "gauge_no": no, "valid": bool(gv["valid"]), "due_date": gv.get("due_date"),
                    "use_role": str(g.get("use_role") or "측정")[:30]})
    return out


def set_gauges(i: QiInsp, rows: list[dict], s: Session) -> None:
    for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)):
        s.delete(g)
    s.flush()
    for g in rows:
        s.add(QiInspGauge(insp_seq=i.insp_seq, gauge_seq=g["gauge"].gauge_seq, gauge_no=g["gauge_no"], valid_at_use=g["valid"],
                          due_date_at_use=g["due_date"], use_role=g["use_role"]))
    s.flush()


def op_date(wo: WoWorkorder | None, actor: Actor | None, s: Session) -> date:
    """서버의 오늘 = 조업 기준일(그 작업반의 근무 기준, 못 구하면 달력 날짜). POP이 만드는 기록의 검사일."""
    t = now()
    crew = (actor.crew_seq if actor is not None and actor.crew_seq else None) or (wo.crew_seq if wo is not None else None)
    if crew:
        from ..sy.pop_services import work_date_of

        d = work_date_of(s, crew, t)
        return d if isinstance(d, date) else t.date()
    return t.date()


def resolve_date(v: Any, *, wo: WoWorkorder | None, cur: date | None, actor: Actor | None, s: Session, editable: bool = True,
                 what: str = "검사일", field: str = "insp_date") -> date:
    """기록의 검사일·시험일을 정한다(7.5절, 만료 계측기를 쓰고 검사일을 과거로 넣어 `gauge_valid`를 피하는 길을 닫는다 — 2026-12-10).

    - **POP**(`actor.channel == "POP"`): 받은 값은 쓰지 않고 서버의 오늘(조업 기준일). 이미 있는 기록은 `작성`일 때만 오늘로 다시 찍고(`editable`),
      정정중이면 그대로 둔다.
    - **관리 화면**: 비우면 그대로(없으면 오늘). 넣었으면 미래 불가(422 `date_future`), `qi.correct_days` 이내의 과거만(422 `date_old`),
      그 작업지시에 실적이 있으면 실적 기간(첫 시작일 ~ 마지막 종료일, 열린 실적은 오늘) 안(422 `date_outside_result`). 기록에 이미 있는 날짜 그대로면 다시 보지 않는다.
    - 시스템 호출(`actor` 없음·`who` 없음: 배치·시연 seed·시험)은 값을 그대로 쓴다."""
    if actor is not None and actor.channel == "POP":
        today = op_date(wo, actor, s)
        return today if (cur is None or editable) else cur
    d = to_date(v, what, field=field)
    if d is None:
        return cur or now().date()
    if actor is None or actor.who is None or d == cur:
        return d
    today = now().date()
    if d > today:
        raise Invalid(f"{what}은(는) 오늘 이후일 수 없습니다.", [FieldError("head", None, field, "미래 날짜입니다.")], code="date_future")
    days = env_int("qi.correct_days", 7, session=s)
    if (today - d).days > days:
        raise Invalid(f"{what}은(는) 오늘부터 {days}일 이내만 넣을 수 있습니다.", [FieldError("head", None, field, f"{days}일 이내만 가능합니다.")],
                      code="date_old")
    if wo is not None:
        from ..pp.models import PpResult

        rs_ = list(s.scalars(select(PpResult).where(PpResult.wo_seq == wo.wo_seq)))
        if rs_:
            lo = min(r.start_at.date() for r in rs_)
            hi = max((r.end_at.date() if r.end_at else today) for r in rs_)
            if not (lo <= d <= hi):
                raise Invalid(f"{what}은(는) 그 작업지시의 실적 기간({lo} ~ {hi}) 안이어야 합니다.", [FieldError("head", None, field, "실적 기간 밖입니다.")],
                              code="date_outside_result")
    return d


def insp_new(*, wo: WoWorkorder, form: str, mode: str, stage: str, party: str, d: date, s: Session, actor: Actor | None,
             act: QiItpAct | None = None, req_seq: int | None = None, run_seq: int | None = None, inspector_seq: int | None = None,
             result_seq: int | None = None, report_no: str | None = None, repair_rev: int = 0, sec_grade: str | None = None,
             remark: str | None = None, link_insp_seq: int | None = None, witness_seq: int | None = None, proxy_by: int | None = None,
             witness_way: str | None = None, witness_kind: str | None = None) -> QiInsp:
    """검사 기록 머리를 `작성`으로 만든다(7.5절 "작성": `next_no('QI_INSP', 검사일)`). 요청이 있으면 `검사중`(`req_mark_inspecting`)."""
    from ..sy.services import grade_level
    from .request_services import req_mark_inspecting

    party_cd = cd("6032", party, s)
    no = next_no("QI_INSP", d, session=s)
    if not no:
        raise Conflict("검사번호 채번 규칙(QI_INSP)이 꺼져 있습니다.", code="no_numbering")
    grade = wo.sec_grade
    if sec_grade and grade_level(sec_grade, session=s) > grade_level(grade, session=s):
        grade = sec_grade  # 7.5절 "등급: 작업지시 등급 이상"
    i = QiInsp(insp_no=no, plant_seq=wo.plant_seq, insp_date=d, insp_form=cd("5512", form, s), mode=cd("5511", mode, s),
               stage=cd("5510", stage, s), wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq, act_seq=act.act_seq if act else None,
               run_seq=run_seq, req_seq=req_seq, insp_party=party_cd,
               witness_kind=witness_kind if witness_kind is not None else witness_kind_of(act, party_cd, s),
               inspector_seq=inspector_seq, witness_seq=witness_seq, proxy_by=proxy_by, witness_way=witness_way, link_insp_seq=link_insp_seq,
               result_seq=result_seq, report_no=(report_no or no)[:40], repair_rev=int(repair_rev or 0), judge=None,
               status=cd("5509", "작성", s), correct_cnt=0, pjt_no=wo.pjt_no, unit_no=wo.unit_no, wbs_key=wo.wbs_key, sec_grade=grade,
               data_origin=wo.data_origin, remark=(remark or None) and remark[:500])
    s.add(i)
    s.flush()
    _log(i, "작성", s, actor)
    if req_seq:
        req_mark_inspecting(req_seq, session=s)
    return i


def _items_in(rows: list[dict] | None, s: Session, errs: Errors) -> list[dict]:
    """항목 줄 입력 → [{insp_item, result_value, item_judge(코드), note, sort_no}]. 항목판정★(수치 항목은 범위로 채움)."""
    out, seen = [], set()
    for n, r in enumerate(rows or []):
        if not r or r.get("_state") == "D":
            continue
        it = s.get(MdInspItem, int(r["insp_item_seq"])) if r.get("insp_item_seq") not in (None, "") else None
        if it is None:
            errs.add("items", n, "insp_item_seq", "검사항목을 고르십시오.")
            continue
        if it.insp_item_seq in seen:
            errs.add("items", n, "insp_item_seq", f"검사항목 {it.insp_item_name}이(가) 두 번 있습니다.")
            continue
        seen.add(it.insp_item_seq)
        val = r.get("result_value")
        val = None if val in (None, "") else str(val).strip()[:50]
        if (it.judge_kind or "").strip() == "N" and val is not None and _num(val) is None:
            errs.add("items", n, "result_value", "측정값은 숫자입니다.")
            continue
        j = _code("6034", r.get("item_judge"), s, allowed=JUDGES)
        if j is None:
            auto = item_auto_judge(it, val)
            j = cd("6034", auto, s) if auto else None
        if j is None:
            errs.add("items", n, "item_judge", "항목판정은 필수 항목입니다.")
            continue
        out.append({"insp_item": it, "result_value": val, "item_judge": j, "note": (r.get("note") or None) and str(r["note"])[:200],
                    "sort_no": int(r.get("sort_no") or (len(out) + 1))})
    return out


def set_items(i: QiInsp, items: list[dict], s: Session) -> None:
    for old in s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq)):
        s.delete(old)
    s.flush()
    for n, it in enumerate(items, start=1):
        s.add(QiInspItem(insp_seq=i.insp_seq, insp_item_seq=it["insp_item"].insp_item_seq, sort_no=it.get("sort_no") or n,
                         result_value=it.get("result_value"), item_judge=it["item_judge"], joint_pass=it.get("joint_pass"),
                         joint_fail=it.get("joint_fail"), joint_exempt=it.get("joint_exempt"), note=it.get("note")))
    s.flush()


def _result_of_wo(result_seq: Any, wo_seq: int, s: Session) -> int | None:
    from ..pp.models import PpResult

    if result_seq in (None, ""):
        return None
    r = s.get(PpResult, int(result_seq))
    if r is None or r.wo_seq != wo_seq:
        raise Invalid("이 작업지시의 실적이 아닙니다.", [FieldError("head", None, "result_seq", "다른 작업지시의 실적입니다.")], code="bad_value")
    return r.result_seq


# ================================================================ 저장 (작성·정정중)


def insp_save(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """공정검사·서류검토·자주·순회 기록의 저장(05-06, P05-03 [임시 저장]). 비파괴검사·수압시험은 각자의 처리로 만든다.

    `data`: `insp_seq`(고칠 때), `wo_seq`★, `insp_date`(기본 오늘), `insp_form`(공정검사·서류검토, 기본 공정검사), `mode`★(자주·순회·검사원),
    `stage`(초물·중물·종물·해당없음, 자주·순회는 셋 중 하나★), `insp_party`(기본 자체), `act_seq`, `req_seq`, `inspector_seq`(기본 처리하는 사람),
    `result_seq`, `report_no`, `repair_rev`, `sec_grade`, `remark`, `judge`(항목이 없는 서류검토만), `attach_group_seq` 또는 `files`[{name, data_b64}],
    `items`[{insp_item_seq★, result_value, item_judge, note}](전체), `gauges`[{gauge_no, use_role}](전체, 없으면 그대로).
    반환 `insp_row` + `warnings`."""
    s = sess(session)
    warnings: list[str] = []
    errs = Errors()
    cur = load(data["insp_seq"], s) if data.get("insp_seq") else None
    if cur is not None:
        if nm(cur.status, s) not in EDITABLE:
            raise Conflict(f"{nm(cur.status, s)} 기록은 고칠 수 없습니다(정정을 먼저 하십시오).", code="not_editable")
        if nm(cur.insp_form, s) in ("비파괴검사", "수압시험") or nm(cur.mode, s) == "입회확인":
            raise Conflict("이 기록은 그 화면(비파괴검사·수압시험·입회 기록)에서 고칩니다.", code="bad_form")
        wo = s.get(WoWorkorder, cur.wo_seq)
        if data.get("insp_party") and _code("6032", data["insp_party"], s) not in (None, cur.insp_party):
            raise Invalid("검사주체는 바꿀 수 없습니다. 주체가 다르면 새 기록입니다(C4).",
                          [FieldError("head", None, "insp_party", "바꿀 수 없습니다.")], code="party_fixed")
        need(actor, input_func(cur, s), s, "검사 기록을 고칠")
    else:
        wo = s.get(WoWorkorder, int(data["wo_seq"])) if data.get("wo_seq") not in (None, "") else None
        if wo is None:
            raise Invalid("작업지시를 고르십시오.", [FieldError("head", None, "wo_seq", "필수 항목입니다.")], code="need_wo")
    form = nm(_code("5512", data.get("insp_form"), s, allowed=("공정검사", "서류검토")), s) if data.get("insp_form") else (
        nm(cur.insp_form, s) if cur else "공정검사")
    if form is None:
        errs.add("head", None, "insp_form", "검사형태는 공정검사·서류검토입니다(비파괴검사·수압시험은 그 화면에서).")
    mode = nm(_code("5511", data.get("mode"), s, allowed=("자주", "순회", "검사원")), s) if data.get("mode") else (nm(cur.mode, s) if cur else None)
    if mode is None:
        errs.add("head", None, "mode", "검사방식(자주·순회·검사원)을 고르십시오.")
    stage = nm(_code("5510", data.get("stage"), s), s) if data.get("stage") else (nm(cur.stage, s) if cur else "해당없음")
    if mode in ("자주", "순회") and stage not in STAGE3:
        errs.add("head", None, "stage", "자주·순회검사는 검사시점(초물·중물·종물)이 필수입니다.")
    party = nm(cur.insp_party, s) if cur else (nm(_code("6032", data.get("insp_party"), s), s) if data.get("insp_party") else "자체")
    if party is None:
        errs.add("head", None, "insp_party", "검사주체를 고르십시오.")
    if mode in ("자주", "순회") and party != "자체":
        errs.add("head", None, "insp_party", "자주·순회검사의 검사주체는 자체입니다.")
    if party and party != "자체":
        errs.add("head", None, "insp_party", "공인검사원·발주처의 확인은 입회기록(05-05·P05-08)에서 입회확인 기록으로 남깁니다(C4).")
    errs.raise_if_any()
    d = resolve_date(data.get("insp_date"), wo=wo, cur=cur.insp_date if cur else None, actor=actor, s=s,
                     editable=cur is None or nm(cur.status, s) == "작성")
    if cur is None:
        need(actor, FUNC_SELF if mode == "자주" else FUNC_INSPECT, s, f"{mode}검사를 입력할")
    act = _act_of(wo, data.get("act_seq") if "act_seq" in data else (cur.act_seq if cur else None), s)
    if act is not None and act.proc_seq is not None and act.proc_seq != wo.proc_seq:
        raise Invalid("이 작업지시 공정의 활동이 아닙니다.", [FieldError("head", None, "act_seq", "공정이 다릅니다.")], code="bad_value")
    if act is not None and not getattr(act, "pt_self"):
        warnings.append(f"활동 {act.act_name}에 자체 포인트가 없습니다(포인트 완료 없이 기록만).")
    items = _items_in(data.get("items"), s, errs) if "items" in data else None
    errs.raise_if_any()
    # 계측기는 쓰기 전에 본다(막히면 CL-BLOCKED만 남는다 — POP은 keep_writes)
    gauges = None
    if "gauges" in data:
        gauges = _gauge_rows(data.get("gauges"), d, s, notify_ctx={"where": "검사 기록", "plant_seq": wo.plant_seq,
                                                                    "crew_seq": actor.crew_seq if actor else None}, warnings=warnings)
    inspector = data.get("inspector_seq") or (cur.inspector_seq if cur else None) or (actor.worker_seq if actor else None)
    if inspector and s.get(MdWorker, int(inspector)) is None:
        raise Invalid("없는 작업자입니다.", [FieldError("head", None, "inspector_seq", "없는 작업자입니다.")], code="bad_value")
    result_seq = _result_of_wo(data.get("result_seq"), wo.wo_seq, s) if "result_seq" in data else (cur.result_seq if cur else None)
    if cur is None:
        i = insp_new(wo=wo, form=form, mode=mode, stage=stage, party=party, d=d, s=s, actor=actor, act=act,
                     req_seq=int(data["req_seq"]) if data.get("req_seq") else None, inspector_seq=int(inspector) if inspector else None,
                     result_seq=result_seq, report_no=data.get("report_no"), repair_rev=int(data.get("repair_rev") or 0),
                     sec_grade=data.get("sec_grade"), remark=data.get("remark"))
    else:
        i = cur
        before = {"insp_date": i.insp_date, "stage": nm(i.stage, s), "act_seq": i.act_seq, "result_seq": i.result_seq, "remark": i.remark}
        i.insp_date, i.mode, i.stage = d, cd("5511", mode, s), cd("5510", stage, s)
        i.insp_form = cd("5512", form, s)
        i.act_seq = act.act_seq if act else None
        i.witness_kind = witness_kind_of(act, i.insp_party, s)
        if nm(i.status, s) == "작성":  # 정정 중에는 실적을 바꾸지 않는다(7.5절 "실적 묶기")
            i.result_seq = result_seq
        i.inspector_seq = int(inspector) if inspector else None
        if data.get("report_no"):
            i.report_no = str(data["report_no"])[:40]
        if "repair_rev" in data:
            i.repair_rev = int(data.get("repair_rev") or 0)
        if "remark" in data:
            i.remark = (data.get("remark") or None) and str(data["remark"])[:500]
        if data.get("req_seq"):
            i.req_seq = int(data["req_seq"])
        after = {"insp_date": i.insp_date, "stage": stage, "act_seq": i.act_seq, "result_seq": i.result_seq, "remark": i.remark}
        ch = [{"field": k, "before": before[k], "after": after[k]} for k in before if before[k] != after[k]]
        if ch:
            _log(i, "작성", s, actor, changes=ch, reason="고침")
    if items is not None:
        set_items(i, items, s)
        i.judge = cd("6034", judge_of([nm(x["item_judge"], s) for x in items]), s) if items else None
    if form == "서류검토" and not items and data.get("judge"):
        i.judge = _code("6034", data["judge"], s, allowed=JUDGES)
    if gauges is not None:
        set_gauges(i, gauges, s)
    g = data.get("attach_group_seq") or i.attach_group_seq
    g = put_files(data.get("files"), group=int(g) if g else None, grade=i.sec_grade, table="qi_insp", seq=i.insp_seq, s=s)
    if g and g != i.attach_group_seq:
        claim(g, "qi_insp", i.insp_seq, s)
        i.attach_group_seq = g
    s.flush()
    out = insp_row(i, s)
    out["warnings"] = warnings
    return out


def self_check_save(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """P05-03 자주·순회검사 저장(7.6절). `insp_save`와 같되 항목이 비었으면 그 공정의 검사주체 `자체` 항목을 채우고,
    P50의 `용접부 육안`은 04 이음 육안 요약을 기본값으로 쓴다(7.6절 "용접 공정")."""
    s = sess(session)
    data = dict(data)
    if not data.get("insp_seq") and not data.get("items"):
        wo = s.get(WoWorkorder, int(data["wo_seq"])) if data.get("wo_seq") else None
        if wo is not None:
            data["items"] = default_self_items(wo, s)
    return insp_save(data, actor=actor, session=s)


def default_self_items(wo: WoWorkorder, s: Session) -> list[dict]:
    """자주·순회 항목의 기본 줄: 그 공정의 공정별검사항목 중 검사주체 `자체`(7.6절). 판정은 비워 두되 `용접부 육안`(VT)은 04 요약에서."""
    self_cd = cd("6032", "자체", s)
    out = []
    for p in md_proc_insp_items(wo.proc_seq, session=s):
        if p["insp_party"] != self_cd:
            continue
        row_ = {"insp_item_seq": p["insp_item_seq"], "result_value": None, "item_judge": None, "note": None, "is_required": p["is_required"]}
        if p["insp_item_cd"] == "VT":
            vt = weld_vt_summary(wo.wo_seq, s)
            if vt and vt["total"]:
                row_["item_judge"] = "불합격" if vt["fail_joints"] else ("합격" if vt["pass"] == vt["total"] else None)
                if vt["fail_joints"]:
                    row_["note"] = "육안 불합격 이음: " + ", ".join(vt["fail_joints"][:10])
        out.append(row_)
    return out


def weld_vt_summary(wo_seq: int, s: Session) -> dict | None:
    """04 이음 육안 자주검사 요약(5.3절 "용접 요약"): {total, pass, fail_joints[]}. 용접 작업지시가 아니면 None. 04 `wd_weld`를 읽기만 한다."""
    try:
        from ..wd.models import WdJoint, WdWeld
    except ImportError:  # pragma: no cover
        return None
    joints = list(s.scalars(select(WdJoint).where(WdJoint.wo_seq == wo_seq, WdJoint.is_void == False)))  # noqa: E712
    if not joints:
        return None
    passed, fails = 0, []
    for j in joints:
        w = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == (j.repair_rev or 0))).first()
        v = nm(getattr(w, "vt_judge", None), s) if w is not None else None
        if v == "합격":
            passed += 1
        elif v == "불합격":
            fails.append(j.joint_no)
    return {"total": len(joints), "pass": passed, "fail_joints": fails}


# ================================================================ 확정 (7.5절)


def _required_missing(i: QiInsp, s: Session) -> list[str]:
    """7.6절 "항목": 그 공정의 공정별검사항목 중 **그 기록의 검사주체 줄**의 필수 항목이 모두 있어야 확정한다(자주·순회·검사원 공정검사·수압시험).
    비파괴검사 묶음은 그 묶음의 방법에 해당하는 항목만 본다(P70의 RT·UT·MT·PT가 모두 필수라 묶음 하나로는 채울 수 없다 — 12절).
    서류검토(항목 없이 머리 판정으로 확정할 수 있다 — 7.5절)와 입회확인 기록(항목은 자체 기록의 복사 — 자체 기록이 이미 검사했다)은 보지 않는다."""
    form = nm(i.insp_form, s)
    if form == "서류검토" or nm(i.mode, s) == "입회확인":
        return []
    only = None
    if form == "비파괴검사":
        n = s.get(QiNde, i.insp_seq)
        if n is None:
            return []
        only = n.insp_item_seq
    have = set(s.scalars(select(QiInspItem.insp_item_seq).where(QiInspItem.insp_seq == i.insp_seq)))
    return list(dict.fromkeys(p["insp_item_name"] for p in md_proc_insp_items(i.proc_seq, session=s)
                              if p["insp_party"] == i.insp_party and p["is_required"] and p["insp_item_seq"] not in have
                              and (only is None or p["insp_item_seq"] == only)))


def _items_of(i: QiInsp, s: Session) -> list[QiInspItem]:
    return list(s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq).order_by(QiInspItem.sort_no)))


def insp_confirm(insp_seq: int, *, actor: Actor | None = None, judge: Any = None, session: Session | None = None) -> dict:
    """[확정]·[정정 확정]·[묶음 확정](7.5절 머리말의 한 트랜잭션). 반환 `insp_row` + `warnings`, `ncr_drafts`[{ncr_seq, joint_no …}], `seq_no`, `open_repair`[].

    **전부 아니면 전무**: 거절(예외)이면 이 처리가 한 쓰기(판정·항목 줄·계측기 줄·04 반영 …)를 저장점으로 되돌린다. POP이 계측기 막음(`QI_GAUGE_INVALID`) 때
    `keep_writes`로 요청의 쓰기를 이어 커밋해도 확정의 중간 값은 남지 않는다(저장은 따로다)."""
    s = sess(session)
    with s.begin_nested():
        return _confirm(insp_seq, actor, judge, s)


def _confirm(insp_seq: int, actor: Actor | None, judge: Any, s: Session) -> dict:
    i = load(insp_seq, s)
    st = nm(i.status, s)
    if st not in EDITABLE:
        raise Conflict(f"{st} 기록은 확정할 수 없습니다.", code="bad_state")
    need(actor, input_func(i, s), s, "검사 기록을 확정할")
    if input_func(i, s) == FUNC_HYDRO:
        need_row(actor, FUNC_HYDRO, s.get(WoWorkorder, i.wo_seq), s)
    was_correct = st == "정정중"
    form = nm(i.insp_form, s)
    if actor is not None and actor.channel == "POP" and st == "작성" and nm(i.mode, s) != "입회확인":
        i.insp_date = resolve_date(None, wo=s.get(WoWorkorder, i.wo_seq), cur=i.insp_date, actor=actor, s=s)  # 계측기는 확정하는 날 기준
    warnings: list[str] = []
    before_fail = _failed_keys(i, s) if was_correct else set()
    before_judge = _last_confirmed_judge(i, s) if was_correct else None
    open_repair: list[dict] = []
    witness = nm(i.mode, s) == "입회확인"  # 입회확인 기록은 자체 기록의 항목을 복사한 것 — 묶음·수압 처리는 원 기록의 것(7.4절)
    if form == "비파괴검사" and not witness:
        from .nde_services import prepare_confirm as nde_prepare

        warnings += nde_prepare(i, actor, s)
    elif form == "수압시험" and not witness:
        from .hydro_services import prepare_confirm as hydro_prepare

        warnings += hydro_prepare(i, actor, s, judge=judge)
    items = _items_of(i, s)
    if not items:
        if form != "서류검토":
            raise Invalid("검사항목이 하나 이상 있어야 확정합니다.", [FieldError("items", None, "insp_item_seq", "항목이 없습니다.")], code="need_items")
        j = _code("6034", judge, s, allowed=JUDGES) or i.judge
        if j is None:
            raise Invalid("항목이 없는 서류검토는 판정을 넣어야 확정합니다.", [FieldError("head", None, "judge", "필수 항목입니다.")], code="need_judge")
        i.judge = j
    else:
        i.judge = cd("6034", judge_of([nm(x.item_judge, s) for x in items]), s)
    lack = _required_missing(i, s)
    if lack:
        raise Invalid("필수 검사항목이 빠졌습니다: " + ", ".join(lack), [FieldError("items", None, "insp_item_seq", "필수 항목이 빠졌습니다.")],
                      code="item_missing", items=lack)
    if nm(i.insp_party, s) == "자체":
        if not i.inspector_seq:
            raise Invalid("검사자를 넣으십시오.", [FieldError("head", None, "inspector_seq", "필수 항목입니다.")], code="need_inspector")
    elif not (i.witness_seq or free_witness_text(i)):
        raise Invalid("입회자를 넣으십시오.", [FieldError("head", None, "witness_seq", "필수 항목입니다.")], code="need_witness")
    gauges = [{"gauge_no": g.gauge_no, "use_role": g.use_role} for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq))]
    if gauges:
        set_gauges(i, _gauge_rows(gauges, i.insp_date, s, notify_ctx=None, warnings=warnings), s)
    if form == "비파괴검사" and not witness:
        from .nde_services import apply_joints

        open_repair = apply_joints(i, s)  # 04 거절이면 409 → 확정 전체가 되돌아간다(입회확인 기록은 이음 판정을 다시 넣지 않는다 — 이음 판정은 원 기록의 것)
        from .nde_ai import on_confirm as ai_on_confirm

        ai_on_confirm(i, s)  # AI 09 5.4절: 검사원 판정과 AI 분류의 엇갈림 기록(놓침이면 QI-AI-MISS)
    t = now()
    i.status = cd("5509", "확정", s)
    i.confirmed_by = actor.user_seq if actor else i.confirmed_by
    i.confirmed_at = t
    if was_correct:
        i.correct_cnt = int(i.correct_cnt or 0) + 1
    _complete_point(i, s, t, warnings)
    seq = None
    from .outbound import enqueue_insp, sendable

    if sendable(i, s):
        seq = enqueue_insp(i, s)
    _log(i, "정정확정" if was_correct else "확정", s, actor, seq_no=seq,
         changes=[{"field": "judge", "before": before_judge, "after": nm(i.judge, s)},
                  {"field": "fail_joints", "before": None, "after": _fail_joint_keys(i, s)}])
    drafts: list[dict] = []
    if nm(i.judge, s) == "불합격":
        orig = s.get(QiInsp, i.link_insp_seq) if (witness and i.link_insp_seq) else None
        if orig is not None and nm(orig.judge, s) == "불합격" and nm(orig.status, s) != "취소":
            # 입회확인 기록의 불합격은 원 기록이 이미 낸 `QI-REJECT`·부적합 초안을 다시 내지 않는다(7.4절 — 원 기록의 부적합을 잇는다).
            # 입회자가 원 기록과 다르게 불합격을 준 경우(원 기록 합격)만 아래로 간다(7.4절 "판정이 다를 때").
            if orig.ncr_seq and not i.ncr_seq:
                i.ncr_seq = orig.ncr_seq
        else:
            drafts = _on_reject(i, s, actor, before_fail, was_correct, warnings)
    if was_correct:
        from .trv_services import trv_reopen_for_insp

        trv_reopen_for_insp(i.insp_seq, session=s)
        _witness_recheck(i, s)
    s.flush()
    out = insp_row(i, s)
    out.update(warnings=warnings, ncr_drafts=drafts, seq_no=seq, open_repair=open_repair, ncr_review=None)
    from ..nc import services as nc_s

    out["ncr_retest"] = nc_s.ncr_on_inspected(i.insp_seq, session=s)  # 7.14절 재검사 판정(NC.WATCH도 한다)
    if was_correct and i.ncr_seq and (before_fail - _now_fail_keys(i, s)):
        # 불합격이던 것이 합격·보류로 바뀌었다 — 이미 낸 부적합은 부적합 쪽이 `부적합아님`으로 닫는다(7.14절 "지우지 않음")
        out["ncr_review"] = {"ncr_seq": i.ncr_seq, "reason": "불합격 → 합격 정정", "result": nc_s.ncr_on_insp_corrected(i.insp_seq, session=s, who=actor)}
        for r in out["ncr_review"]["result"]:
            if r["result"] != "closed":
                warnings.append(f"불합격이 바뀌었습니다. 부적합 {r['ncr_no'] or r['ncr_seq']}을(를) 닫지 못했습니다: {r['message']}")
        if not out["ncr_review"]["result"]:
            warnings.append(f"불합격이 바뀌었습니다. 이 검사의 부적합(키 {i.ncr_seq})을 부적합관리에서 확인하십시오.")
    if open_repair:
        from .nde_services import open_repair_warnings

        warnings += open_repair_warnings(open_repair)
    return out


def _complete_point(i: QiInsp, s: Session, t: datetime, warnings: list[str]) -> None:
    """포인트 실행 `완료`(7.5절)와 요청 갱신. 활동이 없으면(ITP 밖 순회 등) 기록만."""
    from .request_services import req_mark_done

    if not i.act_seq and not i.run_seq:
        return
    a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
    r = ps.point_complete(run_seq=i.run_seq, act_seq=i.act_seq, insp_party=i.insp_party,
                          wo_seq=i.wo_seq if (a is None or a.proc_seq is not None) else None, insp_seq=i.insp_seq, done_at=t, session=s)
    if r is None:
        warnings.append("이 기록이 완료할 포인트 실행이 없습니다(ITP에 그 주체의 포인트가 없거나 ITP가 유효하지 않음).")
        return
    i.run_seq = r["run_seq"]
    if i.req_seq and nm(i.mode, s) != "입회확인" and _req_covered(i, a, s):
        req_mark_done(i.req_seq, session=s)


def _req_covered(i: QiInsp, a: QiItpAct | None, s: Session) -> bool:
    """요청을 `완료`로 둘지(정함): 요청 대상(이음이면 이음 모두)을 이 기록이 덮고, 그 활동에 끝나지 않은 외부 H·W·SW 실행 행이 없을 때.
    외부 R·A만 남은 요청은 자체 기록 확정으로 끝난다(7.20절 `QR202612080002` 01-11 11:05 완료). H·W·SW가 남으면 입회확인 확정이 `req_refresh`로 끝낸다."""
    from .models import QiReq, QiReqTarget

    rq = s.get(QiReq, i.req_seq)
    if rq is None:
        return False
    if rq.target_kind == "이음":
        want = {t.joint_seq for t in s.scalars(select(QiReqTarget).where(QiReqTarget.req_seq == rq.req_seq))}
        have = set(s.scalars(select(QiNdeJoint.joint_seq).where(QiNdeJoint.insp_seq == i.insp_seq)))
        if not want <= have:
            return False
    for r in s.scalars(select(QiItpPointRun).where(QiItpPointRun.req_seq == rq.req_seq)):
        if nm(r.insp_party, s) != "자체" and nm(r.point_kind, s) in ("H", "W", "SW") and nm(r.status, s) not in ("완료", "포기", "면제"):
            return False
    return True


def _last_confirm(i: QiInsp, s: Session) -> dict:
    """마지막 확정 때의 값(확정 이력의 `changes`에 남겨 둔 판정 `judge`와 불합격 이음 `fail_joints`)."""
    ev = [cd("5522", "확정", s), cd("5522", "정정확정", s)]
    lg = s.scalars(select(QiInspLog).where(QiInspLog.insp_seq == i.insp_seq, QiInspLog.event.in_(ev)).order_by(QiInspLog.log_seq.desc())).first()
    try:
        return {c["field"]: c.get("after") for c in json.loads(lg.changes)} if lg is not None and lg.changes else {}
    except (ValueError, TypeError, KeyError):
        return {}


def _last_confirmed_judge(i: QiInsp, s: Session) -> str | None:
    return _last_confirm(i, s).get("judge")


def _failed_keys(i: QiInsp, s: Session) -> set:
    """정정 전(마지막 확정 때) 불합격이던 것: 이음 (joint_seq, 차수), 이음이 없는 기록이면 `("insp", 키)`."""
    last = _last_confirm(i, s)
    keys = {tuple(x) for x in (last.get("fail_joints") or [])}
    if not keys and last.get("judge") == "불합격":
        keys = {("insp", i.insp_seq)}
    return keys


def _fail_joint_keys(i: QiInsp, s: Session) -> list[list[int]]:
    return [[j.joint_seq, j.repair_rev] for j in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq,
                                                                                    QiNdeJoint.judge == cd("5514", "불합격", s)))]


def _method_names(i: QiInsp, s: Session) -> str:
    names = []
    for it in _items_of(i, s):
        m = s.get(MdInspItem, it.insp_item_seq)
        if m is not None:
            names.append(m.insp_item_cd)
    return ",".join(names)


def _on_reject(i: QiInsp, s: Session, actor: Actor | None, before_fail: set, was_correct: bool, warnings: list[str]) -> list[dict]:
    """불합격 확정(7.5절): `QI-REJECT`(품질책임자, 원작업지시 반장, 생산관리)와 부적합 자동 초안. 정정 확정이면 새로 불합격이 된 것만."""
    fails = list(s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.judge == cd("5514", "불합격", s))
                           .order_by(QiNdeJoint.joint_no)))
    new_fails = [j for j in fails if (j.joint_seq, j.repair_rev) not in before_fail]
    if was_correct and not new_fails and (fails or ("insp", i.insp_seq) in before_fail):
        return []
    targets_wo: set[int] = set()
    if fails:
        from ..wd.models import WdJoint

        for j in fails:
            jj = s.get(WdJoint, j.joint_seq)
            if jj is not None:
                targets_wo.add(jj.wo_seq)
    else:
        targets_wo.add(i.wo_seq)
    recips = group_users("QAMGR", i.plant_seq, s) + group_users("PRODCTL", i.plant_seq, s)
    for w_seq in targets_wo:
        w = s.get(WoWorkorder, w_seq)
        recips += leader_user(w.crew_seq if w else None, s)
    notify("QI-REJECT", recips, {"plant_seq": i.plant_seq, "ref_table": "qi_insp", "ref_seq": i.insp_seq, "sec_grade": i.sec_grade},
           {"insp_no": i.insp_no, "method": _method_names(i, s), "fail_cnt": len(fails) or 1,
            "joint_nos": ", ".join(j.joint_no for j in fails[:10]) + (f" 외 {len(fails) - 10}" if len(fails) > 10 else "")},
           f"INSP:{i.insp_no}:{i.correct_cnt}", merge_key=f"INSP:{i.insp_no}", s=s)
    drafts = []
    if fails:
        for j in (new_fails if was_correct else fails):
            drafts.append(_ncr_draft(i, s, actor, [_joint_target(j, s)], defect_type_seq=j.defect_type_seq, content=_nde_content(i, j, s),
                                     warnings=warnings, joint_no=j.joint_no))
    else:
        failed_items = [it for it in _items_of(i, s) if nm(it.item_judge, s) == "불합격"]
        dt = None
        if failed_items:
            dt = s.scalars(select(MdDefectType.defect_type_seq).where(MdDefectType.insp_item_seq == failed_items[0].insp_item_seq)
                           .order_by(MdDefectType.defect_type_cd)).first()
        w = s.get(WoWorkorder, i.wo_seq)
        from ..md.models import MdItem

        it = s.get(MdItem, w.item_seq) if w else None
        names = []
        for x in failed_items:
            m = s.get(MdInspItem, x.insp_item_seq)
            names.append(f"{m.insp_item_name if m else x.insp_item_seq} {x.result_value or ''}".strip())
        drafts.append(_ncr_draft(i, s, actor, [{"target_kind": "품목", "item_seq": w.item_seq if w else None,
                                                  "target_no": it.item_no if it else None, "defect_rev": None, "qty": 1}],
                                 defect_type_seq=dt, content=f"{i.insp_no} 불합격: " + ", ".join(names), warnings=warnings))
    drafts = [d for d in drafts if d]
    first = next((d["ncr_seq"] for d in drafts if d.get("ncr_seq")), None)
    if first and not i.ncr_seq:
        i.ncr_seq = first
    return drafts


def _joint_target(j: QiNdeJoint, s: Session) -> dict:
    """`ncr_create`의 대상 모양(nc.services 머리말, 04 패널 `selection.targets[]`와 같다)."""
    return {"target_kind": "이음", "joint_seq": j.joint_seq, "target_no": j.joint_no, "defect_rev": j.repair_rev, "qty": 1}


def _nde_content(i: QiInsp, j: QiNdeJoint, s: Session) -> str:
    dt = s.get(MdDefectType, j.defect_type_seq) if j.defect_type_seq else None
    size = f" {format(Decimal(j.ind_size_mm).normalize(), 'f')}mm" if j.ind_size_mm is not None else ""
    media = f" 영상 {j.media_no}" if j.media_no else ""
    return f"{_method_names(i, s)} 결과 {j.ind_location or ''} {dt.defect_type_name if dt else ''}{size}({i.insp_no}{media})".replace("  ", " ").strip()


def _ncr_draft(i: QiInsp, s: Session, actor: Actor | None, targets: list[dict], *, defect_type_seq: int | None, content: str,
               warnings: list[str], joint_no: str | None = None) -> dict | None:
    """**부적합 자동 초안을 부르는 단 하나의 자리**(7.5·7.7절). `nc.services.ncr_create(ctx, data, "초안")`.
    미구현(`NotImplementedError`)·거절(`NcReject`)이면 경고만(확정은 그대로). 거절 때의 부분 쓰기는 저장점으로 되돌린다."""
    from ..nc import services as nc_s

    ctx = {"channel": actor.channel if actor else "관리화면", "wo_seq": i.wo_seq, "result_seq": i.result_seq,
           "worker_seq": actor.worker_seq if actor else None, "term_seq": actor.term_seq if actor else None,
           "user_seq": actor.user_seq if actor else None, "targets": targets, "found_insp_seq": i.insp_seq, "src": "QI", "src_seq": i.insp_seq}
    data = {"defect_type_seq": defect_type_seq, "defect_cause_seq": None, "content": content[:1000], "found_via": cd("5517", "검사", s),
            "proposed_disp": None, "lot_no": None, "qty": 1, "scrap_note": None}
    try:
        with s.begin_nested():
            res = nc_s.ncr_create(ctx, data, "초안", session=s)
    except nc_s.NcReject as e:
        warnings.append(f"부적합 자동 초안을 만들지 못했습니다({e.code}): {e.message} — {joint_no or i.insp_no}은(는) P05-07·05-10에서 발행하십시오.")
        w = s.get(WoWorkorder, i.wo_seq)
        notify("NC-DRAFT", group_users("QAMGR", i.plant_seq, s), {"plant_seq": i.plant_seq, "ref_table": "qi_insp", "ref_seq": i.insp_seq,
                                                                  "sec_grade": i.sec_grade},
               {"wo_no": w.erp_wo_no if w else "", "target_text": f"{joint_no or i.insp_no} 자동 초안 실패({e.code}) — 05-10에서 발행"},
               f"NC-DRAFT-FAIL:{i.insp_no}:{joint_no or ''}:{i.correct_cnt}", s=s)
        return None
    return {**(res or {}), "joint_no": joint_no}


def ncr_state(i: QiInsp, s: Session) -> dict | None:
    """이 검사가 낸 부적합(`ncr_seq`)의 상태: `{ncr_seq, ncr_no, status_name, detail_step_name, draft, open}`, 부적합이 없으면 None.
    `nc.services.ncr_get`로 읽는다(`nc_ncr` 행을 직접 읽지 않는다). **읽을 수 없으면(미구현·없는 행) 409 `ncr_unknown`** — 닫는 쪽.
    미결 = 발행됐고(번호 있음) 종결이 아닌 것, 초안(번호 없음)은 미결이 아니다(7.11절 6 "ERP로 보내지 않는다")."""
    if not i.ncr_seq:
        return None
    from ..nc import services as nc_s

    try:
        n = nc_s.ncr_get(i.ncr_seq, session=s)
    except Exception:  # noqa: BLE001  읽기 실패 = 상태 불명 → 닫는다(fail-closed)
        n = None
    if n is None:
        raise Conflict(f"{i.insp_no}에 붙은 부적합(키 {i.ncr_seq})의 상태를 확인할 수 없습니다.", code="ncr_unknown", ncr_seq=i.ncr_seq)
    draft = not n.get("ncr_no")
    return {"ncr_seq": i.ncr_seq, "ncr_no": n.get("ncr_no"), "status_name": n.get("status_name"), "detail_step_name": n.get("detail_step_name"),
            "draft": draft, "open": (not draft) and n.get("status_name") != "종결"}


def _now_fail_keys(i: QiInsp, s: Session) -> set:
    keys = {(j.joint_seq, j.repair_rev) for j in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq,
                                                                                 QiNdeJoint.judge == cd("5514", "불합격", s)))}
    if not keys and nm(i.judge, s) == "불합격":
        keys = {("insp", i.insp_seq)}
    return keys


def _witness_recheck(i: QiInsp, s: Session) -> None:
    """자체 기록이 정정되면(7.4절 "연결") 이 기록을 가리키는 입회확인 기록에 표시와 `QI-WITNESS-RECHECK`(검사원, 품질책임자)."""
    mark = "[자체 정정됨 — 입회자 재확인 필요]"
    for w in s.scalars(select(QiInsp).where(QiInsp.link_insp_seq == i.insp_seq, QiInsp.status != cd("5509", "취소", s))):
        if mark not in (w.remark or ""):
            w.remark = (f"{mark} {w.remark or ''}").strip()[:500]
        notify("QI-WITNESS-RECHECK", group_users("INSPECTOR", i.plant_seq, s) + group_users("QAMGR", i.plant_seq, s),
               {"plant_seq": i.plant_seq, "ref_table": "qi_insp", "ref_seq": w.insp_seq, "sec_grade": w.sec_grade},
               {"insp_no": i.insp_no, "link_no": w.insp_no}, f"WRC:{w.insp_no}:{i.correct_cnt}", s=s)
    s.flush()


# ================================================================ 정정·취소·삭제


def insp_correct(insp_seq: int, reason: str | None = None, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[정정](7.5절): 확정 기록 → `정정중`(ERP 값은 그대로). 검사자 본인은 확정 뒤 `qi.correct_days` 안이면 그 입력 기능으로, 그 밖은 `QI.CORRECT`."""
    s = sess(session)
    i = load(insp_seq, s)
    if nm(i.status, s) != "확정":
        raise Conflict(f"확정된 기록만 정정합니다(지금 {nm(i.status, s)}).", code="bad_state")
    if actor is not None and actor.who is not None:
        days = env_int("qi.correct_days", 7, session=s)
        own = (actor.worker_seq and actor.worker_seq == i.inspector_seq) or (actor.user_seq and actor.user_seq in (i.confirmed_by, i.proxy_by))
        in_time = i.confirmed_at is not None and (now().date() - i.confirmed_at.date()).days <= days
        if not (own and in_time and actor.can(input_func(i, s), s)) and not actor.can(FUNC_CORRECT, s):
            raise Forbidden(f"확정 뒤 {days}일이 지났거나 검사자가 아니면 품질책임자(QI.CORRECT)만 정정합니다.", func_cd=FUNC_CORRECT,
                            code="forbidden")
    i.status = cd("5509", "정정중", s)
    _log(i, "정정시작", s, actor, reason=reason)
    s.flush()
    return insp_row(i, s)


def insp_cancel(insp_seq: int, reason: str, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[취소](7.5절, 품질책임자 `QI.CORRECT`, 사유★): 확정·정정중 기록을 없던 일로. 이음을 반영한 비파괴검사 기록은 이음마다 04에 `보류`로 다시 넣어
    판정을 뺀다(정함 — 04에 되돌리는 처리가 없어 7.5절이 정정 경로로 빼라고 한 것을 취소 안에서 한다). 포인트 실행 되돌림(`point_uncomplete`),
    IF-MES-07 항목 0줄."""
    s = sess(session)
    need(actor, FUNC_CORRECT, s, "검사 기록을 취소할")
    if not (reason or "").strip():
        raise Invalid("취소 사유는 필수 항목입니다.", [FieldError("params", None, "reason", "필수 항목입니다.")], code="need_reason")
    i = load(insp_seq, s)
    if nm(i.status, s) not in ("확정", "정정중"):
        raise Conflict(f"확정된 기록만 취소합니다(작성 중이면 삭제, 지금 {nm(i.status, s)}).", code="bad_state")
    warnings: list[str] = []
    open_repair: list[dict] = []
    ncr = ncr_state(i, s)
    if ncr is not None and ncr["open"]:
        raise Conflict(f"이 검사에서 난 부적합 {ncr['ncr_no']}({ncr['status_name']} · {ncr['detail_step_name']})이 미결입니다. 부적합을 먼저 종결하십시오.",
                       code="ncr_open", ncr_seq=ncr["ncr_seq"], ncr_no=ncr["ncr_no"])
    from ..nc import services as nc_guard

    for o in nc_guard.ncr_open_for_insp(i.insp_seq, session=s):  # 이 검사를 발견 검사로 가진 모든 발행된 미결 부적합(검사 기록의 `ncr_seq`는 첫 번째뿐이다)
        raise Conflict(f"이 검사에서 난 부적합 {o['ncr_no']}({o['status_name']} · {o['detail_step_name']})이 미결입니다. 부적합을 먼저 종결하십시오.",
                       code="ncr_open", ncr_seq=o["ncr_seq"], ncr_no=o["ncr_no"])
    if nm(i.insp_form, s) == "비파괴검사" and nm(i.mode, s) != "입회확인":
        from .nde_services import open_repair_warnings, unapply_joints

        open_repair = unapply_joints(i, s)  # 04가 거절하면 409 `joint_rejected` — 취소 전체가 되돌아간다
        warnings += open_repair_warnings(open_repair)
    ps.point_uncomplete(i.insp_seq, session=s)
    i.status = cd("5509", "취소", s)
    seq = None
    from .outbound import enqueue_insp

    if i.last_seq_no is not None:  # 보낸 적이 있는 기록만 0줄로 지운다
        seq = enqueue_insp(i, s, canceled=True)
    _log(i, "취소", s, actor, reason=reason.strip(), seq_no=seq)
    from .trv_services import trv_reopen_for_insp

    trv_reopen_for_insp(i.insp_seq, session=s)  # 7.17절: 확인한 이동표의 기록이 바뀌면 `확인완료`를 푼다(정정 확정과 같다)
    linked = list(s.scalars(select(QiInsp).where(QiInsp.link_insp_seq == i.insp_seq, QiInsp.status != cd("5509", "취소", s))))
    if linked:
        warnings.append("이 기록에 연결된 입회확인 기록이 있습니다: " + ", ".join(w.insp_no for w in linked) + " — 따로 취소하십시오.")
    s.flush()
    from ..nc import services as nc_s

    closed = nc_s.ncr_on_insp_corrected(i.insp_seq, session=s, who=actor)  # 이 검사의 부적합 초안은 `부적합아님`으로 닫는다(7.14절)
    out = insp_row(i, s)
    out.update(warnings=warnings, seq_no=seq, open_repair=open_repair, ncr_closed=closed)
    return out


def insp_delete(insp_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[삭제](작성만, 확정된 적이 없는 기록): 행을 지운다. 번호는 다시 쓰지 않는다(7.5절 "작성")."""
    s = sess(session)
    i = load(insp_seq, s)
    if nm(i.status, s) != "작성" or i.confirmed_at is not None:
        raise Conflict("작성 중이고 확정된 적이 없는 기록만 지웁니다.", code="bad_state")
    need(actor, input_func(i, s), s, "검사 기록을 지울")
    no = i.insp_no
    for model in (QiInspItem, QiInspGauge, QiNdeJoint, QiHydroStep):
        for r in s.scalars(select(model).where(model.insp_seq == i.insp_seq)):
            s.delete(r)
    for model in (QiNde, QiHydro):
        r = s.get(model, i.insp_seq)
        if r is not None:
            s.delete(r)
    s.flush()
    s.delete(i)
    s.flush()
    return {"insp_no": no, "deleted": True}


# ================================================================ 보기


def insp_row(i: QiInsp, s: Session) -> dict:
    """화면·POP이 쓰는 머리 한 줄(정함): `qi_insp`의 칸 + 이름 키 + `wo_no`·`proc_cd`·`inspector_name`·`link_insp_no`·`act_name`."""
    from ..md.models import MdProc

    d = row(i)
    w = s.get(WoWorkorder, i.wo_seq)
    p = s.get(MdProc, i.proc_seq)
    a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
    link = s.get(QiInsp, i.link_insp_seq) if i.link_insp_seq else None
    from .common import user_name, worker_name

    d.update(insp_form_name=nm(i.insp_form, s), mode_name=nm(i.mode, s), stage_name=nm(i.stage, s), insp_party_name=nm(i.insp_party, s),
             witness_kind_name=nm(i.witness_kind, s), judge_name=nm(i.judge, s), status_name=nm(i.status, s), wo_no=w.erp_wo_no if w else None,
             proc_cd=p.proc_cd if p else None, proc_name=p.proc_name if p else None, inspector_name=worker_name(i.inspector_seq, s),
             confirmed_by_name=user_name(i.confirmed_by, s), link_insp_no=link.insp_no if link else None, act_name=a.act_name if a else None,
             act_no=a.sort_no if a else None)
    return d


def insp_logs(insp_seq: int, *, session: Session | None = None) -> list[dict]:
    s = sess(session)
    from .common import user_name, worker_name

    return [{**row(lg), "event_name": nm(lg.event, s), "by_name": user_name(lg.by_user, s) or worker_name(lg.by_worker, s)}
            for lg in s.scalars(select(QiInspLog).where(QiInspLog.insp_seq == insp_seq).order_by(QiInspLog.log_seq))]


# ================================================================ 입회확인 기록 훅 (7.4절, request_services.register_witness_confirm)


def witness_confirm_hook(payload: dict, *, session: Session) -> dict:
    """05-05·P05-08 대리 입회 기록이 부르는 훅(서명·키는 `request_services.register_witness_confirm`의 표). 기능(`QI.WITNESS.PROXY`)은 부른 쪽이 봤다.

    - `save`·`confirm`: 입회확인 기록(검사방식 `입회확인`, 검사주체 = 입회자의 주체, 연결 검사번호 = 자체 기록)을 만들거나 고친다. 검사형태·시점·
      작업지시·활동·보수 차수는 자체 기록의 것. 항목은 자체 기록의 항목을 그대로 복사하고 항목판정은 입회자가 확인한 값(주지 않은 항목은 자체 판정 — 정함).
      의견·조건·명부 밖 입회자는 `remark`. 입회일 = 입회 일시의 날짜. `confirm`이면 `insp_confirm`(포인트 완료·IF-MES-07).
    - `correct`: `insp_correct`(정정중). `delete`: `insp_delete`(작성 중)."""
    s = session
    action = payload.get("action")
    actor = Actor(who=None, user_seq=payload.get("proxy_by"), worker_seq=payload.get("proxy_worker_seq"), term_seq=payload.get("term_seq"),
                  channel=payload.get("channel") or "관리화면")
    if action == "delete":
        insp_delete(payload["insp_seq"], actor=actor, session=s)
        return {"insp_seq": None, "insp_no": None, "status": None}
    if action == "correct":
        # 정정은 7.5절 규칙을 부른 사람 그대로 건다(본인·`qi.correct_days` 안이면 입력 기능, 아니면 `QI.CORRECT`). `who`가 None이면 시스템 호출.
        who = Actor(who=payload.get("proxy_who"), user_seq=payload.get("proxy_by"), worker_seq=payload.get("proxy_worker_seq"),
                    term_seq=payload.get("term_seq"), channel=payload.get("channel") or "관리화면")
        r = insp_correct(payload["insp_seq"], "입회 기록 정정", actor=who, session=s)
        return {"insp_seq": r["insp_seq"], "insp_no": r["insp_no"], "status": r["status_name"]}
    me = load(payload["link_insp_seq"], s)
    i = s.get(QiInsp, payload["insp_seq"]) if payload.get("insp_seq") else None
    if i is not None and nm(i.status, s) not in EDITABLE:
        if action == "confirm" and nm(i.status, s) == "확정":
            return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "status": "확정"}
        raise Conflict(f"입회확인 기록 {i.insp_no}이(가) {nm(i.status, s)}입니다. [정정] 뒤 고치십시오.", code="not_editable")
    at = payload.get("witness_at") or now()
    d = at.date() if isinstance(at, datetime) else to_date(at) or now().date()
    note = []
    if payload.get("opinion"):
        note.append(f"의견: {payload['opinion']}")
    if payload.get("condition"):
        note.append(f"조건: {payload['condition']}")
    free = None if payload.get("witness_seq") else free_witness_remark(payload.get("witness_name"), payload.get("witness_org"))
    remark = " / ".join(([free] if free else []) + note) or None
    if i is None:
        wo = s.get(WoWorkorder, me.wo_seq)
        a = s.get(QiItpAct, me.act_seq) if me.act_seq else None
        i = insp_new(wo=wo, form=nm(me.insp_form, s), mode="입회확인", stage=nm(me.stage, s), party=nm(payload["insp_party"], s), d=d, s=s,
                     actor=actor, act=a, req_seq=payload.get("req_seq") or me.req_seq, run_seq=payload.get("run_seq"),
                     repair_rev=me.repair_rev, sec_grade=me.sec_grade, remark=remark, link_insp_seq=me.insp_seq,
                     witness_seq=payload.get("witness_seq"), proxy_by=payload.get("proxy_by"), witness_way=payload.get("witness_way"),
                     witness_kind=payload.get("witness_kind"))
        _log(i, "입회연결", s, actor, changes=[{"field": "link_insp_no", "before": None, "after": me.insp_no}])
    else:
        i.insp_date, i.witness_seq, i.proxy_by, i.witness_way = d, payload.get("witness_seq"), payload.get("proxy_by"), payload.get("witness_way")
        i.remark = remark
        i.run_seq = payload.get("run_seq") or i.run_seq
    given = {int(x["insp_item_seq"]): x for x in (payload.get("items") or []) if x.get("insp_item_seq")}
    items = []
    for it in _items_of(me, s):
        g = given.get(it.insp_item_seq) or {}
        j = _code("6034", g.get("item_judge"), s, allowed=JUDGES) or it.item_judge
        items.append({"insp_item": s.get(MdInspItem, it.insp_item_seq), "result_value": it.result_value, "item_judge": j,
                      "note": (g.get("note") or None) and str(g["note"])[:200], "sort_no": it.sort_no})
    set_items(i, items, s)
    i.judge = cd("6034", judge_of([nm(x["item_judge"], s) for x in items]), s) if items else me.judge
    if payload.get("attach_group_seq"):
        i.attach_group_seq = int(payload["attach_group_seq"])
    s.flush()
    if action == "confirm":
        insp_confirm(i.insp_seq, actor=actor, judge=me.judge if not items else None, session=s)
    return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "status": nm(i.status, s)}


def _register_hook() -> None:
    from .request_services import register_witness_confirm

    register_witness_confirm(witness_confirm_hook)


_register_hook()
