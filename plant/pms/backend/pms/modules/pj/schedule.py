"""계획 일정(의존관계 자동일정, 7.4절)과 예상 일정·크리티컬 패스(7.5·7.6절).

| 처리 | 설명 |
|---|---|
| `toposort(nodes, preds)` | 위상 순서. 순환에 걸린 노드는 `leftover`로 돌려준다 |
| `find_cycle(nodes, preds)` | 순환에 걸린 노드 목록(없으면 빈 목록) — 저장을 막는 데 쓴다(7.4절) |
| `push_plan(s, tasks, deps, *, auto)` | 식 `후속 계획시작 ≥ 선행 계획완료 + 1 + 지연일수`(FS)를 어긴 후속을 **뒤로 민다**(기간 유지, 당기지 않는다). `auto=False`면 움직이지 않고 어긴 줄만 돌려준다 |
| `recalc_forecast(s, *, pjt_seq, base_date=None)` | 7.5·7.6절. `wb_task.fc_from·fc_to·total_float·is_critical`, `pj_project.fc_finish·forecast_at`을 쓴다. PMS의 유일한 예상 일정 원천 |

1차는 FS만 쓴다(SS·FF·SF는 2차). 날짜는 달력일이다.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy.orm import Session

from plant_common import clock

from .common import (
    add_days, cd, cfg_int, children_map, days_inclusive, is_done, is_work_leaf, leaves_under, load_deps, load_tasks, name_of, project_of,
    root_of, type_cds, unit_due_dates, wk_overruns,
)
from .models import WbDep, WbTask


def toposort(nodes: list[int], preds: dict[int, list[tuple[int, int]]], key=None) -> tuple[list[int], list[int]]:
    """Kahn 알고리즘. `preds[노드]` = `[(선행 노드, 지연일수), …]`. 순서는 `key`(기본 노드 값)로 안정적으로 정한다."""
    node_set = set(nodes)
    key = key or (lambda n: n)
    indeg = {n: 0 for n in nodes}
    succs: dict[int, list[int]] = defaultdict(list)
    for n in nodes:
        for p, _lag in preds.get(n, []):
            if p in node_set:
                indeg[n] += 1
                succs[p].append(n)
    heap = [(key(n), n) for n in nodes if indeg[n] == 0]
    heapq.heapify(heap)
    out: list[int] = []
    while heap:
        _, n = heapq.heappop(heap)
        out.append(n)
        for m in succs.get(n, []):
            indeg[m] -= 1
            if indeg[m] == 0:
                heapq.heappush(heap, (key(m), m))
    done = set(out)
    return out, [n for n in nodes if n not in done]


def find_cycle(nodes: list[int], preds: dict[int, list[tuple[int, int]]]) -> list[int]:
    _, left = toposort(nodes, preds)
    return left


def _dur(t: WbTask) -> int:
    if t.is_milestone:
        return 0
    return t.plan_days or days_inclusive(t.plan_from, t.plan_to) or 1


def _set_plan(t: WbTask, start: date) -> None:
    t.plan_from = start
    if t.is_milestone:
        t.plan_to = start
        t.plan_days = 0
    else:
        d = _dur(t)
        t.plan_to = add_days(start, d - 1)
        t.plan_days = d
    t.weight_days = t.plan_days


def push_plan(s: Session, tasks: list[WbTask], deps: list[WbDep], *, auto: bool) -> dict:
    """7.4절. 출력 `{"moved": [task_seq…], "violations": [{"succ_seq", "pred_seq", "need"}…], "cycle": [task_seq…]}`.

    - 대상은 말단 작업끼리의 FS 의존관계다. 선행의 `계획완료 + 1 + 지연일수`보다 이른 후속은 `auto`이면 그 날로 밀고(기간 유지), 아니면 `violations`에 담는다.
    - 여유가 있는 후속은 당기지 않는다(사람이 넣은 계획시작은 "이 날 이후 시작"이다).
    - `auto`이고 계획시작이 비었으면 선행이 있을 때 `need`로 채운다(템플릿에서 만들 때). 기간이 없으면 건너뛴다.
    """
    ch = children_map(tasks)
    types = type_cds(s)
    leaf = {t.task_seq: t for t in tasks if is_work_leaf(t, ch, types)}
    preds: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in deps:
        if d.pred_task_seq in leaf and d.succ_task_seq in leaf:
            preds[d.succ_task_seq].append((d.pred_task_seq, d.lag_days or 0))
    order, left = toposort(list(leaf), preds, key=lambda n: (leaf[n].disp_id or 10**9, n))
    moved: list[int] = []
    violations: list[dict] = []
    for n in order:
        t = leaf[n]
        needs = [(leaf[p].plan_to + timedelta(days=1 + lag), p) for p, lag in preds.get(n, []) if leaf[p].plan_to is not None]
        if not needs:
            continue
        need, pred = max(needs)
        if t.plan_from is None:
            if auto and (t.plan_days is not None or t.is_milestone):
                _set_plan(t, need)
                moved.append(n)
            continue
        if t.plan_from < need:
            if auto:
                _set_plan(t, need)
                moved.append(n)
            else:
                violations.append({"succ_seq": n, "pred_seq": pred, "need": need})
    return {"moved": moved, "violations": violations, "cycle": left}


# ---------------------------------------------------------------- 7.5·7.6 예상 일정과 크리티컬 패스


def recalc_forecast(s: Session, *, pjt_seq: int, base_date: date | None = None) -> dict:
    from . import services as svc

    p = project_of(s, pjt_seq)
    if name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        return {"changed_rows": 0, "project_fc_finish": p.fc_finish, "units": svc.unit_forecast(s, pjt_seq=pjt_seq)}
    base = base_date or clock.today()
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    leaf = {t.task_seq: t for t in tasks if is_work_leaf(t, ch, types)}
    deps = [d for d in load_deps(s, pjt_seq) if d.pred_task_seq in leaf and d.succ_task_seq in leaf]
    preds: dict[int, list[tuple[int, int]]] = defaultdict(list)
    succs: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in deps:
        preds[d.succ_task_seq].append((d.pred_task_seq, d.lag_days or 0))
        succs[d.pred_task_seq].append((d.succ_task_seq, d.lag_days or 0))
    overruns = wk_overruns(s, pjt_seq)
    due = unit_due_dates(s, pjt_seq)
    ship_cd = cd(s, "2006", "출하")
    crit_float = cfg_int(s, "PJ_CRITICAL_FLOAT", 0)

    order, left = toposort(list(leaf), preds, key=lambda n: (leaf[n].disp_id or 10**9, n))
    es: dict[int, date] = {}
    ef: dict[int, date] = {}
    for n in order + left:
        t = leaf[n]
        ov = overruns.get(t.task_key)
        ov_days = (ov or {}).get("overrun_days") or 0
        need = None
        for pn, lag in preds.get(n, []):
            if pn in ef:
                x = add_days(ef[pn], 1 + lag)
                need = x if need is None or x > need else need
        if is_done(t):
            start = t.act_from or t.plan_from
            end = t.act_to or t.plan_to or start
            if start is None:
                continue
            es[n], ef[n] = start, max(end, start)
            continue
        if t.act_from is not None and not t.is_milestone:
            start = t.act_from
            dur = _dur(t)
            cands = [add_days(start, dur - 1), base, t.plan_to or start]
            if ov:
                cands.append(ov.get("expect_finish") or add_days(t.plan_to or start, ov_days))
            es[n], ef[n] = start, max(c for c in cands if c is not None)
            continue
        if t.plan_from is None and t.plan_days is None and not t.is_milestone:
            continue
        cands = [base] + ([t.plan_from] if t.plan_from else []) + ([need] if need else [])
        start = max(cands)
        es[n] = start
        ef[n] = start if t.is_milestone else add_days(start, _dur(t) - 1 + ov_days)

    # 뒤 계산: 미완료 말단만. 프로젝트 끝 = 모든 말단 예상완료의 최대.
    proj_end = max(ef.values(), default=None)
    ls: dict[int, date] = {}
    total_float: dict[int, int] = {}
    for n in reversed(order + left):
        t = leaf[n]
        if n not in ef or is_done(t):
            continue
        cands = [ls[sn] - timedelta(days=1 + lag) for sn, lag in succs.get(n, []) if sn in ls]
        if not cands and proj_end is not None:
            cands.append(proj_end)
        if t.is_milestone and t.proc_cd == ship_cd and t.unit_seq is not None and due.get(t.unit_seq):
            cands.append(due[t.unit_seq])
        if not cands:
            continue
        lf = min(cands)
        ls[n] = lf if t.is_milestone else add_days(lf, -((ef[n] - es[n]).days))
        total_float[n] = (lf - ef[n]).days

    changed = 0
    for t in tasks:
        new_from = new_to = new_float = None
        new_crit = False
        if t.task_seq in leaf:
            n = t.task_seq
            new_from, new_to = es.get(n), ef.get(n)
            if n in total_float:
                new_float = total_float[n]
                new_crit = new_float <= crit_float
        else:
            ls_ = [x for x in leaves_under(t, ch, types) if x.task_seq in es]
            new_from = min((es[x.task_seq] for x in ls_), default=None)
            new_to = max((ef[x.task_seq] for x in ls_), default=None)
        if (t.fc_from, t.fc_to, t.total_float, bool(t.is_critical)) != (new_from, new_to, new_float, new_crit):
            changed += 1
        t.fc_from, t.fc_to, t.total_float, t.is_critical = new_from, new_to, new_float, new_crit
    root = root_of(tasks)
    p.fc_finish = root.fc_to if root is not None else None
    p.forecast_at = clock.now()
    s.flush()
    return {"changed_rows": changed, "project_fc_finish": p.fc_finish, "units": svc.unit_forecast(s, pjt_seq=pjt_seq)}
