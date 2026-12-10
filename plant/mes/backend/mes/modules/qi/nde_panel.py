"""P05-04 비파괴검사 패널 `QI_NDE`의 본문 — MES 05 7.10절 표의 `QI_NDE` 열, 5.4절, 03 5.2절(슬롯 규격). `qi/pop/nde.py`가 `@pop_panel`로 등록한다.

| 키 | 값 |
|---|---|
| `can_save` | 04 대상 이음(`joint_nde_targets(작업지시)`, 이 공정의 방법)이 있거나 작성 중 묶음이 있으면 참. 아니면 거짓과 `QI_NO_TARGET` |
| `can_proc_done` | ① 대상 이음이 빔(판정 안 된 용접 완료 이음 없음) ② 같은 생산계획 이음의 04 `wd_joint_nde` 중 이 공정 방법의 `대기`·`보류` 행이 없음(용접 전인 다음 차수 요구 = "재검사 대기" 포함) ③ 작성·정정중 묶음이 없음. 아니면 거짓과 `QI_NDE_OPEN`(①②, 문구 "RT 미판정 이음 n개"·"재검사 대기 n개(R1)")·`QI_NDE_DRAFT`(③) |
| `block_codes[]`·`messages[]` | 위 + 작성 중 묶음 장비의 `QI_GAUGE_INVALID`, 로그인 작업자가 판독 기능이 있는데 자격이 없으면 `QI_READER_NOT_QUALIFIED`(공정완료와는 무관한 표시) |
| `progress` | `{done: 판정된 이음(합격·불합격·면제), total: 이 작업지시가 검사할 모든 이음(요구 행), label: "판정"}` |
| `selection` | 화면이 고른 이음(`ctx["joint_seqs"]`·`ctx["selection"]{joint_seqs|joint_seq, insp_seq}`)과 그 묶음 검사번호. 고르지 않았으면 이 작업지시의 가장 최근 묶음의 불합격 이음, 그것도 없으면 None. `targets[]`는 `ncr_create`의 대상 모양 `{target_kind "이음", joint_seq, target_no, defect_rev, qty, judge_name}` |
| `pending_input` | 작성·정정중 묶음에 미판독 이음이 있으면 참 |

`on_close(ctx)`: 막지 않는다. 작성 중 묶음이 있으면 경고. `linked_count(result_seq)`: 그 실적의 촬영·판독 이음 행 수 + 그 실적에 묶인 비파괴 검사 기록 수.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..md.services import md_proc_insp_items
from ..sy.services import has_func
from ..wo.models import WoWorkorder
from . import nde_services as nde
from .common import cd, nm, sess
from .models import QiInsp, QiInspGauge, QiNde, QiNdeJoint

__all__ = ["panel_state", "panel_on_close", "panel_linked_count", "proc_methods", "plan_rows"]


def _wo_seq(ctx: dict) -> int | None:
    w = ctx.get("wo") or {}
    return w.get("wo_seq") if isinstance(w, dict) else getattr(w, "wo_seq", None)


def proc_methods(wo: WoWorkorder, s: Session) -> list[dict]:
    """이 공정의 ERP 검사항목 중 RT·UT·MT·PT·VT(5.4절 "방법")."""
    seen, out = set(), []
    for p in md_proc_insp_items(wo.proc_seq, session=s):
        if p["insp_item_cd"] in nde.NDE_METHODS and p["insp_item_seq"] not in seen:
            seen.add(p["insp_item_seq"])
            out.append({"insp_item_seq": p["insp_item_seq"], "insp_item_cd": p["insp_item_cd"], "insp_item_name": p["insp_item_name"]})
    return out


def plan_rows(wo: WoWorkorder, methods: set[int], s: Session) -> list:
    """같은 생산계획 이음(무효 제외)의 04 요구 행(보수 취소로 무효 표시한 행 제외) 중 이 방법들. 04 `wd_joint`·`wd_joint_nde`를 읽기만 한다."""
    from ..wd.models import WdJoint, WdJointNde
    from ..wd.weld_services import VOID_NOTE

    wos = list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq == wo.plan_seq)))
    if not wos or not methods:
        return []
    q = (select(WdJointNde, WdJoint).join(WdJoint, WdJoint.joint_seq == WdJointNde.joint_seq)
         .where(WdJoint.wo_seq.in_(wos), WdJoint.is_void == False, WdJointNde.insp_item_seq.in_(list(methods))))  # noqa: E712
    return [(n, j) for n, j in s.execute(q) if not (n.src_note or "").startswith(VOID_NOTE)]


def _drafts(wo_seq: int, s: Session) -> list[QiInsp]:
    return list(s.scalars(select(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.insp_form == cd("5512", "비파괴검사", s),
                                               QiInsp.status.in_([cd("5509", "작성", s), cd("5509", "정정중", s)]))))


def _selection(ctx: dict, wo: WoWorkorder, s: Session) -> dict | None:
    sel = ctx.get("selection") if isinstance(ctx.get("selection"), dict) else {}
    want = ctx.get("joint_seqs") or sel.get("joint_seqs") or ([sel["joint_seq"]] if sel.get("joint_seq") else [])
    insp_seq = ctx.get("insp_seq") or sel.get("insp_seq")
    form = cd("5512", "비파괴검사", s)
    if insp_seq:
        i = s.get(QiInsp, int(insp_seq))
    else:
        i = None
        q = select(QiInsp).where(QiInsp.wo_seq == wo.wo_seq, QiInsp.insp_form == form, QiInsp.status != cd("5509", "취소", s))
        if want:
            q = q.join(QiNdeJoint, QiNdeJoint.insp_seq == QiInsp.insp_seq).where(QiNdeJoint.joint_seq.in_([int(x) for x in want]))
        i = s.scalars(q.order_by(QiInsp.insp_seq.desc())).first()
    if i is None:
        return None
    rows = list(s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq).order_by(QiNdeJoint.joint_no)))
    if want:
        rows = [r for r in rows if r.joint_seq in {int(x) for x in want}]
    else:
        rows = [r for r in rows if nm(r.judge, s) == "불합격"]
    if not rows:
        return None
    return {"targets": [{"target_kind": "이음", "joint_seq": r.joint_seq, "target_no": r.joint_no, "defect_rev": r.repair_rev, "qty": 1,
                         "judge_name": nm(r.judge, s)} for r in rows], "insp_seq": i.insp_seq, "insp_no": i.insp_no}


def panel_state(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    wo = s.get(WoWorkorder, wo_seq) if wo_seq else None
    if wo is None:
        return {"can_save": False, "can_proc_done": True, "block_codes": [], "messages": [], "progress": None, "pending_input": False,
                "selection": None}
    methods = proc_methods(wo, s)
    mset = {m["insp_item_seq"] for m in methods}
    mname = "·".join(m["insp_item_cd"] for m in methods) or "NDE"
    targets = [t for t in nde.nde_targets(wo.wo_seq, None, s) if t["insp_item_seq"] in mset]
    tkeys = {(t["joint_seq"], t["repair_rev"], t["insp_item_seq"]) for t in targets}
    drafts = _drafts(wo.wo_seq, s)
    codes, extra, msgs = [], [], []
    if not targets and not drafts:
        extra.append("QI_NO_TARGET")
    rows = plan_rows(wo, mset, s)
    open_ = [(n, j) for n, j in rows if nm(n.req_status, s) in ("대기", "보류")]
    unjudged = [x for x in open_ if (x[1].joint_seq, n_rev(x[0]), x[0].insp_item_seq) in tkeys]
    retest = [x for x in open_ if x not in unjudged]
    if unjudged:
        msgs.append(f"{mname} 미판정 이음 {len(unjudged)}개")
    if retest:
        revs = sorted({n.repair_rev for n, _ in retest})
        msgs.append(f"재검사 대기 {len(retest)}개(" + ",".join(f"R{r}" for r in revs) + ")")
    if open_:
        codes.append("QI_NDE_OPEN")
    if drafts:
        codes.append("QI_NDE_DRAFT")
        msgs.append("작성 중 묶음 " + ", ".join(d.insp_no for d in drafts) + " — 확정 필요")
    from ..cl.services import gauge_valid

    for d in drafts:
        g = s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == d.insp_seq)).first()
        if g is not None:
            gv = gauge_valid(g.gauge_no, d.insp_date, session=s)
            if not gv["valid"] and gv["block"]:
                extra.append("QI_GAUGE_INVALID")
                msgs.append(f"장비 {g.gauge_no}: {gv['message']}")
                break
    worker = ctx.get("worker_seq")
    if worker and methods and has_func(worker, "QI.NDE.READ", session=s):
        from .cert_services import inspector_qualified

        if not any(inspector_qualified(worker, m["insp_item_seq"], session=s)["ok"] for m in methods):
            extra.append("QI_READER_NOT_QUALIFIED")
            msgs.append("판독 자격 없음 — 로그인 작업자")
    judged = [n for n, _ in rows if nm(n.req_status, s) in ("합격", "불합격", "면제")]
    pending = any(nm(r.judge, s) == "미판독" for d in drafts for r in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == d.insp_seq)))
    return {"can_save": bool(targets or drafts), "can_proc_done": not codes, "block_codes": codes + extra, "messages": msgs,
            "progress": {"done": len(judged), "total": len(rows), "label": "판정"}, "pending_input": pending,
            "selection": _selection(ctx, wo, s)}


def n_rev(n) -> int:
    return int(n.repair_rev or 0)


def panel_on_close(ctx: dict, *, session: Session | None = None) -> dict:
    s = sess(session)
    wo_seq = _wo_seq(ctx)
    drafts = _drafts(wo_seq, s) if wo_seq else []
    return {"block": False, "warnings": ["작성 중 묶음 " + ", ".join(d.insp_no for d in drafts) + " — 확정 필요"] if drafts else []}


def panel_linked_count(result_seq: int, *, session: Session | None = None) -> int:
    s = sess(session)
    read = s.scalar(select(func.count()).select_from(QiNdeJoint).where(QiNdeJoint.read_result_seq == result_seq)) or 0
    shot = s.scalar(select(func.count()).select_from(QiNdeJoint).join(QiNde, QiNde.insp_seq == QiNdeJoint.insp_seq)
                    .where(QiNde.shoot_result_seq == result_seq, QiNdeJoint.shot_at.is_not(None))) or 0
    recs = s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.result_seq == result_seq, QiInsp.insp_form == cd("5512", "비파괴검사", s),
                                                                   QiInsp.status != cd("5509", "취소", s))) or 0
    return int(read + shot + recs)
