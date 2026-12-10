"""05-01 모듈·설비 관리의 트리 표 (설계서 05 5.1절): 프로젝트 > 호기(설비) > 모듈 > 하위 작업.

한 줄의 `node_kind`는 `프로젝트`·`호기`·`모듈`·`작업`, `level`은 0·1·2·3이다. 들여쓴 이름은 `tree_name`이다. 규칙 ①~⑤:
① 모듈 줄은 `mf_module` 행이 있는 모듈 작업이고 순서는 호기 순번 → 모듈 번호. ② 완료/전체 계산은 `module.counts`와 같다(말단 작업 / 모듈).
③ 미결 NCR 수는 그 모듈 아래 작업에 연결된 미결 NCR, 경고 자재 수는 그 모듈 아래 작업(소요 작업)에 연결된 경고·주의 자재.
④ 호기가 없는 모듈 작업은 `호기 미지정` 줄 아래에 모은다. ⑤ 저장하지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ..sy.access import visible_projects
from .common import TaskIndex, cd, projects_by_seq, strip_unit_head, user_names
from .models import MfMat, MfMatLink, MfModule, MfNcr, MfUnit

INDENT = "　"  # 전각 공백(화면에서 줄어들지 않는다)
STATUS_NAMES = ("시작전", "진행중", "지연", "완료")


def _unit_forecasts(s: Session, pjt_seq: int) -> dict[int, dict]:
    try:
        from ..pj import services as pj

        return {r["unit_seq"]: r for r in pj.unit_forecast(s, pjt_seq=pjt_seq)}
    except Exception:  # noqa: BLE001  02 계산이 없거나 프로젝트를 못 찾아도 트리는 그린다
        return {}


def _alert_counts(s: Session, pjt_ids: list[int], idx: TaskIndex) -> tuple[dict, dict]:
    """경고·주의 자재 수: 호기별, 모듈별(소요 작업에서 올라가 찾은 모듈)."""
    by_unit: dict[int, int] = defaultdict(int)
    by_module: dict[int, int] = defaultdict(int)
    rows = s.execute(select(MfMat, MfMatLink.use_task_key).join(MfMatLink, MfMatLink.mat_seq == MfMat.mat_seq, isouter=True)
                     .where(MfMat.pjt_seq.in_(pjt_ids), MfMat.is_gone.is_(False), MfMat.alert_level.in_((1, 2)))).all()
    for m, use_key in rows:
        if m.unit_seq:
            by_unit[m.unit_seq] += 1
        t = idx.get(use_key)
        mod = idx.module_of(t) if t is not None else None
        if mod is not None:
            by_module[mod.module_seq] += 1
    return by_unit, by_module


def _counts(ncrs: list[MfNcr], idx: TaskIndex) -> tuple[dict, dict, dict]:
    by_module, by_unit, by_task = defaultdict(int), defaultdict(int), defaultdict(int)
    for n in ncrs:
        if n.module_seq:
            by_module[n.module_seq] += 1
        if n.unit_seq:
            by_unit[n.unit_seq] += 1
        if n.task_key:
            by_task[n.task_key] += 1
    return by_module, by_unit, by_task


def tree(s: Session, user_seq: int, cond: dict) -> tuple[list[dict], dict]:
    """조회조건 `pjt_seq`·`unit_seq`·`module_kind_cd`·`status_cd`(모듈 작업 상태)·`dept_seq`·`ncr_only`·`mat_only`·`hide_done`. 보이는 프로젝트만."""
    from ..pj.models import WbTask, WbTaskAssign
    from ..sy.models import SyDept

    vis = select(MfUnit.pjt_seq).where(MfUnit.pjt_seq.in_(visible_projects(s, user_seq))).distinct()
    if cond.get("pjt_seq"):
        vis = vis.where(MfUnit.pjt_seq == int(cond["pjt_seq"]))
    pjt_ids = sorted(s.scalars(vis))
    badges = dict.fromkeys(("all", "todo", "doing", "delay", "done", "ncr", "mat"), 0)
    if not pjt_ids:
        return [], badges
    pjts = projects_by_seq(s, pjt_ids)
    idx = TaskIndex(s, pjt_ids)
    units = list(s.scalars(select(MfUnit).where(MfUnit.pjt_seq.in_(pjt_ids)).order_by(MfUnit.pjt_seq, MfUnit.unit_order, MfUnit.unit_seq)))
    ncrs = list(s.scalars(select(MfNcr).where(MfNcr.pjt_seq.in_(pjt_ids), MfNcr.is_open.is_(True))))
    ncr_mod, ncr_unit, ncr_task = _counts(ncrs, idx)
    ncr_pjt: dict[int, int] = defaultdict(int)
    for n in ncrs:
        ncr_pjt[n.pjt_seq] += 1
    mat_unit, mat_mod = _alert_counts(s, pjt_ids, idx)
    done_cd = cd(s, "3010", "완료")
    status_by_name = {n: cd(s, "3010", n) for n in STATUS_NAMES}
    mods = list(s.scalars(select(MfModule).where(MfModule.pjt_seq.in_(pjt_ids), MfModule.is_deleted.is_(False))
                          .order_by(MfModule.pjt_seq, MfModule.unit_seq, MfModule.module_no)))
    depts = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept))}
    main = {a.task_seq: a.user_seq for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.is_main.is_(True)))}
    names = user_names(s, set(main.values()) | {p.pm_user_seq for p in pjts.values()})

    def mod_task(m):
        return idx.by_seq.get(m.task_seq)

    def passes_base(m: MfModule) -> bool:
        t = mod_task(m)
        if t is None:
            return False
        if cond.get("unit_seq") and m.unit_seq != int(cond["unit_seq"]):
            return False
        if cond.get("module_kind_cd") and m.module_kind_cd != cond["module_kind_cd"]:
            return False
        if cond.get("dept_seq") and t.dept_seq != int(cond["dept_seq"]):
            return False
        return not (cond.get("hide_done") and t.status_cd == done_cd)

    base = [m for m in mods if passes_base(m)]
    for m in base:  # 건수 배지: 상태·NCR·자재 조건을 뺀 나머지 조건에 맞는 모듈 줄 수
        t = mod_task(m)
        badges["all"] += 1
        for key, nm in (("todo", "시작전"), ("doing", "진행중"), ("delay", "지연"), ("done", "완료")):
            badges[key] += 1 if t.status_cd == status_by_name[nm] else 0
        badges["ncr"] += 1 if ncr_mod.get(m.module_seq) else 0
        badges["mat"] += 1 if mat_mod.get(m.module_seq) else 0

    def passes(m: MfModule) -> bool:
        t = mod_task(m)
        if cond.get("status_cd") and t.status_cd != cond["status_cd"]:
            return False
        if cond.get("ncr_only") and not ncr_mod.get(m.module_seq):
            return False
        return not (cond.get("mat_only") and not mat_mod.get(m.module_seq))

    shown = [m for m in base if passes(m)]
    filtered = bool(cond.get("status_cd") or cond.get("ncr_only") or cond.get("mat_only") or cond.get("unit_seq") or cond.get("module_kind_cd")
                    or cond.get("dept_seq") or cond.get("hide_done"))
    mods_by_unit: dict[int, list[MfModule]] = defaultdict(list)
    for m in shown:
        mods_by_unit[m.unit_seq].append(m)
    all_by_unit: dict[int, list[MfModule]] = defaultdict(list)
    for m in mods:
        all_by_unit[m.unit_seq].append(m)

    def mtext(lst: list[MfModule]) -> str:
        total = len(lst)
        done = sum(1 for m in lst if (mod_task(m) is not None and mod_task(m).status_cd == done_cd))
        return f"{done}/{total}" if total else "—"

    rows: list[dict] = []
    for pid in pjt_ids:
        p = pjts[pid]
        p_units = [u for u in units if u.pjt_seq == pid]
        p_mods_all = [m for m in mods if m.pjt_seq == pid]
        if filtered and not any(mods_by_unit.get(u.unit_seq) for u in p_units):
            continue
        rows.append({"node_id": f"P:{pid}", "level": 0, "node_kind": "프로젝트", "tree_name": f"{p.pjt_name} ({p.erp_pjt_no})", "pjt_seq": pid, "pjt_no": p.erp_pjt_no,
                     "pm_name": names.get(p.pm_user_seq), "module_text": mtext(p_mods_all), "due_date": max((u.deliv_plan_date for u in p_units if u.deliv_plan_date), default=None),
                     "ncr_cnt": ncr_pjt.get(pid, 0), "mat_cnt": sum(mat_unit.get(u.unit_seq, 0) for u in p_units)})
        fc = _unit_forecasts(s, pid)
        for u in p_units:
            ms = mods_by_unit.get(u.unit_seq, [])
            if filtered and not ms:
                continue
            f = fc.get(u.unit_seq) or {}
            rows.append({"node_id": f"U:{u.unit_seq}", "level": 1, "node_kind": "호기", "tree_name": INDENT + f"{u.unit_name or u.erp_unit_no} ({u.erp_unit_no})",
                         "pjt_seq": pid, "pjt_no": p.erp_pjt_no, "unit_seq": u.unit_seq, "ship_status": "납품" if u.ship_status == "Y" else "미납품",
                         "due_date": u.deliv_plan_date, "fc_ship_date": f.get("fc_to"), "float_days": f.get("due_float"),
                         "due_judge": code_name(u.due_judge_cd, session=s) if u.due_judge_cd else None, "module_text": mtext(all_by_unit.get(u.unit_seq, [])),
                         "ncr_cnt": ncr_unit.get(u.unit_seq, 0), "mat_cnt": mat_unit.get(u.unit_seq, 0)})
            for m in ms:
                t = mod_task(m)
                subs = idx.leaves_under(t)
                leaves_done = sum(1 for x in subs if x.status_cd == done_cd)
                rows.append({"node_id": f"M:{m.module_seq}", "level": 2, "node_kind": "모듈", "tree_name": INDENT * 2 + f"{m.module_no} {strip_unit_head(t.task_name)}",
                             "pjt_seq": pid, "pjt_no": p.erp_pjt_no, "unit_seq": u.unit_seq, "module_seq": m.module_seq, "task_seq": t.task_seq, "task_key": t.task_key,
                             "module_no": m.module_no, "module_name": strip_unit_head(t.task_name), "module_kind_cd": m.module_kind_cd,
                             "status": code_name(t.status_cd, session=s) if t.status_cd else None, "status_cd": t.status_cd,
                             "module_text": f"{leaves_done}/{len(subs)}" if subs else "—", "done_rate": float(t.done_rate) if t.done_rate is not None else None,
                             "plan_from": t.plan_from, "plan_to": t.plan_to, "act_to": t.act_to, "dept_name": depts.get(t.dept_seq),
                             "assignee_name": names.get(main.get(t.task_seq)), "erp_item_no": m.erp_item_no, "ncr_cnt": ncr_mod.get(m.module_seq, 0),
                             "mat_cnt": mat_mod.get(m.module_seq, 0)})
                for x in idx.descendants(t):
                    rows.append({"node_id": f"T:{x.task_seq}", "level": 3, "node_kind": "작업", "tree_name": INDENT * 3 + f"{x.disp_id if x.disp_id is not None else ''} {x.task_name or ''}".strip(),
                                 "pjt_seq": pid, "pjt_no": p.erp_pjt_no, "unit_seq": u.unit_seq, "module_seq": m.module_seq, "task_seq": x.task_seq, "task_key": x.task_key,
                                 "proc_name": code_name(x.proc_cd, session=s) if x.proc_cd else None, "status": code_name(x.status_cd, session=s) if x.status_cd else None,
                                 "status_cd": x.status_cd, "plan_to": x.plan_to, "done_rate": float(x.done_rate) if x.done_rate is not None else None,
                                 "assignee_name": names.get(main.get(x.task_seq)), "ncr_cnt": ncr_task.get(x.task_key, 0)})
        # ④ 호기 없는 모듈 작업(받은 데이터 오류를 숨기지 않는다). 필터가 걸리면 건너뛴다
        if not filtered:
            module_type = cd(s, "2004", "모듈")
            orphans = [t for t in idx.rows if t.pjt_seq == pid and t.task_type_cd == module_type and t.unit_seq is None]
            if orphans:
                rows.append({"node_id": f"U:0:{pid}", "level": 1, "node_kind": "호기", "tree_name": INDENT + "호기 미지정", "pjt_seq": pid, "pjt_no": p.erp_pjt_no})
                for t in orphans:
                    rows.append({"node_id": f"M:t{t.task_seq}", "level": 2, "node_kind": "모듈", "tree_name": INDENT * 2 + strip_unit_head(t.task_name), "pjt_seq": pid,
                                 "task_seq": t.task_seq, "task_key": t.task_key, "module_name": strip_unit_head(t.task_name),
                                 "status": code_name(t.status_cd, session=s) if t.status_cd else None, "ncr_cnt": 0, "mat_cnt": 0})
    return rows, badges
