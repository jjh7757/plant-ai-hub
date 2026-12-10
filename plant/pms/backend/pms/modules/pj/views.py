"""화면 부품과 조회 (PMS 02 9.2절): STAGE 카드, 주요·Key 작업 표, 계획공수, 프로젝트 접근 입구."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from .common import (
    children_map, cd, cfg_int, gate_map, load_tasks, name_of, project_of, stage_names, type_cds, user_name_map, weekdays_between,
)
from .models import PjProject, WbStage, WbTask, WbTaskAssign
from .status import GATE_CLOSED, compute_current_stage


def check_project_access(s: Session, *, user_seq: int, pjt_seq: int, action: str = "조회") -> dict:
    try:
        from pms.modules.sy import access
    except ImportError:
        return {"allowed": False, "reason": "not_implemented"}
    if action == "조회":
        r = access.project_access(s, user_seq, pjt_seq)
        return {"allowed": bool(r.get("visible")), "reason": None if r.get("visible") else r.get("reason")}
    ok = bool(access.can(s, user_seq, pjt_seq, action))
    return {"allowed": ok, "reason": None if ok else "이 동작을 할 권한이 없습니다."}


def plan_mh(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, date_from: date | None = None, date_to: date | None = None,
            daily: bool = False) -> dict:
    mh = cfg_int(s, "PJ_MH_PER_DAY", 8)
    q = select(WbTaskAssign, WbTask).join(WbTask, WbTask.task_seq == WbTaskAssign.task_seq).where(WbTask.is_milestone.is_(False))
    if pjt_seq is not None:
        q = q.where(WbTask.pjt_seq == pjt_seq)
    if user_seq is not None:
        q = q.where(WbTaskAssign.user_seq == user_seq)
    total = Decimal(0)
    per: dict[str, Decimal] = defaultdict(Decimal)
    for a, t in s.execute(q):
        if t.plan_from is None or t.plan_to is None:
            continue
        lo = max(t.plan_from, date_from) if date_from else t.plan_from
        hi = min(t.plan_to, date_to) if date_to else t.plan_to
        if hi < lo:
            continue
        per_day = Decimal(a.unit_pct) / 100 * mh
        total += per_day * weekdays_between(lo, hi)
        if daily:
            d = lo
            while d <= hi:
                if d.weekday() < 5:
                    per[d.isoformat()] += per_day
                d += timedelta(days=1)
    return {"total_mh": float(total.quantize(Decimal("0.1"))), "daily": {k: float(v) for k, v in sorted(per.items())} if daily else None}


def stage_cards(s: Session, *, pjt_seq: int, stage_seq: int | None = None) -> dict:
    p = project_of(s, pjt_seq)
    tasks = load_tasks(s, pjt_seq)
    types = type_cds(s)
    cur = compute_current_stage(s, pjt_seq, tasks=tasks)
    gates = gate_map(s, pjt_seq)["by_stage_task"]
    stages = {x.stage_seq: x for x in s.scalars(select(WbStage))}
    rows = sorted((t for t in tasks if t.task_type_cd == types["STAGE"]), key=lambda t: (t.sort_no or 0, t.task_seq))
    closed = []
    for t in rows:
        g = gates.get(t.task_seq)
        closed.append((g.get("status_name") in GATE_CLOSED) if g else (t.done_rate is not None and t.done_rate >= 100))
    cards = []
    cur_idx = next((i for i, t in enumerate(rows) if cur is not None and t.task_seq == cur.task_seq), None)
    for i, t in enumerate(rows):
        if stage_seq is not None and t.stage_seq != stage_seq:
            continue
        st = stages.get(t.stage_seq)
        is_cur = i == cur_idx
        phase = "완료" if closed[i] and (not is_cur or all(closed)) else ("진행" if is_cur else "예정")
        late = (t.fc_to - t.plan_to).days if t.fc_to and t.plan_to and t.fc_to > t.plan_to else None
        g = gates.get(t.task_seq)
        cards.append({"stage_seq": t.stage_seq, "stage_order": st.stage_order if st else None, "stage_name": st.stage_name if st else None,
                      "task_seq": t.task_seq, "done_rate": float(t.done_rate or 0), "is_current": is_cur, "phase": phase,
                      "done_date": t.act_to if phase == "완료" else None, "plan_to": t.plan_to, "fc_to": t.fc_to, "late_days": late,
                      "gate_code": st.gate_code if st else None, "gate_name": st.gate_name if st else None,
                      "gate_status": g.get("status_name") if g else None})
    return {"cards": cards, "current_stage_task_seq": cur.task_seq if cur else None}


def key_task_table(s: Session, *, pjt_seq: int, stage_seq: int | None = None) -> dict:
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    stage_rows = [t for t in tasks if t.task_type_cd == types["STAGE"]]
    if stage_seq is None:
        cur = compute_current_stage(s, pjt_seq, tasks=tasks)
        stage_seq = cur.stage_seq if cur else None
    st = next((t for t in stage_rows if t.stage_seq == stage_seq), None)
    names = stage_names(s)
    if st is None:
        return {"stage_seq": stage_seq, "stage_name": names.get(stage_seq), "rows": []}
    flags = {cd(s, "2005", "주요"), cd(s, "2005", "Key")}
    gate_tasks = gate_map(s, pjt_seq)["gate_task_seqs"]
    leaves, stack = [], [st]
    while stack:
        x = stack.pop()
        kids = ch.get(x.task_seq)
        if kids:
            stack.extend(kids)
        elif x.task_type_cd == types["TASK"] and x.task_flag_cd in flags:
            leaves.append(x)
    leaves.sort(key=lambda t: (t.disp_id or 0, t.task_seq))
    assigns: dict[int, list[WbTaskAssign]] = defaultdict(list)
    if leaves:
        for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_([t.task_seq for t in leaves]))):
            assigns[a.task_seq].append(a)
    un = user_name_map(s, [a.user_seq for v in assigns.values() for a in v])
    today = clock.today()
    out = []
    for t in leaves:
        act_days = None
        if t.act_from:
            act_days = ((t.act_to or today) - t.act_from).days + 1
        out.append({"task_seq": t.task_seq, "task_key": t.task_key, "task_name": t.task_name, "status_cd": t.status_cd, "status": name_of(s, t.status_cd),
                    "task_flag_cd": t.task_flag_cd, "task_flag": name_of(s, t.task_flag_cd),
                    "assignee": ", ".join(un.get(a.user_seq, "") for a in sorted(assigns.get(t.task_seq, []), key=lambda a: (not a.is_main, a.user_seq))),
                    "plan_from": t.plan_from, "plan_to": t.plan_to, "plan_days": t.plan_days, "act_from": t.act_from, "act_to": t.act_to,
                    "act_days": act_days, "done_rate": float(t.done_rate or 0), "is_gate": t.task_seq in gate_tasks})
    return {"stage_seq": stage_seq, "stage_name": names.get(stage_seq), "rows": out}
