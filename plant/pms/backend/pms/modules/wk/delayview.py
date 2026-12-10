"""03-08 지연 관리(설계서 03 5.8절)의 조회 자료 만들기: 지표 카드(머리), 지연 작업·Over-run·원인(NCR·조달)·Catch-Up Plan·진척 추이 표.

데이터는 03 자기 테이블(`wk_task_state`·`wk_overrun`·`wk_catchup*`·`wk_project_delay`)과 02(예상 일정·납기 여유)·04(지연 이슈 번호)·05(원인)를 읽기만 한다.
카드를 누르면 그 조건으로 탭이 걸러진다(`card`): `delay`·`slow`·`overrun`·`overrun_2w`·`overrun_unconf`·`catchup`·`catchup_late`.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..pj.models import PjProject, WbTask, WbTaskAssign
from ..sy.models import SyDept, SyUser
from . import catchup as cu
from . import overrun as ov
from . import judge
from .common import blockers, cd, load_tasks, nm, title_of, today, user_names
from .models import WkCatchup, WkCatchupAction, WkCatchupTask, WkOverrun, WkOverrunRef, WkProjectDelay, WkTaskState
from .views import module_names, unit_text

CARDS = ("delay", "slow", "overrun", "overrun_2w", "overrun_unconf", "catchup", "catchup_late")


def _pct(v) -> float | None:
    return None if v is None else float(v)


def _owner_names(s: Session, task_seqs: list[int]) -> dict[int, str]:
    """작업 대표 담당자 이름(02 `wb_task_assign`)."""
    if not task_seqs:
        return {}
    rows = s.execute(select(WbTaskAssign.task_seq, WbTaskAssign.user_seq, WbTaskAssign.is_main).where(WbTaskAssign.task_seq.in_(task_seqs))
                     .order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)).all()
    first: dict[int, int] = {}
    for t, u, _m in rows:
        first.setdefault(t, u)
    names = user_names(s, set(first.values()))
    return {t: names.get(u, "") for t, u in first.items()}


def _issue_labels(s: Session, issue_seqs: list[int]) -> dict[int, str]:
    if not issue_seqs:
        return {}
    try:
        from pms.modules.gr.models import IsIssue
    except ImportError:
        return {}
    return {i.issue_seq: f"I-{i.issue_no:03d}" for i in s.scalars(select(IsIssue).where(IsIssue.issue_seq.in_(issue_seqs)))}


def _blocker_text(b: dict | None) -> str:
    if not b:
        return ""
    parts = []
    if b.get("ncrs"):
        parts.append(f"NCR {len(b['ncrs'])}")
    if b.get("mats"):
        parts.append(f"자재 {len(b['mats'])}")
    return " · ".join(parts)


def _catchup_of_tasks(s: Session, pjt_seq: int) -> dict[int, WkCatchup]:
    """작업마다 취소가 아닌 가장 나중 Catch-Up Plan."""
    rows = s.execute(select(WkCatchupTask.task_seq, WkCatchup).join(WkCatchup, WkCatchup.catchup_seq == WkCatchupTask.catchup_seq).where(
        WkCatchup.pjt_seq == pjt_seq, WkCatchup.status_cd != cd(s, "3090", "취소")).order_by(WkCatchup.catchup_seq)).all()
    return {t: c for t, c in rows}


def _ov_text(o: WkOverrun | None) -> str:
    if o is None:
        return ""
    return f"+{o.overrun_days}일 ({'계획반영' if nm(o.status_cd) == '계획반영' else o.expect_finish.strftime('%m-%d')}, {nm(o.status_cd)})"


# ---------------------------------------------------------------- 표


def delay_rows(s: Session, p: PjProject, card: str | None, alert_days: int) -> list[dict]:
    tasks = {t.task_seq: t for t in load_tasks(s, p.pjt_seq)}
    states = list(s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == p.pjt_seq, WkTaskState.leaf_total.is_(None))
                            .order_by(WkTaskState.task_seq)))
    st_delay, st_slow = cd(s, "3010", "지연"), cd(s, "3020", "지연진행")
    overruns = judge.open_overruns(s, p.pjt_seq)
    picked = []
    for st in states:
        o = overruns.get(st.task_seq)
        is_delay, is_slow = st.status_cd == st_delay, st.work_status_cd == st_slow
        if card == "delay":
            ok = is_delay
        elif card == "slow":
            ok = is_slow
        elif card == "overrun":
            ok = o is not None
        elif card == "overrun_2w":
            ok = o is not None and o.overrun_days >= alert_days
        elif card == "catchup":
            ok = False
        else:
            ok = is_delay or is_slow or o is not None  # 기본(5.8절)
        if ok and st.task_seq in tasks:
            picked.append(st)
    seqs = [st.task_seq for st in picked]
    mods = module_names(s, [tasks[x] for x in seqs])
    owners = _owner_names(s, seqs)
    blk = blockers(s, [tasks[x].task_key for x in seqs])
    issues = _issue_labels(s, [st.delay_issue_seq for st in picked if st.delay_issue_seq])
    cus = _catchup_of_tasks(s, p.pjt_seq)
    out = []
    for st in picked:
        t = tasks[st.task_seq]
        o = overruns.get(st.task_seq)
        c = cus.get(st.task_seq)
        out.append({
            "task_seq": t.task_seq, "pjt_seq": p.pjt_seq, "overrun_seq": o.overrun_seq if o else None, "task_key": t.task_key,
            "disp_id": t.wbs_no or t.disp_id, "task_name": title_of(s, t), "module_name": mods.get(t.task_seq, ""), "unit_text": unit_text(t),
            "owner_name": owners.get(t.task_seq, ""), "plan_from": t.plan_from, "plan_to": t.plan_to, "act_from": t.act_from,
            "rate": int(t.done_rate or 0), "plan_rate": _pct(st.plan_rate), "status_cd": st.status_cd, "work_status_cd": st.work_status_cd,
            "delay_type_cd": st.delay_type_cd, "delay_days": st.delay_days or 0, "fc_to": t.fc_to, "total_float": t.total_float,
            "cause_text": _blocker_text(blk.get(t.task_key)), "issue_text": issues.get(st.delay_issue_seq, "") if st.delay_issue_seq else "",
            "overrun_text": _ov_text(o), "catchup_text": c.catchup_no if c else "", "is_gate": bool(st.is_gate)})
    out.sort(key=lambda r: (r["status_cd"] != st_delay, -r["delay_days"], r["task_seq"]))
    return out


def overrun_rows(s: Session, p: PjProject, card: str | None, alert_days: int, wait_days: int) -> list[dict]:
    q = select(WkOverrun).where(WkOverrun.pjt_seq == p.pjt_seq, WkOverrun.status_cd != cd(s, "3070", "취소")).order_by(WkOverrun.reg_at.desc(), WkOverrun.overrun_seq.desc())
    rows = list(s.scalars(q))
    open_cds = set(ov.open_codes(s))
    d = today()
    if card in ("overrun", "overrun_2w", "overrun_unconf"):
        rows = [o for o in rows if o.status_cd in open_cds]
    if card == "overrun_2w":
        rows = [o for o in rows if o.overrun_days >= alert_days]
    if card == "overrun_unconf":
        rows = [o for o in rows if nm(o.status_cd) == "등록"]
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_([o.task_seq for o in rows] or [-1])))}
    names = user_names(s, [o.reg_by for o in rows] + [o.confirmed_by for o in rows])
    cus = {c.catchup_seq: c.catchup_no for c in s.scalars(select(WkCatchup).where(WkCatchup.catchup_seq.in_([o.catchup_seq for o in rows if o.catchup_seq] or [-1])))}
    out = []
    for o in rows:
        t = tasks.get(o.task_seq)
        out.append({"overrun_seq": o.overrun_seq, "pjt_seq": o.pjt_seq, "task_seq": o.task_seq, "reg_at": o.reg_at,
                    "task_name": title_of(s, t) if t else "", "reg_name": names.get(o.reg_by, ""), "plan_finish": o.plan_finish,
                    "overrun_days": o.overrun_days, "expect_finish": o.expect_finish, "cause_cd": o.cause_cd, "cause_text": o.cause_text,
                    "ref_text": ov.ref_text(s, o.overrun_seq), "status_cd": o.status_cd, "alerted_at": o.alerted_at,
                    "confirm_name": names.get(o.confirmed_by, "") if o.confirmed_by else "", "confirmed_at": o.confirmed_at,
                    "confirm_text": o.confirm_text, "catchup_no": cus.get(o.catchup_seq, "") if o.catchup_seq else "",
                    "unconfirmed_days": (d - o.alerted_at.date()).days if (nm(o.status_cd) == "등록" and o.alerted_at) else None})
    return out


def _dept_names(s: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    return {x.dept_seq: x.dept_name for x in s.scalars(select(SyDept).where(SyDept.dept_seq.in_(ids or {-1})))}


def _ref_map(s: Session, pjt_seq: int) -> dict[tuple[str, int], list[str]]:
    """열린 Over-run에 걸린 근거: (구분, 번호) → 'Over-run +21일' 문구 목록."""
    out: dict[tuple[str, int], list[str]] = {}
    open_cds = ov.open_codes(s)
    for r, o in s.execute(select(WkOverrunRef, WkOverrun).join(WkOverrun, WkOverrun.overrun_seq == WkOverrunRef.overrun_seq).where(
            WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(open_cds))).all():
        out.setdefault((r.ref_type, r.ref_seq), []).append(f"+{o.overrun_days}일")
    return out


def cause_rows(s: Session, p: PjProject) -> tuple[list[dict], list[dict]]:
    """원인 탭의 두 표: 미결 NCR(05 `list_ncr`), 경고·주의 조달(05 `list_mat`). 05가 아직 본문이 없으면 빈 목록."""
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return [], []
    tasks = {t.task_key: t for t in load_tasks(s, p.pjt_seq)}
    refs = _ref_map(s, p.pjt_seq)
    ncr_src = mf.list_ncr(s, pjt_seq=p.pjt_seq, status="open") or []
    mat_src = mf.list_mat(s, pjt_seq=p.pjt_seq, alert="alert") or []
    depts = _dept_names(s, [r.get("action_dept_seq") for r in ncr_src] + [r.get("action_dept_seq") for r in mat_src])
    ncr = []
    for r in ncr_src:
        t = tasks.get(r.get("task_key"))
        ncr.append({"ncr_seq": r.get("ncr_seq"), "pjt_seq": p.pjt_seq, "ncr_no": r.get("ncr_no"), "task_name": title_of(s, t) if t else "",
                    "unit_text": f"{r['unit_seq']:02d}" if r.get("unit_seq") else "", "proc_name": r.get("proc_name"), "disp_kind": r.get("disp_kind"),
                    "status": r.get("status"), "action_dept": depts.get(r.get("action_dept_seq"), ""), "age_days": r.get("age_days"),
                    "overrun_text": ", ".join(refs.get(("NCR", r.get("ncr_seq")), []))})
    mat = []
    for r in mat_src:
        ut = tasks.get(r.get("use_task_key") or r.get("proc_task_key"))
        mat.append({"mat_seq": r.get("mat_seq"), "pjt_seq": p.pjt_seq, "item_name": r.get("item_name"),
                    "unit_text": f"{r['unit_seq']:02d}" if r.get("unit_seq") else "", "stage": r.get("stage"), "orig_due_date": r.get("orig_due_date"),
                    "cur_due_date": r.get("cur_due_date"), "erp_delay_days": r.get("erp_delay_days"), "last_po_no": r.get("last_po_no"),
                    "alert_kind": r.get("alert_kind"), "use_task_name": title_of(s, ut) if ut else "", "action_dept": depts.get(r.get("action_dept_seq"), ""),
                    "overrun_text": ", ".join(refs.get(("조달", r.get("mat_seq")), []))})
    return ncr, mat


def catchup_rows(s: Session, p: PjProject, card: str | None) -> list[dict]:
    d = today()
    rows = list(s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == p.pjt_seq).order_by(WkCatchup.catchup_seq.desc())))
    out = []
    for c in rows:
        st = nm(c.status_cd)
        acts = cu.actions_of(s, c.catchup_seq)
        done = sum(1 for a in acts if nm(a.status_cd) == "완료")
        late = sum(1 for a in acts if a.due_date and a.due_date < d and nm(a.status_cd) not in ("완료", "취소") and st not in ("완료", "취소"))
        if card == "catchup" and st != "진행":
            continue
        if card == "catchup_late" and not late:
            continue
        out.append({"catchup_seq": c.catchup_seq, "pjt_seq": p.pjt_seq, "catchup_no": c.catchup_no, "title": c.title, "method_cd": c.method_cd,
                    "target_cnt": len(cu.targets_of(s, c.catchup_seq)), "target_finish": c.target_finish,
                    "deliv_text": "있음" if c.deliv_impact_yn else "없음", "status_cd": c.status_cd,
                    "approver_name": user_names(s, [c.approver_seq]).get(c.approver_seq, "") if c.approver_seq else "", "decided_at": c.decided_at,
                    "applied_text": f"{c.applied_bl_no} ({c.applied_at:%Y-%m-%d})" if c.applied_at else "", "action_text": f"{done}/{len(acts)} (기한 지남 {late})",
                    "result_cd": c.result_cd})
    return out


def trend_rows(s: Session, p: PjProject) -> list[dict]:
    """기준일별 계획·실적 진척률(최근 12주, `wk_project_delay`)."""
    since = today() - timedelta(weeks=12)
    return [{"pjt_seq": p.pjt_seq, "base_date": r.base_date, "base_plan_rate": _pct(r.base_plan_rate), "cur_plan_rate": _pct(r.cur_plan_rate),
             "rate": _pct(r.rate), "judge_cd": r.judge_cd} for r in s.scalars(select(WkProjectDelay).where(
                 WkProjectDelay.pjt_seq == p.pjt_seq, WkProjectDelay.base_date >= since).order_by(WkProjectDelay.base_date))]


# ---------------------------------------------------------------- 지표 카드 (머리)


def head_cards(s: Session, p: PjProject, alert_days: int, user_seq: int) -> dict[str, Any]:
    from ..pj import services as pj
    from .services import wk_project_delay_get

    d = today()
    pd = wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=d)
    gap = pd["gap"]
    states = [st for st in s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == p.pjt_seq, WkTaskState.leaf_total.is_(None)))]
    st_delay, st_slow = cd(s, "3010", "지연"), cd(s, "3020", "지연진행")
    delayed = [st for st in states if st.status_cd == st_delay]
    start_n = sum(1 for st in delayed if nm(st.delay_type_cd) == "착수지연")
    slow_n = sum(1 for st in states if st.work_status_cd == st_slow)
    opens = judge.open_overruns(s, p.pjt_seq)
    n_2w = sum(1 for o in opens.values() if o.overrun_days >= alert_days)
    n_unconf = sum(1 for o in opens.values() if nm(o.status_cd) == "등록")
    cus = list(s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == p.pjt_seq)))
    active = [c for c in cus if nm(c.status_cd) == "진행"]
    late = 0
    for c in cus:
        if nm(c.status_cd) in ("완료", "취소"):
            continue
        late += sum(1 for a in cu.actions_of(s, c.catchup_seq) if a.due_date and a.due_date < d and nm(a.status_cd) not in ("완료", "취소"))
    # 예상 완료 · 납기 여유(02): PROJECT 행 예상완료와 초기계획 완료일의 차, 호기별 여유 중 가장 작은 값
    tasks = load_tasks(s, p.pjt_seq)
    root = next((t for t in tasks if t.parent_seq is None), None)
    bl = pj.get_baseline(s, pjt_seq=p.pjt_seq, which="초기")
    bl_to = (bl["head"]["plan_to"] or max((x["plan_to"] for x in bl["tasks"] if x["plan_to"]), default=None)) if bl["head"] else None
    fc = root.fc_to if root else None
    flagged_units = {t.unit_seq for t in tasks if t.unit_seq and (t.task_seq in opens)}
    flagged_units |= {t.unit_seq for t in tasks if t.unit_seq and t.task_seq in {x.task_seq for c in active for x in cu.targets_of(s, c.catchup_seq)}}
    units = pj.unit_forecast(s, pjt_seq=p.pjt_seq)
    floats = [(u["due_float"], u["unit_seq"]) for u in units if u.get("due_float") is not None]
    fc_text = f"{fc} (" + (f"{bl['head']['bl_no']} 대비 {(fc - bl_to).days:+d}일" if (fc and bl_to) else "기준선 없음") + ")" if fc else "-"
    if floats:
        lo = min(floats)
        fc_text += f" · 최소 여유 {lo[1]}호기 {lo[0]:+d}일"
        marks = [f"{u['unit_seq']}호기 {u['due_float']:+d}일" + ("(Over-run·Catch-Up)" if u["unit_seq"] in flagged_units else "") for u in units if u.get("due_float") is not None]
        fc_text += " · " + ", ".join(marks)
    cur = pd["cur_plan_rate"]
    return {
        "pjt_seq": p.pjt_seq, "pjt_name": p.pjt_name, "judge_cd": pd["judge_cd"],
        "judge_text": (f"{pd['baseline_no'] or ''} 대비 {-gap:+.1f}%p".strip() if gap is not None else "판정 불가"),
        "base_plan_rate": pd["base_plan_rate"], "rate": pd["rate"],
        "cur_plan_text": (f"현재 계획({pd['cur_bl_no']}) 기준 계획 진척률 {cur}%, 차이 {abs(cur - pd['rate']):.1f}%p" if (cur is not None and pd["rate"] is not None) else ""),
        "fc_text": fc_text,
        "delay_text": f"지연 {len(delayed)} (착수지연 {start_n} / 완료지연 {len(delayed) - start_n}) · 지연진행 {slow_n}",
        "overrun_text": f"열림 {len(opens)} (2주 이상 {n_2w}, 미확인 {n_unconf})",
        "catchup_text": f"진행 {len(active)} / 기한 지남 {late}",
        "delay_cnt": len(delayed), "slow_cnt": slow_n, "overrun_cnt": len(opens), "overrun_2w_cnt": n_2w, "overrun_unconf_cnt": n_unconf,
        "catchup_active_cnt": len(active), "catchup_late_cnt": late, "is_pm": user_seq == p.pm_user_seq,
    }
