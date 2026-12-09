"""03 화면(03-01·03-04·03-06·03-07)이 같이 쓰는 행 만들기와 일괄 처리 (PMS 03 5.1·5.4·5.6·5.7절).

화면 코드는 `screens/`에 있고 이 파일은 조회 행을 만들고 일괄 처리(건마다 저장점)를 한다. 목록은 01 `visible_projects`로 한 번에 거른다(행마다 판정하지 않는다).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Callable

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session, aliased

from plant_common.errors import AppError, Invalid
from plant_common.screen import ScreenContext

from ..pj.models import PjProject, WbStage, WbTask, WbTaskAssign
from ..sy.access import visible_projects
from ..sy.models import SyUser
from ..sy.services import config
from . import judge
from .common import (
    HUNDRED, assignees, blockers, cd, deliv_check, is_gate_task, nm, resolve_approver, title_of, today, user_names,
)
from .models import WkActualReq, WkTaskState

STATUS_ORDER = {"지연": 0, "진행중": 1, "시작전": 2, "완료": 3}


def d_(v) -> date | None:
    """조회조건·행 값을 날짜로(이미 날짜면 그대로)."""
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def leaf_query(s: Session):
    """말단 작업(하위 없는 TASK) 조건."""
    child = aliased(WbTask)
    return and_(WbTask.task_type_cd == cd(s, "2004", "TASK"), ~exists().where(child.parent_seq == WbTask.task_seq))


def module_names(s: Session, tasks: list[WbTask]) -> dict[int, str]:
    """작업 위의 가장 가까운 모듈(없으면 STAGE) 이름."""
    ids = {t.parent_seq for t in tasks if t.parent_seq}
    out: dict[int, str] = {}
    seen: dict[int, WbTask] = {}
    for _ in range(6):
        if not ids:
            break
        rows = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_(ids)))}
        seen.update(rows)
        ids = {r.parent_seq for r in rows.values() if r.parent_seq and r.parent_seq not in seen}
    mod, stg = cd(s, "2004", "모듈"), cd(s, "2004", "STAGE")
    for t in tasks:
        p, hit = seen.get(t.parent_seq), None
        while p is not None and hit is None:
            if p.task_type_cd in (mod, stg):
                hit = title_of(s, p)
            p = seen.get(p.parent_seq)
        out[t.task_seq] = hit or ""
    return out


def unit_text(t: WbTask) -> str:
    return f"{t.unit_seq:02d}" if t.unit_seq else ""


def overrun_text(o) -> str | None:
    if o is None:
        return None
    return f"+{o.overrun_days}일 ({'계획반영' if nm(o.status_cd) == '계획반영' else o.expect_finish.strftime('%m-%d')})"


def rate_int(v) -> int:
    return int(v or 0)


def approved_values(t: WbTask) -> tuple:
    return (t.act_from, t.act_to, rate_int(t.done_rate))


def my_task_rows(s: Session, ctx: ScreenContext, cond: dict) -> tuple[list[dict], dict[str, int]]:
    """03-01 5.1절 `내 작업` 행과 상태 건수. 나에게 배정된 말단 작업 중 종료 프로젝트가 아닌 것(홀드는 `홀드 포함`)."""
    uid = ctx.user.user_seq
    q = (select(WbTask, PjProject).join(PjProject, PjProject.pjt_seq == WbTask.pjt_seq)
         .join(WbTaskAssign, and_(WbTaskAssign.task_seq == WbTask.task_seq, WbTaskAssign.user_seq == uid))
         .where(leaf_query(s), WbTask.pjt_seq.in_(visible_projects(s, uid)), PjProject.mgmt_status_cd != cd(s, "2002", "종료")))
    if not cond.get("include_hold"):
        q = q.where(PjProject.mgmt_status_cd != cd(s, "2002", "홀드"))
    if cond.get("pjt_seq"):
        q = q.where(WbTask.pjt_seq == int(cond["pjt_seq"]))
    if d_(cond.get("period_from")):
        q = q.where(WbTask.plan_to >= d_(cond["period_from"]))
    if d_(cond.get("period_to")):
        q = q.where(WbTask.plan_to <= d_(cond["period_to"]))
    pairs = list(s.execute(q.order_by(WbTask.plan_to, WbTask.task_seq)).all())
    tasks = [t for t, _ in pairs]
    ids = [t.task_seq for t in tasks]
    projs = {p.pjt_seq: p for _, p in pairs}
    states = {r.task_seq: r for r in s.scalars(select(WkTaskState).where(WkTaskState.task_seq.in_(ids or [-1])))}
    doing = {r.task_seq: r for r in s.scalars(select(WkActualReq).where(WkActualReq.task_seq.in_(ids or [-1]),
                                                                      WkActualReq.req_status_cd == cd(s, "3030", "진행중")))}
    drafts = {r.task_seq: r for r in s.scalars(select(WkActualReq).where(WkActualReq.task_seq.in_(ids or [-1]),
                                                                       WkActualReq.req_status_cd == cd(s, "3030", "작성")))}
    dv = deliv_check(s, ids)
    mods = module_names(s, tasks)
    ovs = {}
    for pid in {t.pjt_seq for t in tasks}:
        ovs.update(judge.open_overruns(s, pid))
    gates = {t.task_seq for t in tasks if is_gate_task(s, t.task_seq)}
    appr = {}
    for t in tasks:
        a = resolve_approver(s, t.task_key).get("user_seq")
        appr[t.task_seq] = a
    names = user_names(s, appr.values())
    rejected_prev = {r.prev_req_seq for r in drafts.values() if r.prev_req_seq}
    rej = {r.req_seq for r in s.scalars(select(WkActualReq).where(WkActualReq.req_seq.in_(rejected_prev or {-1}),
                                                                WkActualReq.req_status_cd == cd(s, "3030", "반려")))}
    done_cd = cd(s, "3010", "완료")
    rows, counts = [], {"all": 0, "todo": 0, "doing": 0, "delay": 0, "done": 0}
    for t in tasks:
        st = states.get(t.task_seq)
        status_cd = st.status_cd if st else t.status_cd
        work_cd = st.work_status_cd if st else t.prog_status_cd
        sname = nm(status_cd) or ("완료" if (t.done_rate or 0) >= 100 else "시작전")
        counts["all"] += 1
        counts[{"시작전": "todo", "진행중": "doing", "지연": "delay", "완료": "done"}.get(sname, "todo")] += 1
        if t.task_seq in doing and not cond.get("approval_box"):
            continue  # 진행중 요청이 있는 작업은 기본 목록에서 빠진다
        want = cond.get("status_cd")
        if want and status_cd != want:
            continue
        if not want and sname == "완료" and not cond.get("include_done"):
            continue
        dr = drafts.get(t.task_seq)
        shown = (dr.act_from, dr.act_to, dr.rate) if dr else approved_values(t)
        info = dv.get(t.task_seq) or {}
        mark = ("O" if info.get("registered") else "X") if info.get("is_required") else "—"
        o = ovs.get(t.task_seq)
        rows.append({
            "task_seq": t.task_seq, "pjt_seq": t.pjt_seq, "task_key": t.task_key, "pjt_name": projs[t.pjt_seq].pjt_name,
            "pjt_no": projs[t.pjt_seq].erp_pjt_no, "disp_id": t.wbs_no or str(t.disp_id or ""), "task_name": title_of(s, t),
            "task_flag_cd": t.task_flag_cd, "module_name": mods.get(t.task_seq, ""), "unit_text": unit_text(t), "proc_cd": t.proc_cd,
            "approver_name": names.get(appr.get(t.task_seq)), "work_status_cd": work_cd, "status_cd": status_cd,
            "delay_days": (st.delay_days if st and sname == "지연" else 0), "plan_from": t.plan_from, "plan_to": t.plan_to,
            "act_from": shown[0], "act_to": shown[1], "rate": shown[2], "is_draft": dr is not None, "deliv_mark": mark,
            "overrun_text": overrun_text(o), "overrun_days": o.overrun_days if o else None,
            "req_text": ("게이트" if t.task_seq in gates else ("반려" if dr and dr.prev_req_seq in rej else ("미요청" if dr else ""))),
            "is_gate": t.task_seq in gates, "has_act_start": t.act_from is not None, "_order": STATUS_ORDER.get(sname, 9)})
    rows.sort(key=lambda r: (r["_order"], r["plan_to"] or date.max, r["task_seq"]))
    for r in rows:
        r.pop("_order")
    return rows, counts


def request_rows(s: Session, ctx: ScreenContext, cond: dict) -> tuple[list[dict], dict[str, int]]:
    """03-01 승인함 리스트 보기(5.1절): 내가 요청자이거나 내가 담당인 작업의 요청(작성 제외). 기간 기본값은 최근 90일."""
    uid = ctx.user.user_seq
    mine = select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == uid)
    q = select(WkActualReq).where(WkActualReq.req_status_cd != cd(s, "3030", "작성"), WkActualReq.pjt_seq.in_(visible_projects(s, uid)),
                                  (WkActualReq.requester_seq == uid) | WkActualReq.task_seq.in_(mine))
    lo, hi = d_(cond.get("period_from")) or today() - timedelta(days=90), d_(cond.get("period_to"))
    q = q.where(WkActualReq.req_at >= datetime.combine(lo, time.min))
    if hi:
        q = q.where(WkActualReq.req_at < datetime.combine(hi + timedelta(days=1), time.min))
    if cond.get("pjt_seq"):
        q = q.where(WkActualReq.pjt_seq == int(cond["pjt_seq"]))
    reqs = list(s.scalars(q.order_by(WkActualReq.req_at.desc(), WkActualReq.req_seq.desc())))
    counts = {"req_doing": 0, "req_withdrawn": 0, "req_rejected": 0, "req_approved": 0, "req_all": len(reqs)}
    key = {"진행중": "req_doing", "회수": "req_withdrawn", "반려": "req_rejected", "승인완료": "req_approved"}
    for r in reqs:
        counts[key[nm(r.req_status_cd)]] += 1
    if cond.get("req_status_cd"):
        reqs = [r for r in reqs if r.req_status_cd == cond["req_status_cd"]]
    return [_req_row(s, r, uid) for r in reqs], counts


def _lookups(s: Session, reqs: list[WkActualReq]) -> dict[str, Any]:
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({r.task_seq for r in reqs} or {-1})))}
    projs = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({r.pjt_seq for r in reqs} or {-1})))}
    users = user_names(s, [x for r in reqs for x in (r.requester_seq, r.approver_seq, r.decided_by)])
    return {"tasks": tasks, "projs": projs, "users": users}


def _req_row(s: Session, r: WkActualReq, uid: int) -> dict:
    lk = _lookups(s, [r])
    t, p = lk["tasks"].get(r.task_seq), lk["projs"].get(r.pjt_seq)
    return {"req_seq": r.req_seq, "task_seq": r.task_seq, "pjt_seq": r.pjt_seq, "pjt_name": p.pjt_name if p else "", "pjt_no": p.erp_pjt_no if p else "",
            "disp_id": (t.wbs_no or str(t.disp_id or "")) if t else "", "task_name": title_of(s, t) if t else "",
            "req_status_cd": r.req_status_cd, "source_cd": r.source_cd, "change_text": f"{r.before_rate or 0}% → {r.rate}%",
            "before_rate": r.before_rate, "rate": r.rate, "act_from": r.act_from, "act_to": r.act_to,
            "approver_name": lk["users"].get(r.approver_seq), "requester_name": lk["users"].get(r.requester_seq), "req_at": r.req_at,
            "decided_at": r.decided_at, "decide_text": r.decide_text,
            "can_withdraw": bool(r.requester_seq == uid and nm(r.req_status_cd) == "진행중" and nm(r.source_cd) != "ERP 제작 실적")}


def approval_rows(s: Session, ctx: ScreenContext, cond: dict) -> tuple[list[dict], dict[str, int]]:
    """03-04 5.4절 작업 승인 요청 목록. 보이는 범위: 내가 승인자인 요청 + 내가 PM인 프로젝트의 요청(`wk.pm_can_approve_all`). `전체 프로젝트 보기`는 읽기 전용으로 01 `visible_projects` 범위."""
    uid = ctx.user.user_seq
    q = select(WkActualReq).where(WkActualReq.req_status_cd != cd(s, "3030", "작성"), WkActualReq.pjt_seq.in_(visible_projects(s, uid)))
    if not cond.get("all_projects"):
        mine = WkActualReq.approver_seq == uid
        if config("wk.pm_can_approve_all", True, session=s):
            mine = mine | WkActualReq.pjt_seq.in_(select(PjProject.pjt_seq).where(PjProject.pm_user_seq == uid))
        q = q.where(mine)
    if cond.get("pjt_seq"):
        q = q.where(WkActualReq.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("source_cd"):
        q = q.where(WkActualReq.source_cd == cond["source_cd"])
    lo = d_(cond.get("req_from")) or today() - timedelta(days=30)
    hi = d_(cond.get("req_to"))
    doing = cd(s, "3030", "진행중")
    period = WkActualReq.req_at >= datetime.combine(lo, time.min)
    if hi:
        period = period & (WkActualReq.req_at < datetime.combine(hi + timedelta(days=1), time.min))
    q = q.where((WkActualReq.req_status_cd == doing) | period)  # 진행중은 기간과 상관없이 모두
    reqs = list(s.scalars(q.order_by(WkActualReq.req_at, WkActualReq.req_seq)))
    counts = {"doing": 0, "rejected": 0, "approved": 0, "all": len(reqs)}
    key = {"진행중": "doing", "반려": "rejected", "승인완료": "approved"}
    for r in reqs:
        if nm(r.req_status_cd) in key:
            counts[key[nm(r.req_status_cd)]] += 1
    if cond.get("req_status_cd"):
        reqs = [r for r in reqs if r.req_status_cd == cond["req_status_cd"]]
    lk = _lookups(s, reqs)
    dv = deliv_check(s, [r.task_seq for r in reqs])
    bl = blockers(s, [r.task_key for r in reqs])
    ovs: dict[int, Any] = {}
    for pid in {r.pjt_seq for r in reqs}:
        ovs.update(judge.open_overruns(s, pid))
    rows = []
    for r in reqs:
        t, p = lk["tasks"].get(r.task_seq), lk["projs"].get(r.pjt_seq)
        info = dv.get(r.task_seq) or {}
        b = bl.get(r.task_key) or {}
        locked = bool(r.rate >= 100 and (b.get("block_100") or (info.get("is_required") and not info.get("registered"))))
        rows.append({
            "req_seq": r.req_seq, "task_seq": r.task_seq, "pjt_seq": r.pjt_seq, "pjt_name": p.pjt_name if p else "",
            "disp_id": (t.wbs_no or str(t.disp_id or "")) if t else "", "task_name": title_of(s, t) if t else "",
            "task_flag_cd": t.task_flag_cd if t else None, "req_status_cd": r.req_status_cd, "source_cd": r.source_cd,
            "deliv_mark": (("O" if info.get("registered") else "X") if info.get("is_required") else "—"), "deliv_eval": info.get("eval"),
            "plan_from": t.plan_from if t else None, "plan_to": t.plan_to if t else None, "act_from": r.act_from, "act_to": r.act_to,
            "before_rate": r.before_rate, "rate": r.rate, "locked": locked, "overrun_text": overrun_text(ovs.get(r.task_seq)),
            "requester_name": lk["users"].get(r.requester_seq), "approver_name": lk["users"].get(r.approver_seq), "req_at": r.req_at,
            "can_handle": (r.approver_seq == ctx.user.user_seq) or (bool(p and p.pm_user_seq == ctx.user.user_seq)
                                                                    and bool(config("wk.pm_can_approve_all", True, session=s)))})
    return rows, counts


def run_each(s: Session, rows: list[dict], fn: Callable[[dict], Any], label: Callable[[dict], str]) -> tuple[list[Any], list[dict]]:
    """행마다 저장점 안에서 처리한다. 막힌(`AppError`) 행은 그 행만 되돌리고 `{task, reason}`으로 모은다. 하나도 못 했으면 처음 오류를 그대로 던진다."""
    done, blocked, first = [], [], None
    for r in rows:
        try:
            with s.begin_nested():
                done.append(fn(r))
        except AppError as e:
            first = first or e
            blocked.append({"task": label(r), "reason": e.message})
    if not done and first is not None:
        raise first
    return done, blocked


def summary_message(verb: str, done: list, blocked: list[dict]) -> str:
    msg = f"{len(done)}건 {verb}했습니다."
    if blocked:
        msg += f" {len(blocked)}건은 처리하지 못했습니다: " + "; ".join(f"{b['task']} — {b['reason']}" for b in blocked)
    return msg


def need_rows(rows: list[dict]) -> list[dict]:
    if not rows:
        raise Invalid("처리할 줄을 고르십시오.")
    return rows
