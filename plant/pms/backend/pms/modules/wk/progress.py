"""진척률과 계획 진척률 (PMS 03 7.4·7.5절, 9.2절 `wk_plan_rates`·`wk_rate_series`).

- 말단의 계획 진척률(7.5절 표): D < S → 0, D ≥ F → 100, S ≤ D < F → (D − S + 1) ÷ d × 100, 마일스톤(기간 0)은 D ≥ F이면 100 아니면 0.
- 요약 행은 아래 **모든 말단**의 계획 기간 가중 평균 Σ(값ᵢ × 기간ᵢ) ÷ Σ 기간ᵢ. 기간 합이 0이면 단순 평균. 말단 값은 반올림하지 않고 합친 뒤 한 번만 반올림한다
  (02 7.16절 견본 `5,200 ÷ 104 = 50.0`이 이렇게 나온다).
- 두 가지 계획 진척률: 현재 계획(02 `wb_task`)과 판정 기준선(02 `wb_baseline_task`). 실적 진척률의 요약 행은 02가 `recalc_summary`로 계산해 둔 값을 읽는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..pj.models import PjProject, WbBaseline, WbBaselineTask, WbTask
from .common import (
    HUNDRED, children_map, cd, f, is_leaf, load_tasks, project_of, rate1, today, type_cds,
)
from .models import WkProjectDelay

ZERO = Decimal(0)


def plan_rate_leaf(d: date, plan_from: date | None, plan_to: date | None, milestone: bool = False) -> Decimal | None:
    """말단 한 줄의 계획 진척률(7.5절 표). 계획 날짜가 없으면 None(가중에서 뺀다)."""
    if plan_from is None or plan_to is None:
        return None
    if milestone or plan_to < plan_from:
        return HUNDRED if d >= plan_to else ZERO
    if d < plan_from:
        return ZERO
    if d >= plan_to:
        return HUNDRED
    days = (plan_to - plan_from).days + 1
    return Decimal((d - plan_from).days + 1) * HUNDRED / Decimal(days)


@dataclass
class Node:
    """계층 계산용 한 줄: 말단이면 `value`·`weight`를 가진다."""

    id: object
    parent: object | None
    leaf: bool
    value: Decimal | None = None
    weight: int = 0


def aggregate(nodes: Iterable[Node]) -> dict[object, Decimal | None]:
    """모든 줄의 값을 돌려준다. 말단은 자기 값, 요약 행은 아래 모든 말단의 가중 평균(반올림 전). 값이 없는 말단은 뺀다."""
    nodes = list(nodes)
    kids: dict[object | None, list[Node]] = {}
    for n in nodes:
        kids.setdefault(n.parent, []).append(n)
    out: dict[object, Decimal | None] = {}
    acc: dict[object, tuple[Decimal, int, Decimal, int]] = {}  # Σ값×기간, Σ기간, Σ값, 말단 수

    def walk(n: Node) -> tuple[Decimal, int, Decimal, int]:
        if n.id in acc:
            return acc[n.id]
        if n.leaf or not kids.get(n.id):
            r = (n.value * n.weight, n.weight, n.value, 1) if (n.leaf and n.value is not None) else (ZERO, 0, ZERO, 0)
        else:
            tw, w, sv, c = ZERO, 0, ZERO, 0
            for k in kids[n.id]:
                a, b, d_, e = walk(k)
                tw, w, sv, c = tw + a, w + b, sv + d_, c + e
            r = (tw, w, sv, c)
        acc[n.id] = r
        tw, w, sv, c = r
        out[n.id] = (tw / w if w > 0 else (sv / c if c else None))
        if n.leaf and n.value is not None:
            out[n.id] = n.value
        return r

    for n in nodes:  # 깊이는 최대 6단이라 재귀로 충분하다
        walk(n)
    return out


# ---------------------------------------------------------------- 현재 계획 / 기준선 / 예상 일정으로 계산


def current_plan_nodes(s: Session, tasks: list[WbTask], d: date, *, mode: str = "현재") -> list[Node]:
    """`wb_task` 줄에서 계산용 줄을 만든다. `mode`: `현재`(계획 일정) / `예상`(예상 일정, 끝난 작업은 실적)."""
    ch = children_map(tasks)
    types = type_cds(s)
    nodes = []
    for t in tasks:
        leaf = is_leaf(t, ch, types)
        v, w = None, 0
        if leaf:
            if mode == "예상":
                done = t.act_to is not None or (t.done_rate is not None and t.done_rate >= 100)
                if done and t.act_to is not None:
                    pf, pt = t.act_from or t.fc_from or t.plan_from, t.act_to
                else:
                    pf, pt = t.fc_from or t.plan_from, t.fc_to or t.plan_to
            else:
                pf, pt = t.plan_from, t.plan_to
            v = plan_rate_leaf(d, pf, pt, bool(t.is_milestone) or t.plan_days == 0)
            w = int(t.plan_days or 0)
        nodes.append(Node(t.task_seq, t.parent_seq, leaf, v, w))
    return nodes


def baseline_nodes(s: Session, bl: dict, d: date) -> list[Node]:
    """02 `get_baseline`가 준 기준선 작업 행에서 계산용 줄을 만든다(`task_key`가 id)."""
    types = type_cds(s)
    nodes = []
    for t in bl["tasks"]:
        leaf = bool(t["is_leaf"]) and t["task_type_cd"] == types["TASK"]
        v = plan_rate_leaf(d, t["plan_from"], t["plan_to"], bool(t["is_milestone"]) or t["plan_days"] == 0) if leaf else None
        nodes.append(Node(t["task_key"], t["parent_key"], leaf, v, int(t["plan_days"] or 0) if leaf else 0))
    if nodes and not any(t.get("task_type") == "PROJECT" for t in bl["tasks"]):
        # 02가 저장한 기준선에는 PROJECT 행이 없다(STAGE가 맨 위). 프로젝트 전체 진척률을 구하려면 가상의 뿌리가 맨 앞에 있어야 한다
        # (호출한 쪽은 `parent`가 없는 첫 줄을 PROJECT 행으로 읽는다). 없으면 첫 STAGE의 진척률이 프로젝트 값으로 나온다.
        for n in nodes:
            if n.parent is None:
                n.parent = "__project__"
        nodes.insert(0, Node("__project__", None, False))
    return nodes


def get_baseline(s: Session, pjt_seq: int, which: str) -> dict:
    from ..pj import services as pj

    return pj.get_baseline(s, pjt_seq=pjt_seq, which=which)


def project_plan_rates(s: Session, pjt_seq: int, d: date, *, tasks: list[WbTask] | None = None) -> dict:
    """프로젝트 한 건의 두 계획 진척률(PROJECT 행): `{"cur": 현재 계획, "base": 판정 기준선, "baseline_no", "cur_bl_no"}`(소수 첫째 자리 `Decimal`, 없으면 None)."""
    from ..sy.services import config

    tasks = tasks if tasks is not None else load_tasks(s, pjt_seq)
    root = next((t for t in tasks if t.parent_seq is None), None)
    cur = None
    if root is not None:
        v = aggregate(current_plan_nodes(s, tasks, d)).get(root.task_seq)
        cur = rate1(v) if v is not None else None
    which = "현재" if str(config("wk.project_delay_baseline", "초기계획", session=s)) == "최근 변경계획" else "초기"
    bl = get_baseline(s, pjt_seq, which)
    base, base_no = None, None
    if bl["head"] is not None and bl["tasks"]:
        base_no = bl["head"]["bl_no"]
        nodes = baseline_nodes(s, bl, d)
        root_key = next((n.id for n in nodes if n.parent is None), None)
        v = aggregate(nodes).get(root_key) if root_key else None
        base = rate1(v) if v is not None else None
    latest = get_baseline(s, pjt_seq, "현재")["head"]
    return {"cur": cur, "base": base, "baseline_no": base_no, "cur_bl_no": latest["bl_no"] if latest else None}


# ---------------------------------------------------------------- 9.2절 제공 처리


def plan_rates(s: Session, *, pjt_seq: int, base_date: date | None = None, baseline: str = "현재",
               task_keys: list[str] | None = None) -> list[dict]:
    """`wk_plan_rates` 본문. 출력 `[{"task_seq", "task_key", "plan_rate"}]`. 기준선에 없는 작업은 `plan_rate` None."""
    d = base_date or today()
    tasks = load_tasks(s, pjt_seq)
    types = type_cds(s)
    by_key = {t.task_key: t for t in tasks}
    if baseline == "현재":
        rates = aggregate(current_plan_nodes(s, tasks, d))
        val = {t.task_key: rates.get(t.task_seq) for t in tasks}
    else:
        bl = get_baseline(s, pjt_seq, "초기" if baseline in ("초기", "초기계획") else baseline)
        rates = aggregate(baseline_nodes(s, bl, d)) if bl["head"] is not None else {}
        val = {k: v for k, v in rates.items()}
    if task_keys is None:
        keys = [t.task_key for t in tasks if t.task_type_cd in (types["PROJECT"], types["STAGE"])]
        ordered = sorted(keys, key=lambda k: (by_key[k].depth or 0, by_key[k].sort_no or 0, by_key[k].task_seq))
    else:
        ordered = list(task_keys)
    out = []
    for k in ordered:
        t = by_key.get(k)
        v = val.get(k)
        out.append({"task_seq": t.task_seq if t else None, "task_key": k, "plan_rate": f(rate1(v)) if v is not None else None})
    return out


def rate_series(s: Session, *, pjt_seq: int, dates: list[date], baseline: str = "BL00") -> list[dict]:
    """`wk_rate_series` 본문. 날짜마다 PROJECT 행의 계획 진척률(그 기준선, 미래도 계산)과 실적 진척률(지난 날 = `wk_project_delay`, 오늘 = 지금 값, 미래 = None)."""
    tasks = load_tasks(s, pjt_seq)
    root = next((t for t in tasks if t.parent_seq is None), None)
    bl = None
    if baseline not in ("예상", "현재"):
        bl = get_baseline(s, pjt_seq, "초기" if baseline in ("초기", "초기계획") else baseline)
    elif baseline == "현재":
        bl = get_baseline(s, pjt_seq, "현재")
    t0 = today()
    out = []
    for d in dates:
        if baseline == "예상":
            v = aggregate(current_plan_nodes(s, tasks, d, mode="예상")).get(root.task_seq) if root else None
        elif bl is not None and bl["head"] is not None:
            nodes = baseline_nodes(s, bl, d)
            rk = next((n.id for n in nodes if n.parent is None), None)
            v = aggregate(nodes).get(rk) if rk else None
        else:
            v = None
        actual = None
        if d == t0:
            actual = f(root.done_rate) if root and root.done_rate is not None else None
        elif d < t0:
            row = s.scalars(select(WkProjectDelay).where(WkProjectDelay.pjt_seq == pjt_seq, WkProjectDelay.base_date <= d)
                            .order_by(WkProjectDelay.base_date.desc())).first()
            actual = f(row.rate) if row is not None and row.rate is not None else None
        out.append({"date": d, "plan_rate": f(rate1(v)) if v is not None else None, "actual_rate": actual})
    return out
