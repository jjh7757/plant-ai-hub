"""WBS의 구조와 상위 작업 재계산 (PMS 02 7.1·7.2·7.3·7.17절).

| 처리 | 설명 |
|---|---|
| `renumber(s, pjt_seq)` | 저장 때마다 `disp_id`(PROJECT 1, 깊이 우선)·`wbs_no`(STAGE `1`, 하위 `1.1`, PROJECT `0`)·`depth`·`sort_no`·`is_leaf`·`stage_seq`를 다시 매긴다(7.1절) |
| `recalc_summary(s, *, pjt_seq, task_keys=None)` | 7.3절. 요약 행의 계획 기간·가중치·계획공수·완료율·실적일을 하위 **말단 전부**에서 다시 센다. 말단의 계획공수(7.17절)도 같이 쓴다 |
| `leaf_plan_mh(...)`, `plan_mh_total(...)` | 7.17절. `Σ(단위% ÷ 100) × PJ_MH_PER_DAY × 계획 기간 안 평일 수` |
| `get_wbs(s, *, pjt_seq)` | 02-06 표용 읽기: 작업 행 전부(깊이 우선) + 선행 글자·담당자·잠금 |

완료율은 말단이 정수, 요약이 소수 첫째 자리 반올림(0.5 올림, `dec(5,1)`)이다. 요약의 말단 완료 가중치는 계획 기간(`weight_days`)이고 합이 0이면 단순 평균이다.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .common import (
    ONE, cfg_int, children_map, days_inclusive, is_done, is_work_leaf, leaves_under, load_deps, load_tasks, name_of, ordered, rate1, root_of,
    stage_names, title_of, type_cds, user_name_map, weekdays_between,
)
from .models import WbDep, WbTask, WbTaskAssign


# ---------------------------------------------------------------- 7.1 번호·계층


def renumber(s: Session, pjt_seq: int) -> list[WbTask]:
    """`parent_seq`·`sort_no`를 기준으로 번호와 계층 칸을 다시 매긴다. 깊이 우선 순서의 작업 목록을 돌려준다."""
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    root = root_of(tasks)
    if root is None:
        return []
    types = type_cds(s)
    stage_type = types["STAGE"]
    order: list[WbTask] = []

    def walk(t: WbTask, depth: int, no: str, stage_seq: int | None) -> None:
        order.append(t)
        t.depth = depth
        t.wbs_no = no
        t.is_leaf = not ch.get(t.task_seq)
        if t.task_type_cd == stage_type:
            stage_seq = t.stage_seq
        elif depth > 0:
            t.stage_seq = stage_seq
        for i, k in enumerate(ch.get(t.task_seq, []), start=1):
            k.sort_no = i
            walk(k, depth + 1, str(i) if depth == 0 else f"{no}.{i}", stage_seq)

    root.sort_no = 1
    walk(root, 0, "0", None)
    for i, t in enumerate(order, start=1):
        t.disp_id = i
    s.flush()
    return order


# ---------------------------------------------------------------- 7.17 계획공수


def leaf_plan_mh(t: WbTask, assigns: list[WbTaskAssign], mh_per_day: int) -> Decimal:
    """말단 작업의 계획공수. 마일스톤·날짜 없음·배정 없음은 0."""
    if t.is_milestone or t.plan_from is None or t.plan_to is None:
        return Decimal("0.0")
    pct = sum(a.unit_pct for a in assigns)
    n = weekdays_between(t.plan_from, t.plan_to)
    return (Decimal(pct) / Decimal(100) * Decimal(mh_per_day) * n).quantize(ONE)


def assigns_by_task(s: Session, task_seqs: list[int]) -> dict[int, list[WbTaskAssign]]:
    out: dict[int, list[WbTaskAssign]] = defaultdict(list)
    if not task_seqs:
        return out
    for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_(task_seqs))):
        out[a.task_seq].append(a)
    return out


# ---------------------------------------------------------------- 7.3 상위 작업 재계산


def recalc_summary(s: Session, *, pjt_seq: int, task_keys: list[str] | None = None) -> int:
    tasks = load_tasks(s, pjt_seq)
    if not tasks:
        return 0
    ch = children_map(tasks)
    types = type_cds(s)
    by_key = {t.task_key: t for t in tasks}
    by_seq = {t.task_seq: t for t in tasks}
    mh_per_day = cfg_int(s, "PJ_MH_PER_DAY", 8)
    assigns = assigns_by_task(s, [t.task_seq for t in tasks])

    # 말단의 계획공수(7.17절)를 먼저 맞춘다.
    for t in tasks:
        if is_work_leaf(t, ch, types):
            t.plan_mh = leaf_plan_mh(t, assigns.get(t.task_seq, []), mh_per_day)

    if task_keys is None:
        targets = [t for t in tasks if ch.get(t.task_seq)]
    else:
        want: set[int] = set()
        for k in task_keys:
            t = by_key.get(k)
            while t is not None and t.parent_seq is not None:
                t = by_seq.get(t.parent_seq)
                if t is not None:
                    want.add(t.task_seq)
        targets = [t for t in tasks if t.task_seq in want]
    # 아래에서 위로: 깊이가 깊은 것부터. (말단 전부로 계산하므로 순서는 결과에 영향이 없지만 읽기 쉽게)
    targets.sort(key=lambda t: -(t.depth or 0))

    changed = 0
    for t in targets:
        leaves = leaves_under(t, ch, types)
        new: dict = {}
        dated = [x for x in leaves if x.plan_from is not None and x.plan_to is not None]
        new["plan_from"] = min((x.plan_from for x in dated), default=None)
        new["plan_to"] = max((x.plan_to for x in dated), default=None)
        new["plan_days"] = days_inclusive(new["plan_from"], new["plan_to"])
        new["weight_days"] = sum((x.weight_days or 0) for x in leaves)
        new["plan_mh"] = sum((x.plan_mh or Decimal("0.0")) for x in leaves).quantize(ONE) if leaves else Decimal("0.0")
        if leaves:
            weights = [x.weight_days or 0 for x in leaves]
            rates = [Decimal(x.done_rate or 0) for x in leaves]
            total = sum(weights)
            if total > 0:
                new["done_rate"] = rate1(sum(r * w for r, w in zip(rates, weights)) / Decimal(total))
            else:
                new["done_rate"] = rate1(sum(rates) / Decimal(len(rates)))
            starts = [x.act_from for x in leaves if x.act_from is not None]
            new["act_from"] = min(starts, default=None)
            if all(is_done(x) for x in leaves):
                ends = [x.act_to for x in leaves if x.act_to is not None]
                new["act_to"] = max(ends, default=None)
            else:
                new["act_to"] = None
        else:
            new.update(done_rate=Decimal("0.0"), act_from=None, act_to=None)
        diff = False
        for k, v in new.items():
            cur = getattr(t, k)
            if cur != v:
                setattr(t, k, v)
                diff = True
        changed += 1 if diff else 0
    s.flush()
    return changed


# ---------------------------------------------------------------- 읽기: 02-06 표


def pred_text(deps_of_succ: list[WbDep], by_seq: dict[int, WbTask]) -> str:
    """선행작업 칸 글자: `5`, `5+3`, `5-2`, 쉼표로 여럿(5.3절)."""
    parts = []
    for d in sorted(deps_of_succ, key=lambda d: (by_seq[d.pred_task_seq].disp_id or 0)):
        p = by_seq.get(d.pred_task_seq)
        if p is None:
            continue
        lag = d.lag_days or 0
        parts.append(f"{p.disp_id}{'+' if lag > 0 else ''}{lag if lag else ''}")
    return ", ".join(parts)


def get_wbs(s: Session, *, pjt_seq: int) -> list[dict]:
    """02-06 표의 행들(깊이 우선, PROJECT 행 포함). 열 이름은 6.4절 컬럼 이름 + `…_cd`/이름 쌍 + `pred_text`·`preds`·`assignees`."""
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    rows = ordered(tasks, ch)
    by_seq = {t.task_seq: t for t in tasks}
    deps = load_deps(s, pjt_seq)
    succ_deps: dict[int, list[WbDep]] = defaultdict(list)
    for d in deps:
        succ_deps[d.succ_task_seq].append(d)
    assigns = assigns_by_task(s, [t.task_seq for t in tasks])
    names = user_name_map(s, [a.user_seq for v in assigns.values() for a in v])
    stages = stage_names(s)
    types = type_cds(s)
    out = []
    for t in rows:
        sd = succ_deps.get(t.task_seq, [])
        out.append({
            "task_seq": t.task_seq, "task_key": t.task_key, "parent_seq": t.parent_seq, "parent_key": by_seq[t.parent_seq].task_key if t.parent_seq else None,
            "sort_no": t.sort_no, "depth": t.depth, "disp_id": t.disp_id, "wbs_no": t.wbs_no, "task_name": title_of(t, stages),
            "task_type_cd": t.task_type_cd, "task_type": name_of(s, t.task_type_cd), "task_flag_cd": t.task_flag_cd,
            "task_flag": name_of(s, t.task_flag_cd), "stage_seq": t.stage_seq, "proc_cd": t.proc_cd, "proc": name_of(s, t.proc_cd),
            "unit_seq": t.unit_seq, "dept_seq": t.dept_seq, "is_milestone": bool(t.is_milestone), "is_leaf": bool(t.is_leaf),
            "is_work_leaf": is_work_leaf(t, ch, types), "plan_from": t.plan_from, "plan_to": t.plan_to, "plan_days": t.plan_days,
            "weight_days": t.weight_days, "plan_mh": float(t.plan_mh) if t.plan_mh is not None else None, "fc_from": t.fc_from,
            "fc_to": t.fc_to, "total_float": t.total_float, "is_critical": bool(t.is_critical), "act_from": t.act_from, "act_to": t.act_to,
            "done_rate": float(t.done_rate) if t.done_rate is not None else None, "status_cd": t.status_cd, "status": name_of(s, t.status_cd),
            "prog_status_cd": t.prog_status_cd, "prog_status": name_of(s, t.prog_status_cd), "approver_user_seq": t.approver_user_seq,
            "deliv_kind_seq": t.deliv_kind_seq, "memo": t.memo, "guide_text": t.guide_text, "tt_seq": t.tt_seq,
            "expand_group_key": t.expand_group_key, "pred_text": pred_text(sd, by_seq),
            "preds": [{"pred_task_seq": d.pred_task_seq, "pred_key": by_seq[d.pred_task_seq].task_key,
                       "pred_disp_id": by_seq[d.pred_task_seq].disp_id, "dep_type": name_of(s, d.dep_type_cd), "lag_days": d.lag_days or 0}
                      for d in sd if d.pred_task_seq in by_seq],
            "assignees": [{"user_seq": a.user_seq, "user_name": names.get(a.user_seq), "unit_pct": a.unit_pct, "is_main": bool(a.is_main)}
                          for a in sorted(assigns.get(t.task_seq, []), key=lambda a: (not a.is_main, a.user_seq))],
        })
    return out
