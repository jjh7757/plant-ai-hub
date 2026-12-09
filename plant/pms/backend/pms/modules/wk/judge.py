"""작업 `상태`·`작업상태` 판정과 프로젝트 지연 판정 (PMS 03 7.6·7.7·7.8절, 9.2절 `wk_rejudge`·`wk_task_counts`·`wk_delay_tasks`).

판정은 모두 **승인된 값**(02 `wb_task`의 실적 칸)으로 한다. 결과는 `wk_task_state`(말단·요약 한 줄씩)와 오늘의 `wk_project_delay`에 쓰고,
상태 코드는 02 `apply_task_states`로 02의 작업 행에 돌려준다(03은 `wb_task`를 직접 쓰지 않는다). 지연 이슈는 건드리지 않는다(매일 배치만).
홀드·종료 프로젝트는 판정하지 않고 마지막 값을 둔다(7.6절 끝).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..pj.models import PjProject, WbTask, WbTaskAssign
from ..sy.models import SyUser
from .common import (
    HUNDRED, OVERRUN_EFFECTIVE, OVERRUN_OPEN, cd, cfg_int, children_map, f, gate_task_seqs, load_tasks, mgmt_name, nm, project_of,
    rate1, today, type_cds,
)
from .models import WkActualReq, WkCatchup, WkCatchupTask, WkOverrun, WkProjectDelay, WkTaskState
from .progress import aggregate, current_plan_nodes, plan_rate_leaf, project_plan_rates

ZERO = Decimal(0)


# ---------------------------------------------------------------- 말단 한 줄의 판정 (7.6·7.7절)


def leaf_state(d: date, *, done_rate, act_from, plan_from, plan_to, plan_rate, overrun_effective: bool) -> dict[str, Any]:
    """말단 작업 한 줄의 `상태`·`작업상태`·지연 구분·지연일수. 값은 이름이다(코드로 바꾸는 쪽이 정한다)."""
    rate = Decimal(str(done_rate or 0))
    if rate >= HUNDRED:
        return {"status": "완료", "work": "완료", "delay_type": None, "delay_days": 0}
    status, dtype, days = "시작전", None, 0
    if plan_from is not None and d > plan_from and act_from is None:
        status, dtype, days = "지연", "착수지연", (d - plan_from).days
    elif plan_to is not None and d > plan_to:
        status, dtype, days = "지연", "완료지연", (d - plan_to).days
    elif act_from is not None:
        status = "진행중"
    if act_from is None:
        work = "시작전"
    elif (plan_rate is not None and rate < plan_rate) or (plan_to is not None and d > plan_to) or overrun_effective:
        work = "지연진행"
    else:
        work = "정상진행"
    return {"status": status, "work": work, "delay_type": dtype, "delay_days": days}


def summary_state(kids: list[dict]) -> dict[str, Any]:
    """요약 행의 판정(7.6·7.7절). `kids`는 아래 모든 말단의 `leaf_state` 결과."""
    if not kids:
        return {"status": "시작전", "work": "시작전"}
    st = [k["status"] for k in kids]
    wk = [k["work"] for k in kids]
    if all(x == "완료" for x in st):
        status = "완료"
    elif "지연" in st:
        status = "지연"
    elif any(x in ("진행중", "완료") for x in st):
        status = "진행중"
    else:
        status = "시작전"
    if "지연진행" in wk:
        work = "지연진행"
    elif all(x == "완료" for x in wk):
        work = "완료"
    elif all(x == "시작전" for x in wk):
        work = "시작전"
    else:
        work = "정상진행"
    return {"status": status, "work": work}


def open_overruns(s: Session, pjt_seq: int) -> dict[int, WkOverrun]:
    """작업마다 열린 Over-run 한 줄(등록·확인·만회계획·계획반영). 겹치면 가장 나중 등록."""
    codes = [cd(s, "3070", n) for n in OVERRUN_OPEN]
    rows = s.scalars(select(WkOverrun).where(WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(codes))
                     .order_by(WkOverrun.reg_at, WkOverrun.overrun_seq)).all()
    return {r.task_seq: r for r in rows}


# ---------------------------------------------------------------- 프로젝트 한 건 재판정


def rejudge_project(s: Session, pjt_seq: int, base_date: date | None = None) -> dict[str, Any]:
    """`wk_rejudge`의 본문. 반환: `{task_rows, state_changed, applied_rows, judge, leaves: [(task, 판정 dict)], states: {task_seq: WkTaskState}}`.

    매일 배치는 `leaves`로 지연 이슈를 만든다.
    """
    p = project_of(s, pjt_seq)
    if mgmt_name(s, p) in ("홀드", "종료"):
        row = s.scalars(select(WkProjectDelay).where(WkProjectDelay.pjt_seq == pjt_seq).order_by(WkProjectDelay.base_date.desc())).first()
        return {"task_rows": 0, "state_changed": 0, "applied_rows": 0, "judge": nm(row.judge_cd) if row else None, "leaves": [], "states": {}}
    d = base_date or today()
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    gates = gate_task_seqs(s, pjt_seq)
    overruns = open_overruns(s, pjt_seq)
    eff_codes = {cd(s, "3070", n) for n in OVERRUN_EFFECTIVE}
    doing = {r.task_seq: r.req_seq for r in s.scalars(select(WkActualReq).where(
        WkActualReq.pjt_seq == pjt_seq, WkActualReq.req_status_cd == cd(s, "3030", "진행중")))}
    old = {r.task_seq: r for r in s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == pjt_seq))}
    cur_rates = aggregate(current_plan_nodes(s, tasks, d))
    from .progress import baseline_nodes, get_baseline
    from ..sy.services import config

    which = "현재" if str(config("wk.project_delay_baseline", "초기계획", session=s)) == "최근 변경계획" else "초기"
    bl = get_baseline(s, pjt_seq, which)
    base_by_key = aggregate(baseline_nodes(s, bl, d)) if bl["head"] is not None else {}

    # 말단 판정
    leaf_res: dict[int, dict] = {}
    for t in tasks:
        if not (t.task_type_cd == types["TASK"] and not ch.get(t.task_seq)):
            continue
        pr = cur_rates.get(t.task_seq)
        ov = overruns.get(t.task_seq)
        leaf_res[t.task_seq] = leaf_state(d, done_rate=t.done_rate, act_from=t.act_from, plan_from=t.plan_from, plan_to=t.plan_to,
                                          plan_rate=pr, overrun_effective=bool(ov and ov.status_cd in eff_codes))

    def leaves_under(t: WbTask) -> list[int]:
        out, stack = [], [t]
        while stack:
            x = stack.pop()
            kids = ch.get(x.task_seq)
            if kids:
                stack.extend(kids)
            elif x.task_seq in leaf_res:
                out.append(x.task_seq)
        return out

    now = clock.now()
    changed = 0
    states: dict[int, WkTaskState] = {}
    to_apply: list[tuple[str, str | None, str | None]] = []
    for t in tasks:
        if t.task_seq in leaf_res:
            r = leaf_res[t.task_seq]
            leaf_total = leaf_done = leaf_delay = None
        else:
            under = leaves_under(t)
            r = {**summary_state([leaf_res[x] for x in under]), "delay_type": None, "delay_days": 0}
            leaf_total = len(under)
            leaf_done = sum(1 for x in under if leaf_res[x]["status"] == "완료")
            leaf_delay = sum(1 for x in under if leaf_res[x]["status"] == "지연")
        st_cd, wk_cd = cd(s, "3010", r["status"]), cd(s, "3020", r["work"])
        row = old.get(t.task_seq)
        ov = overruns.get(t.task_seq)
        delay_since = None
        if r["status"] == "지연":
            delay_since = row.delay_since if (row is not None and row.status_cd == st_cd and row.delay_since) else d
        if row is None:
            row = WkTaskState(task_seq=t.task_seq, pjt_seq=pjt_seq, task_key=t.task_key, status_cd=st_cd, work_status_cd=wk_cd)
            s.add(row)
            changed += 1
        elif (row.status_cd, row.work_status_cd) != (st_cd, wk_cd):
            changed += 1
        base_key_rate = base_by_key.get(t.task_key)
        row.task_key = t.task_key
        row.is_gate = t.task_seq in gates
        row.status_cd, row.work_status_cd = st_cd, wk_cd
        row.delay_type_cd = cd(s, "3050", r["delay_type"]) if r.get("delay_type") else None
        row.delay_days = r.get("delay_days") or 0
        row.delay_since = delay_since
        pr = cur_rates.get(t.task_seq)
        row.plan_rate = rate1(pr) if pr is not None else None
        row.base_plan_rate = rate1(base_key_rate) if base_key_rate is not None else None
        row.rate = t.done_rate
        row.overrun_seq = ov.overrun_seq if ov else None
        row.overrun_days = ov.overrun_days if ov else None
        row.overrun_finish = ov.expect_finish if ov else None
        row.overrun_effective_yn = bool(ov and ov.status_cd in eff_codes)
        row.open_req_seq = doing.get(t.task_seq)
        row.leaf_total, row.leaf_done, row.leaf_delay = leaf_total, leaf_done, leaf_delay
        row.judged_on, row.judged_at = d, now
        states[t.task_seq] = row
        if (t.status_cd, t.prog_status_cd) != (st_cd, wk_cd):
            to_apply.append((t.task_key, st_cd, wk_cd))
    # 02에 없는 작업의 판정 줄은 지운다(6.2절)
    live = {t.task_seq for t in tasks}
    for seq, row in old.items():
        if seq not in live:
            s.delete(row)
    s.flush()
    from ..pj import services as pj

    applied = pj.apply_task_states(s, pjt_seq=pjt_seq, states=to_apply) if to_apply else 0
    judge = judge_project_delay(s, p, d, tasks=tasks, leaf_res=leaf_res, overruns=overruns, gates=gates)
    return {"task_rows": len(tasks), "state_changed": changed, "applied_rows": applied, "judge": judge["judge"],
            "leaves": [(t, leaf_res[t.task_seq]) for t in tasks if t.task_seq in leaf_res], "states": states, "project_delay": judge}


# ---------------------------------------------------------------- 프로젝트 지연 판정 (7.8절)


def judge_project_delay(s: Session, p: PjProject, d: date, *, tasks=None, leaf_res=None, overruns=None, gates=None) -> dict[str, Any]:
    """`wk_project_delay`의 기준일 줄을 쓴다. 차이 = 기준선 계획 진척률 − 실적 진척률(02 PROJECT 행). 반환: 쓴 줄의 값 dict(`judge`는 이름)."""
    from ..sy.services import config

    tasks = tasks if tasks is not None else load_tasks(s, p.pjt_seq)
    root = next((t for t in tasks if t.parent_seq is None), None)
    rates = project_plan_rates(s, p.pjt_seq, d, tasks=tasks)
    actual = rate1(root.done_rate) if root is not None and root.done_rate is not None else None
    threshold = Decimal(str(config("wk.project_delay_gap", 10, session=s) or 10))
    base = rates["base"]
    gap, judge = None, "판정 불가"
    if base is not None and actual is not None:
        gap = base - actual
        judge = "지연" if gap >= threshold else ("선행" if gap <= -threshold else "정상")
    prev = s.scalars(select(WkProjectDelay).where(WkProjectDelay.pjt_seq == p.pjt_seq, WkProjectDelay.base_date < d)
                     .order_by(WkProjectDelay.base_date.desc())).first()
    prev_judge = nm(prev.judge_cd) if prev else None
    judge_cd = cd(s, "3120", judge)
    since = prev.judge_since if (prev is not None and prev.judge_cd == judge_cd and prev.judge_since) else d
    to_delay = judge == "지연" and prev_judge in ("정상", "선행")
    # 작업 건수
    if leaf_res is None:
        ch = children_map(tasks)
        types = type_cds(s)
        leaf_res = {}
        for t in tasks:
            if t.task_type_cd == types["TASK"] and not ch.get(t.task_seq):
                st = s.get(WkTaskState, t.task_seq)
                leaf_res[t.task_seq] = {"status": nm(st.status_cd) if st else "시작전", "work": nm(st.work_status_cd) if st else "시작전",
                                        "delay_type": nm(st.delay_type_cd) if st and st.delay_type_cd else None}
    overruns = overruns if overruns is not None else open_overruns(s, p.pjt_seq)
    alert = cfg_int(s, "wk.overrun_alert_days", 14)
    row = s.get(WkProjectDelay, (p.pjt_seq, d))
    if row is None:
        row = WkProjectDelay(pjt_seq=p.pjt_seq, base_date=d, judge_cd=judge_cd)
        s.add(row)
    row.baseline_no, row.cur_bl_no = rates["baseline_no"], rates["cur_bl_no"]
    row.base_plan_rate, row.cur_plan_rate, row.rate = base, rates["cur"], actual
    row.gap, row.gap_threshold = gap, threshold
    row.judge_cd, row.judge_since, row.to_delay_yn = judge_cd, since, to_delay
    row.delay_task_cnt = sum(1 for r in leaf_res.values() if r["status"] == "지연")
    row.start_delay_cnt = sum(1 for r in leaf_res.values() if r["status"] == "지연" and r.get("delay_type") == "착수지연")
    row.slow_task_cnt = sum(1 for r in leaf_res.values() if r["work"] == "지연진행")
    row.open_overrun_cnt = len(overruns)
    row.overrun_2w_cnt = sum(1 for o in overruns.values() if o.overrun_days >= alert)
    s.flush()
    return {"judge": judge, "gap": f(gap), "base_plan_rate": f(base), "rate": f(actual), "to_delay_yn": to_delay}


# ---------------------------------------------------------------- 9.2절 조회


def _user_tasks(s: Session, user_seq: int) -> set[int]:
    return {r[0] for r in s.execute(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == user_seq))}


def task_counts(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, base_date: date | None = None) -> dict[str, int]:
    """`wk_task_counts` 본문: 저장된 판정(`wk_task_state`)의 말단(`leaf_total`이 비어 있는 줄)을 센다. `base_date`는 지금 판정만 있으므로 쓰지 않는다."""
    q = select(WkTaskState).where(WkTaskState.leaf_total.is_(None))
    if pjt_seq is not None:
        q = q.where(WkTaskState.pjt_seq == pjt_seq)
    if user_seq is not None:
        q = q.where(WkTaskState.task_seq.in_(_user_tasks(s, user_seq) or {-1}))
    rows = s.scalars(q).all()
    names = {r.task_seq: (nm(r.status_cd), nm(r.work_status_cd)) for r in rows}
    return {"leaf_total": len(rows), "todo_cnt": sum(1 for a, _ in names.values() if a == "시작전"),
            "doing_cnt": sum(1 for a, _ in names.values() if a == "진행중"), "delay_cnt": sum(1 for a, _ in names.values() if a == "지연"),
            "done_cnt": sum(1 for a, _ in names.values() if a == "완료"), "slow_cnt": sum(1 for _, b in names.values() if b == "지연진행")}


def delay_tasks(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, dept_seq: int | None = None,
                base_date: date | None = None) -> list[dict[str, Any]]:
    """`wk_delay_tasks` 본문. 말단 중 상태 지연 · 작업상태 지연진행 · **열린 Over-run이 있는 작업**(지연이 아니어도. 06-13 `Over-run 2주 이상`용).

    행마다 `is_delayed`(상태 지연 또는 지연진행), `is_gate`, `overrun_effective_yn`을 더 준다. `delay_days`는 상태가 지연일 때만 있다.
    """
    q = select(WkTaskState).where(WkTaskState.leaf_total.is_(None))
    if pjt_seq is not None:
        q = q.where(WkTaskState.pjt_seq == pjt_seq)
    if user_seq is not None or dept_seq is not None:
        aq = select(WbTaskAssign.task_seq)
        if user_seq is not None:
            aq = aq.where(WbTaskAssign.user_seq == user_seq)
        if dept_seq is not None:
            aq = aq.join(SyUser, SyUser.user_seq == WbTaskAssign.user_seq).where(SyUser.dept_seq == dept_seq)
        q = q.where(WkTaskState.task_seq.in_(aq))
    st_delay, slow = cd(s, "3010", "지연"), cd(s, "3020", "지연진행")
    rows = [r for r in s.scalars(q.order_by(WkTaskState.pjt_seq, WkTaskState.task_seq))
            if r.status_cd == st_delay or r.work_status_cd == slow or r.overrun_seq is not None]
    ovs = {o.overrun_seq: o for o in s.scalars(select(WkOverrun).where(WkOverrun.overrun_seq.in_([r.overrun_seq for r in rows if r.overrun_seq] or [-1])))}
    out = []
    for r in rows:
        o = ovs.get(r.overrun_seq)
        cu = s.execute(select(WkCatchup).join(WkCatchupTask, WkCatchupTask.catchup_seq == WkCatchup.catchup_seq)
                       .where(WkCatchupTask.task_seq == r.task_seq, WkCatchup.status_cd != cd(s, "3090", "취소"))
                       .order_by(WkCatchup.catchup_seq.desc())).scalars().first()
        out.append({
            "task_seq": r.task_seq, "task_key": r.task_key, "pjt_seq": r.pjt_seq, "status_cd": r.status_cd, "status": nm(r.status_cd),
            "work_status_cd": r.work_status_cd, "work_status": nm(r.work_status_cd), "delay_type": nm(r.delay_type_cd),
            "delay_days": r.delay_days or 0,
            "overrun": ({"overrun_seq": o.overrun_seq, "days": o.overrun_days, "expect_finish": o.expect_finish, "status": nm(o.status_cd),
                         "reg_at": o.reg_at, "alerted_at": o.alerted_at, "confirmed_at": o.confirmed_at} if o else None),
            "catchup": ({"catchup_seq": cu.catchup_seq, "catchup_no": cu.catchup_no, "reg_at": cu.created_at, "status": nm(cu.status_cd),
                         "applied_at": cu.applied_at} if cu else None),
            "issue_seq": r.delay_issue_seq, "is_delayed": r.status_cd == st_delay or r.work_status_cd == slow,
            "is_gate": bool(r.is_gate), "overrun_effective_yn": bool(r.overrun_effective_yn)})
    return out
