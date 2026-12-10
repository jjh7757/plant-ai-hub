"""템플릿에서 WBS 만들기 (PMS 02 7.7 호기 펼침, 7.8 절차, 02-08 템플릿에서 WBS 만들기).

### `create_wbs_from_template(s, *, pjt_seq, tmpl_seq, stage_seqs, start_date, unit_seqs, user_seq, dept_assignees=None, rebuild=False, session_id=None)`

PM만 부른다(8.2절). 만들 때 편집 잠금을 잡는다(이미 남이 쥐고 있으면 `Conflict`). 끝나면 잠금을 쥔 채 02-06이 열린다. 커밋하지 않는다.
- `stage_seqs`: 쓸 표준 STAGE(`wb_stage.stage_seq`). 템플릿에 있는 STAGE여야 한다. 빠진 STAGE의 행을 선행으로 가진 행은 그 행의 선행을 물려받는다
  (물려받는 지연일수 = 그 행을 건너는 두 지연의 합).
- `unit_seqs`: 펼칠 호기(05 `list_units`의 `unit_seq`). 펼침 행이 하나라도 있으면 한 개 이상. 호기 순서는 `unit_order`다.
- `dept_assignees`: 부서별 기본 담당자 `{dept_seq: user_seq}`. 그 부서의 말단 작업에 단위 100·대표로 배정한다(팀 구성의 활성 멤버여야 한다).
- `rebuild`: 이미 WBS가 있을 때 [다시 만들기]. 기준선·실적이 하나도 없어야 하고, 지금 WBS를 지운다(지우기 전 스냅샷 `다시 만들기 전`, 걸린 건수는 7.12절 그대로 센다).
- 출력: `{"ok", "pjt_seq", "row_count"(PROJECT 행 제외), "unit_count", "module_count", "plan_from", "plan_to", "batch_no", "snap_seq", "warnings"[{"code":
  "SHIP_LATE"|"GATE", "message", …}], "forecast", "gate", "rejudge"}`.
- 절차(7.8절): ① STAGE 고르기·선행 물려받기 ② 행 복사(새 `task_key`, 펼침 행은 호기별 복제·`expand_group_key`·이름 `PJ_UNIT_NAME_FMT`) ③ 승인자(`부서장`이면 그 부서 팀 멤버
  부서장, 그 밖은 비움, 게이트(Key)는 늘 비움) ④ 담당자 ⑤ 일정(선행 없는 말단은 `시작일 + 오프셋`, 나머지는 7.4절 식, 자동일정 설정과 무관) ⑥ 요약 행·`recalc_forecast`
  ⑦ 모듈 행마다 05 `register_module` ⑧ `pj_project.tmpl_seq`·`tmpl_ver`, 스냅샷 `템플릿 생성`, 히스토리 한 줄("템플릿 생성: n행") ⑨ 04 `gate_sync`, 03 `wk_rejudge`.
  거부(`Invalid`·`Conflict`·`Forbidden`)는 예외로 던진다(호출한 쪽 트랜잭션이 되돌린다).

### `preview_template(s, *, pjt_seq, tmpl_seq, stage_seqs, start_date, unit_seqs)` — 02-08 미리보기(아무것도 쓰지 않는다)
출력 `{"row_count", "unit_count", "plan_from", "plan_to", "ship": [{"unit_seq", "unit_order", "plan_to"(출하 마일스톤 계획일), "due_date", "late_days"(늦으면 일 수, 아니면 0)}]}`.

### 호기 펼침(7.7절)
- `호기 펼침`을 켠 행은 그 하위와 함께 고른 호기마다 한 벌씩 복제하고, 복제한 행 전부에 그 호기(`unit_seq`)를 넣고 이름 앞에 `[n호기] `를 붙인다(`PJ_UNIT_NAME_FMT`).
- 같은 부모 아래 이웃한 펼침 행들은 호기 순서로 묶어 놓는다(`[1호기] 고압 모듈, [1호기] 중압 모듈, … [2호기] 고압 모듈`). 같은 템플릿 행에서 나온 복제는 `expand_group_key`가 같다.
- 선행 연결: 둘 다 펼침이면 같은 호기끼리, 선행만 펼침 없음이면 모든 호기 복제가 그 행을 선행으로, 후속만 펼침 없음이면 그 행이 모든 호기 복제를 선행으로 가진다.
- 템플릿 시작 오프셋은 호기마다 같다. 호기 사이 시차는 선행관계와 PM 편집으로 만든다.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from ..sy.models import SyUser
from ..sy.services import config
from .common import (
    cd, children_map, gr_gate_sync, is_work_leaf, label_of, load_tasks, mf_units, name_of, project_of, root_of, stage_names, type_cds, unit_due_dates,
    wk_rejudge,
)
from .edit import _blocked, _team_candidates, ship_late_warnings
from .history import History
from .models import PjPlScope, WbBaseline, WbDep, WbStage, WbTask, WbTaskAssign, WbTemplate, WbTemplateDep, WbTemplateTask


class _Item:
    """만들 행 하나(아직 DB에 없다)."""

    def __init__(self, tt: WbTemplateTask, unit: dict | None, parent: "_Item | None", name: str | None, group_key: str | None):
        self.tt, self.unit, self.parent, self.name, self.group_key = tt, unit, parent, name, group_key
        self.children: list[_Item] = []


def _load_template(s: Session, tmpl_seq: int):
    tmpl = s.get(WbTemplate, tmpl_seq)
    if tmpl is None:
        raise Invalid("템플릿을 찾을 수 없습니다.")
    if tmpl.status_cd != cd(s, "2011", "사용"):
        raise Invalid("상태가 `사용`인 템플릿만 쓸 수 있습니다.")
    rows = list(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == tmpl_seq).order_by(WbTemplateTask.sort_no, WbTemplateTask.tt_seq)))
    deps = list(s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == tmpl_seq)))
    return tmpl, rows, deps


def _effective_preds(tt_seq: int, preds: dict[int, list[tuple[int, int]]], included: set[int], seen: frozenset = frozenset()) -> list[tuple[int, int]]:
    """고른 STAGE에 들어 있는 선행만 남긴다. 빠진 행이 선행이면 그 행의 선행을 물려받는다(지연은 합친다)."""
    out: list[tuple[int, int]] = []
    for p, lag in preds.get(tt_seq, []):
        if p in included:
            out.append((p, lag))
        elif p not in seen:
            out += [(q, lag + l2) for q, l2 in _effective_preds(p, preds, included, seen | {tt_seq})]
    return out


def _build(s: Session, p, tmpl_seq: int, stage_seqs: list[int], units: list[dict]):
    """`(tmpl, items(깊이 우선), dep 목록[(pred_item, succ_item, lag)])`."""
    tmpl, rows, tdeps = _load_template(s, tmpl_seq)
    kids: dict[int | None, list[WbTemplateTask]] = defaultdict(list)
    for r in rows:
        kids[r.parent_tt_seq].append(r)
    stage_t = cd(s, "2004", "STAGE")
    template_stages = {r.stage_seq: r for r in kids[None] if r.task_type_cd == stage_t}
    if not stage_seqs:
        raise Invalid("쓸 STAGE를 하나 이상 고르십시오.")
    for ss in stage_seqs:
        if ss not in template_stages:
            raise Invalid("고른 STAGE가 템플릿에 없습니다.")
    chosen = [r for r in kids[None] if r.task_type_cd == stage_t and r.stage_seq in set(stage_seqs)]
    included: set[int] = set()

    def collect(r: WbTemplateTask) -> None:
        included.add(r.tt_seq)
        for k in kids.get(r.tt_seq, []):
            collect(k)

    for r in chosen:
        collect(r)
    fmt = config("PJ_UNIT_NAME_FMT", "[{n}호기] {작업명}", session=s)
    group_keys: dict[int, str] = {}
    items: list[_Item] = []
    inst: dict[int, list[_Item]] = defaultdict(list)  # tt_seq → 만든 행들

    def new_item(r: WbTemplateTask, unit: dict | None, parent: _Item | None) -> _Item:
        name = r.task_name
        if unit is not None and r.task_type_cd != stage_t:
            name = fmt.replace("{n}", str(unit.get("unit_order") or unit["unit_seq"])).replace("{작업명}", r.task_name or "")
        key = group_keys.setdefault(r.tt_seq, str(uuid.uuid4())) if unit is not None else None
        it = _Item(r, unit, parent, None if r.task_type_cd == stage_t else name, key)
        inst[r.tt_seq].append(it)
        return it

    def emit(r: WbTemplateTask, unit: dict | None, parent: _Item | None) -> _Item:
        it = new_item(r, unit, parent)
        (parent.children if parent else tops).append(it)
        for k in sorted((k for k in kids.get(r.tt_seq, []) if k.tt_seq in included), key=lambda k: (k.sort_no, k.tt_seq)):
            emit(k, unit, it)
        return it

    tops: list[_Item] = []
    expanded_any = False

    def emit_children(parent_tt: WbTemplateTask | None, parent_item: _Item | None, unit: dict | None) -> None:
        nonlocal expanded_any
        sibs = [k for k in sorted(kids.get(parent_tt.tt_seq if parent_tt else None, []), key=lambda k: (k.sort_no, k.tt_seq)) if k.tt_seq in included]
        i = 0
        while i < len(sibs):
            r = sibs[i]
            if r.unit_expand_yn and unit is None and r.task_type_cd != stage_t:
                run = [r]
                while i + 1 < len(sibs) and sibs[i + 1].unit_expand_yn:
                    i += 1
                    run.append(sibs[i])
                expanded_any = True
                for u in units:
                    for rr in run:
                        emit(rr, u, parent_item)
            else:
                it = new_item(r, unit, parent_item)
                (parent_item.children if parent_item else tops).append(it)
                emit_children(r, it, unit)
            i += 1

    emit_children(None, None, None)
    if expanded_any and not units:
        raise Invalid("호기를 하나 이상 고르십시오(이 템플릿에는 호기별로 펼치는 행이 있습니다).")

    def flat(lst: list[_Item]) -> list[_Item]:
        out = []
        for it in lst:
            out.append(it)
            out += flat(it.children)
        return out

    items = flat(tops)
    preds: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in tdeps:
        preds[d.succ_tt_seq].append((d.pred_tt_seq, d.lag_days or 0))
    dep_pairs: list[tuple[_Item, _Item, int]] = []
    for r in rows:
        if r.tt_seq not in included:
            continue
        eff = _effective_preds(r.tt_seq, preds, included)
        for pred_tt, lag in eff:
            for si in inst[r.tt_seq]:
                for pi in inst[pred_tt]:
                    if si.unit is not None and pi.unit is not None and si.unit["unit_seq"] != pi.unit["unit_seq"]:
                        continue  # 둘 다 펼침이면 같은 호기끼리만
                    dep_pairs.append((pi, si, lag))
    seen = set()
    uniq = []
    for pi, si, lag in dep_pairs:
        k = (id(pi), id(si))
        if k not in seen:
            seen.add(k)
            uniq.append((pi, si, lag))
    return tmpl, items, uniq


def _transient(s: Session, items: list[_Item], deps: list[tuple[_Item, _Item, int]], start: date, types: dict[str, str]):
    """DB에 넣지 않는 계산용 행들. 선행 없는 말단은 `시작일 + 오프셋`, 나머지는 비운다."""
    has_pred = {id(si) for _, si, _ in deps}
    tasks: list[WbTask] = []
    by_item: dict[int, WbTask] = {}
    for i, it in enumerate(items):
        r = it.tt
        leaf = not it.children and r.task_type_cd == types["TASK"]
        days = 0 if (r.is_milestone or r.plan_days == 0) else (r.plan_days or 1)
        t = WbTask(task_seq=-(i + 1), task_key=str(uuid.uuid4()), pjt_seq=0, parent_seq=-(items.index(it.parent) + 1) if it.parent else 0,
                   sort_no=0, depth=0, disp_id=i + 2, task_type_cd=r.task_type_cd, is_milestone=bool(leaf and days == 0), is_leaf=not it.children)
        if leaf:
            t.plan_days = days
            t.weight_days = days
            if id(it) not in has_pred:
                t.plan_from = start + timedelta(days=r.offset_days or 0)
                t.plan_to = t.plan_from if days == 0 else t.plan_from + timedelta(days=days - 1)
        tasks.append(t)
        by_item[id(it)] = t
    root = WbTask(task_seq=0, task_key="root", pjt_seq=0, parent_seq=None, sort_no=1, depth=0, disp_id=1, task_type_cd=types["PROJECT"])
    for it, t in zip(items, tasks):
        if it.parent is None:
            t.parent_seq = 0
    dep_rows = [WbDep(pred_task_seq=by_item[id(pi)].task_seq, succ_task_seq=by_item[id(si)].task_seq, pjt_seq=0, dep_type_cd="", lag_days=lag)
                for pi, si, lag in deps]
    return root, tasks, dep_rows, by_item


def _units_for(s: Session, pjt_seq: int, unit_seqs: list[int]) -> list[dict]:
    allu = {u["unit_seq"]: u for u in mf_units(s, pjt_seq)}
    for u in unit_seqs:
        if u not in allu:
            raise Invalid("이 프로젝트의 호기가 아닙니다.")
    chosen = [allu[u] for u in dict.fromkeys(unit_seqs)]
    return sorted(chosen, key=lambda u: (u.get("unit_order") or 0, u["unit_seq"]))


def preview_template(s: Session, *, pjt_seq: int, tmpl_seq: int, stage_seqs: list[int], start_date: date, unit_seqs: list[int]) -> dict:
    from .schedule import push_plan

    p = project_of(s, pjt_seq)
    units = _units_for(s, pjt_seq, unit_seqs)
    tmpl, items, deps = _build(s, p, tmpl_seq, stage_seqs, units)
    types = type_cds(s)
    root, tasks, dep_rows, by_item = _transient(s, items, deps, start_date, types)
    push_plan(s, [root] + tasks, dep_rows, auto=True)
    due = unit_due_dates(s, pjt_seq)
    ship = []
    ship_cd = cd(s, "2006", "출하")
    for it in items:
        if it.tt.is_milestone and it.tt.proc_cd == ship_cd and it.unit is not None:
            t = by_item[id(it)]
            dd = due.get(it.unit["unit_seq"])
            ship.append({"unit_seq": it.unit["unit_seq"], "unit_order": it.unit.get("unit_order"), "plan_to": t.plan_to, "due_date": dd,
                         "late_days": max((t.plan_to - dd).days, 0) if dd and t.plan_to else 0})
    leaves = [t for t in tasks if t.plan_from is not None]
    return {"row_count": len(items), "unit_count": len(units), "plan_from": min((t.plan_from for t in leaves), default=None),
            "plan_to": max((t.plan_to for t in leaves), default=None), "ship": ship}


def _approver_for(s: Session, rule: str | None, dept_seq: int | None, cand: set[int]) -> int | None:
    """승인자 규칙(7.8절 3). `PM`·`PL`은 비움, `부서장`은 그 담당 부서의 부서장이 팀 멤버일 때 그 사람."""
    if rule != "부서장" or dept_seq is None:
        return None
    for u in s.scalars(select(SyUser).where(SyUser.dept_seq == dept_seq, SyUser.user_seq.in_(cand or {-1}))):
        if code_name(u.duty_cd, session=s) == "부서장":
            return u.user_seq
    return None


def _clear_wbs(s: Session, p, h: History, tasks: list[WbTask]) -> list[str]:
    """[다시 만들기]: PROJECT 행을 뺀 모든 행을 지운다(걸린 건수 점검은 호출한 쪽이 끝냈다). 지운 작업 키."""
    stages = stage_names(s)
    types = type_cds(s)
    gone = [t for t in tasks if t.parent_seq is not None]
    seqs = [t.task_seq for t in gone]
    s.execute(delete(WbDep).where(WbDep.pjt_seq == p.pjt_seq))
    if seqs:
        s.execute(delete(WbTaskAssign).where(WbTaskAssign.task_seq.in_(seqs)))
        s.execute(delete(PjPlScope).where(PjPlScope.task_seq.in_(seqs)))
    try:
        from pms.modules.mf import services as mf

        for t in gone:
            if t.task_type_cd == types["모듈"]:
                mf.release_module(s, task_key=t.task_key)
    except ImportError:
        pass
    for t in gone:
        h.add("작업", "행 삭제", before=label_of(t, stages), task=t, label=label_of(t, stages))
    for depth in sorted({t.depth or 0 for t in gone}, reverse=True):
        for t in (x for x in gone if (x.depth or 0) == depth):
            s.delete(t)
        s.flush()
    return [t.task_key for t in gone]


def create_wbs_from_template(s: Session, *, pjt_seq: int, tmpl_seq: int, stage_seqs: list[int], start_date: date, unit_seqs: list[int],
                             user_seq: int, dept_assignees: dict[int, int] | None = None, rebuild: bool = False, session_id: str | None = None,
                             path: str = "화면") -> dict:
    from . import schedule, snapshot, wbs
    from .lock import acquire_lock

    p = project_of(s, pjt_seq)
    if name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        raise Conflict("홀드·종료된 프로젝트는 편집할 수 없습니다.", code="project_closed")
    if p.pm_user_seq != user_seq:
        raise Forbidden("템플릿에서 WBS를 만들거나 다시 만드는 것은 PM만 할 수 있습니다.")
    if start_date is None:
        raise Invalid("템플릿 시작일은 필수입니다.")
    tasks = load_tasks(s, pjt_seq)
    root = root_of(tasks)
    if root is None:
        raise Invalid("WBS에 PROJECT 행이 없습니다.")
    existing = [t for t in tasks if t.parent_seq is not None]
    if existing and not rebuild:
        raise Conflict("이미 WBS가 있습니다. [다시 만들기]로만 다시 만들 수 있습니다.", code="wbs_exists")
    if existing:
        has_actual = any(t.act_from is not None or (t.done_rate or 0) > 0 for t in existing if t.is_leaf)
        has_bl = s.scalar(select(WbBaseline.bl_seq).where(WbBaseline.pjt_seq == pjt_seq).limit(1)) is not None
        if has_actual or has_bl:
            raise Conflict("기준선이나 실적이 있으면 다시 만들 수 없습니다.", code="rebuild_blocked")
        blocked, _w = _blocked(s, p, sorted(existing, key=lambda t: t.disp_id or 0), stage_names(s))
        if blocked:
            raise Conflict("지울 수 없는 작업이 있어 다시 만들 수 없습니다: " + "; ".join(f"ID {b['disp_id']} {b['text']}" for b in blocked[:5]),
                           code="delete_blocked", blocked=blocked)
    units = _units_for(s, pjt_seq, unit_seqs)
    tmpl, items, deps = _build(s, p, tmpl_seq, stage_seqs, units)
    cand = _team_candidates(s, pjt_seq)
    dept_assignees = dept_assignees or {}
    for dept, u in dept_assignees.items():
        if u not in cand:
            raise Invalid("부서별 기본 담당자는 팀 구성의 활성 멤버여야 합니다.")

    lk = acquire_lock(s, pjt_seq=pjt_seq, user_seq=user_seq, session_id=session_id, take_over=True)  # 검사가 끝난 뒤에 잠근다
    if not lk["ok"]:
        raise Conflict("다른 사람이 편집 중입니다.", code="locked", locked_by=lk.get("locked_by"))
    h = History(s, pjt_seq, user_seq, path)
    gone_keys: list[str] = []
    if existing:
        snapshot.make_snapshot(s, pjt_seq=pjt_seq, trigger="다시 만들기 전", user_seq=user_seq)
        gone_keys = _clear_wbs(s, p, h, tasks)
    types = type_cds(s)
    gate_flag = cd(s, "2005", "Key")

    # 행 만들기(깊이 우선 = 표 순서)
    made: dict[int, WbTask] = {}
    sort_in: dict[int | None, int] = defaultdict(int)  # 부모 행(id) → 형제 수
    for it in items:
        r = it.tt
        pid = id(it.parent) if it.parent else None
        sort_in[pid] += 1
        leaf = not it.children and r.task_type_cd == types["TASK"]
        days = 0 if (r.is_milestone or r.plan_days == 0) else (r.plan_days or 1)
        is_gate = r.task_flag_cd == gate_flag
        t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=pjt_seq, parent_seq=root.task_seq, sort_no=sort_in[pid], depth=1, task_name=it.name,
                   task_type_cd=r.task_type_cd, task_flag_cd=r.task_flag_cd, stage_seq=r.stage_seq if r.task_type_cd == types["STAGE"] else None,
                   proc_cd=r.proc_cd, unit_seq=it.unit["unit_seq"] if it.unit else None, dept_seq=r.dept_seq,
                   is_milestone=bool(leaf and days == 0), is_leaf=not it.children, plan_days=days if leaf else None,
                   weight_days=days if leaf else None, done_rate=Decimal("0"), approver_user_seq=None if is_gate else _approver_for(
                       s, r.approver_rule, r.dept_seq, cand), deliv_kind_seq=r.deliv_kind_seq, guide_text=r.guide_text,
                   guide_file_seq=r.guide_file_seq, tt_seq=r.tt_seq, expand_group_key=it.group_key)
        s.add(t)
        made[id(it)] = t
    s.flush()
    for it in items:  # 상위 행의 키는 flush 뒤에 알 수 있다
        if it.parent is not None:
            made[id(it)].parent_seq = made[id(it.parent)].task_seq
    s.flush()
    has_pred = {id(si) for _, si, _ in deps}
    for it in items:
        t = made[id(it)]
        if t.is_leaf and it.tt.task_type_cd == types["TASK"] and id(it) not in has_pred:
            t.plan_from = start_date + timedelta(days=it.tt.offset_days or 0)
            t.plan_to = t.plan_from if not t.plan_days else t.plan_from + timedelta(days=t.plan_days - 1)
    fs = cd(s, "2007", "FS")
    for pi, si, lag in deps:
        s.add(WbDep(pred_task_seq=made[id(pi)].task_seq, succ_task_seq=made[id(si)].task_seq, pjt_seq=pjt_seq, dep_type_cd=fs, lag_days=lag))
    s.flush()
    for it in items:  # 부서별 기본 담당자(7.8절 4)
        t = made[id(it)]
        u = dept_assignees.get(t.dept_seq) if t.dept_seq is not None else None
        if u is not None and t.is_leaf and not t.is_milestone and it.tt.task_type_cd == types["TASK"]:
            s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=u, unit_pct=100, is_main=True))
    s.flush()

    wbs.renumber(s, pjt_seq)
    all_tasks = load_tasks(s, pjt_seq)
    schedule.push_plan(s, all_tasks, [d for d in s.scalars(select(WbDep).where(WbDep.pjt_seq == pjt_seq))], auto=True)
    s.flush()
    wbs.recalc_summary(s, pjt_seq=pjt_seq)
    forecast = schedule.recalc_forecast(s, pjt_seq=pjt_seq)
    modules = [t for t in sorted(made.values(), key=lambda t: t.disp_id or 0) if t.task_type_cd == types["모듈"]]
    try:
        from pms.modules.mf import services as mf

        for t in modules:
            res = mf.register_module(s, pjt_seq=pjt_seq, task_seq=t.task_seq, task_key=t.task_key, unit_seq=t.unit_seq, task_name=t.task_name)
            if isinstance(res, dict) and not res.get("ok", True):
                raise Invalid(res.get("message") or "모듈 작업에는 호기를 지정해야 합니다.")
    except ImportError:
        pass
    p.tmpl_seq, p.tmpl_ver = tmpl.tmpl_seq, tmpl.ver
    snap_seq = snapshot.make_snapshot(s, pjt_seq=pjt_seq, trigger="템플릿 생성", user_seq=user_seq)
    h.add("작업", "템플릿 생성", after=f"템플릿 생성: {len(items)}행 ({tmpl.tmpl_name} v{tmpl.ver})")
    h.attach_snapshot(snap_seq)
    s.flush()
    gate = gr_gate_sync(s, pjt_seq)
    rejudge = wk_rejudge(s, pjt_seq)
    if gone_keys:
        try:
            from pms.modules.mf import services as mf

            mf.on_tasks_deleted(s, task_keys=gone_keys)
        except ImportError:
            pass
    final = load_tasks(s, pjt_seq)
    warnings = ship_late_warnings(s, pjt_seq, final) + [{"code": "GATE", "message": w} for w in (gate.get("warnings") or [])]
    r_ = root_of(final)
    return {"ok": True, "pjt_seq": pjt_seq, "row_count": len(items), "unit_count": len(units), "module_count": len(modules),
            "plan_from": r_.plan_from if r_ else None, "plan_to": r_.plan_to if r_ else None, "batch_no": h.batch_no, "snap_seq": snap_seq,
            "warnings": warnings, "forecast": forecast, "gate": gate, "rejudge": rejudge}
