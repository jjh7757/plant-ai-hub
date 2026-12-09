"""02-06 작업(WBS·간트)·02-07 작업 상세 화면이 같이 쓰는 읽기·변환 도우미 (설계서 02 5.3절).

계산은 엔진(`wbs.py`·`edit.py`·`lock.py` …)이 한다. 여기서는 화면이 그릴 자료를 모으고(상대 모듈 03·04·05의 값 포함), 화면이 보낸 값을
엔진 입력(`save_tasks`의 `rows`·`deps`)으로 바꾸는 일만 한다. 아무것도 커밋하지 않는다.

| 함수 | 하는 일 |
|---|---|
| `my_access(s, p, user_seq, tasks)` | 그 사람의 편집 권한 요약: `{"is_pm", "is_pl", "scope"(None=모두, 집합=PL의 맡긴 범위 task_seq), "can_edit"}` |
| `task_rows(...)` | 02-06 시트 `tasks`의 행(PROJECT 행 포함). get_wbs의 열 + 모듈 `n/m`·게이트·산출물·담당자 글·편집 범위·필터 적중 |
| `dep_rows(s, pjt_seq)` | 시트 `deps`의 행 |
| `project_head(...)` | 02-06 머리(프로젝트 요약·잠금·기준선 목록·표 위 표시·콤보 선택지·간트 표식) |
| `save_rows_from_current(...)` | 02-07이 한 행만 고쳐 `save_tasks`를 부를 때, 지금 표 전체를 엔진 입력 모양으로 바꾼다 |
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ...lookups import fill_help
from ..sy.models import SyDept, SyUser
from .common import (
    children_map, load_deps, load_tasks, mf_units, name_of, ordered, root_of, today, unit_due_dates,
)
from .baseline import _catchup_label
from .models import PjPlScope, PjTeam, WbBaseline, WbStage
from .team import member_of, roles_of

APPROVER_ROLES = {"PM", "PMO", "PL", "팀원"}  # 8.2절 승인자 후보
CLOSED = ("홀드", "종료")


# ---------------------------------------------------------------- 권한 요약


def my_access(s: Session, p, user_seq: int, tasks: list | None = None) -> dict:
    """PM(`pm_user_seq` 또는 역할 PM) / 맡긴 범위가 있는 PL / 그 밖. 서버의 최종 판정은 엔진 `save_tasks`가 다시 한다."""
    tasks = tasks if tasks is not None else load_tasks(s, p.pjt_seq)
    m = member_of(s, p.pjt_seq, user_seq)
    roles = roles_of(s, m.team_seq) if m else []
    is_pm = p.pm_user_seq == user_seq or "PM" in roles
    scope: set[int] | None = None
    is_pl = False
    if not is_pm and "PL" in roles:
        is_pl = True
        ch = children_map(tasks)
        by_seq = {t.task_seq: t for t in tasks}
        scope = set()
        stack = [by_seq[r] for r in s.scalars(select(PjPlScope.task_seq).where(PjPlScope.team_seq == m.team_seq)) if r in by_seq]
        while stack:
            t = stack.pop()
            if t.task_seq in scope:
                continue
            scope.add(t.task_seq)
            stack.extend(ch.get(t.task_seq, []))
    closed = name_of(s, p.mgmt_status_cd) in CLOSED
    return {"is_pm": is_pm, "is_pl": is_pl, "scope": scope, "roles": roles, "closed": closed,
            "can_edit": (not closed) and (is_pm or (is_pl and bool(scope)))}


# ---------------------------------------------------------------- 상대 모듈 값 (없으면 비운다)


def gate_info(s: Session, pjt_seq: int) -> list[dict]:
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return []
    return list((gr.gate_of_task(s, pjt_seq=pjt_seq) or {}).get("gates") or [])


def deliv_kinds(s: Session) -> dict[int, str]:
    try:
        from pms.modules.gr.models import DvKind
    except ImportError:
        return {}
    return {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind).order_by(DvKind.sort_no, DvKind.kind_seq))}


def deliv_check(s: Session, task_seqs: list[int]) -> dict:
    if not task_seqs:
        return {}
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return {}
    return gr.deliv_required_check(s, task_seqs=task_seqs) or {}


def module_text(s: Session, task_key: str) -> str | None:
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return None
    r = mf.module_counts(s, task_key=task_key) or {}
    return r.get("text")


def open_counts(s: Session, pjt_seq: int) -> dict:
    zero = {"pending_req_cnt": 0, "open_overrun_cnt": 0, "effective_overrun_cnt": 0, "active_catchup_cnt": 0}
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        return zero
    return {**zero, **(wk.wk_open_counts(s, pjt_seq=pjt_seq) or {})}


def assignee_texts(s: Session, task_seqs: list[int]) -> dict[int, str]:
    from .snapshot import _assignee_texts

    return _assignee_texts(s, task_seqs)


# ---------------------------------------------------------------- 시트 `tasks`


FILTERS = ("전체", "내 작업", "지연 작업", "크리티컬", "주요·Key", "마일스톤")


def task_rows(s: Session, p, *, user_seq: int, access: dict, flt: dict | None = None) -> list[dict]:
    from .wbs import get_wbs

    flt = flt or {}
    base = get_wbs(s, pjt_seq=p.pjt_seq)
    seqs = [r["task_seq"] for r in base]
    texts = assignee_texts(s, seqs)
    gates = gate_info(s, p.pjt_seq)
    gate_of_stage = {g.get("stage_task_seq"): g for g in gates if g.get("stage_task_seq") is not None}
    gate_tasks = {g.get("gate_task_seq"): g for g in gates if g.get("gate_task_seq") is not None}
    chk = deliv_check(s, [r["task_seq"] for r in base if r["is_work_leaf"]])
    kinds = deliv_kinds(s)
    units = {u["unit_seq"]: u for u in mf_units(s, p.pjt_seq)}
    scope = access["scope"]
    rows: list[dict] = []
    for r in base:
        seq = r["task_seq"]
        is_root = r["parent_seq"] is None
        g_stage, g_task = gate_of_stage.get(seq), gate_tasks.get(seq)
        d = chk.get(seq) or {}
        kind_name = d.get("kind_name") or (kinds.get(r["deliv_kind_seq"]) if r["deliv_kind_seq"] else None)
        deliv_text = None
        if r["is_work_leaf"] and (d.get("is_required") or r["deliv_kind_seq"]):
            deliv_text = f"{kind_name or '미지정'} {'O' if d.get('registered') else 'X'}"
        in_scope = False
        if not is_root and not access["closed"]:
            in_scope = access["is_pm"] or (access["is_pl"] and seq in (scope or ()))
        row = {**r, "pjt_seq": p.pjt_seq, "assignee_text": texts.get(seq),
               "module_text": module_text(s, r["task_key"]) if r["task_type"] == "모듈" else None,
               "is_gate_task": g_task is not None,
               "gate_text": (" ".join(x for x in (g_stage.get("gate_code"), g_stage.get("gate_name")) if x) if g_stage else None),
               "gate_status": (g_stage.get("status_name") if g_stage else None),
               "deliv_kind_name": kind_name, "deliv_text": deliv_text, "deliv_registered": d.get("registered") if d else None,
               "deliv_required": bool(d.get("is_required")) if d else False,
               "unit_nm": (units.get(r["unit_seq"]) or {}).get("unit_name") if r["unit_seq"] else None,
               "erp_unit_no": (units.get(r["unit_seq"]) or {}).get("erp_unit_no") if r["unit_seq"] else None,
               "approver_text": ("게이트 심사 (PMO)" if g_task is not None else None), "in_scope": bool(in_scope)}
        rows.append(row)
    fill_help(s, rows, "dept_seq", "dept")
    fill_help(s, rows, "approver_user_seq", "user")
    for row in rows:
        if row["approver_text"] is None and row["is_work_leaf"]:
            row["approver_text"] = row.get("approver_user_nm") or "=== PM ==="
    _apply_filter(s, rows, flt, user_seq)
    return rows


def _apply_filter(s: Session, rows: list[dict], flt: dict, user_seq: int) -> None:
    """`hit` 칸: 보기 필터(2016)와 WBS 필터(부서·담당자·유형·상태·호기)에 맞는 행. 맞는 행의 상위 행도 `hit`(트리를 보이려고).
    행을 빼지 않는다 — 편집 표는 전체가 있어야 저장할 수 있다."""
    view = code_name(flt["view_cd"], session=s) if flt.get("view_cd") else "전체"
    mine: set[int] = set()
    if view == "내 작업":
        from .models import WbTaskAssign

        mine = set(s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == user_seq)))
    assignee = int(flt["assignee_user_seq"]) if flt.get("assignee_user_seq") else None
    assigned: set[int] = set()
    if assignee:
        from .models import WbTaskAssign

        assigned = set(s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == assignee)))
    by_seq = {r["task_seq"]: r for r in rows}

    def ok(r: dict) -> bool:
        if r["parent_seq"] is None:
            return False
        if view == "내 작업" and r["task_seq"] not in mine:
            return False
        if view == "지연 작업" and r.get("status") != "지연":
            return False
        if view == "크리티컬" and not r["is_critical"]:
            return False
        if view == "주요·Key" and r.get("task_flag") not in ("주요", "Key"):
            return False
        if view == "마일스톤" and not r["is_milestone"]:
            return False
        if flt.get("dept_seq") and r["dept_seq"] != int(flt["dept_seq"]):
            return False
        if assignee and r["task_seq"] not in assigned:
            return False
        if flt.get("task_type_cd") and r["task_type_cd"] != flt["task_type_cd"]:
            return False
        if flt.get("status_cd") and r["status_cd"] != flt["status_cd"]:
            return False
        if flt.get("unit_seq") and r["unit_seq"] != int(flt["unit_seq"]):
            return False
        return True

    active = view != "전체" or any(flt.get(k) for k in ("dept_seq", "assignee_user_seq", "task_type_cd", "status_cd", "unit_seq"))
    for r in rows:
        r["hit"] = True if not active else False
    if not active:
        return
    for r in rows:
        if ok(r):
            cur = r
            while cur is not None:
                cur["hit"] = True
                cur = by_seq.get(cur["parent_seq"])


def dep_rows(s: Session, pjt_seq: int) -> list[dict]:
    tasks = load_tasks(s, pjt_seq)
    by_seq = {t.task_seq: t for t in tasks}
    out = []
    for d in load_deps(s, pjt_seq):
        a, b = by_seq.get(d.pred_task_seq), by_seq.get(d.succ_task_seq)
        if a is None or b is None:
            continue
        out.append({"pred": a.task_key, "succ": b.task_key, "dep_type": name_of(s, d.dep_type_cd), "lag_days": d.lag_days or 0,
                    "pred_disp_id": a.disp_id, "succ_disp_id": b.disp_id})
    out.sort(key=lambda r: ((r["succ_disp_id"] or 0), (r["pred_disp_id"] or 0)))
    return out


# ---------------------------------------------------------------- 머리


def lock_view(s: Session, pjt_seq: int, user_seq: int) -> dict:
    from .lock import lock_status

    st = lock_status(s, pjt_seq=pjt_seq)
    if st is None:
        return {"state": "free", "user_seq": None, "user_name": None, "started_at": None, "last_active_at": None, "session_id": None}
    return {"state": "mine" if st["user_seq"] == user_seq else "other", **st}


def banner_text(lock: dict, closed_reason: str | None) -> str:
    if closed_reason:
        return closed_reason
    if lock["state"] == "mine":
        return f"프로젝트 편집 시작시간 : {lock['started_at']:%Y-%m-%d %H:%M} ({lock['user_name']})"
    if lock["state"] == "other":
        return f"{lock['user_name']}님이 {lock['started_at']:%Y-%m-%d %H:%M}부터 편집 중입니다"
    return "읽기 전용 — 편집하려면 [편집]"


def team_options(s: Session, pjt_seq: int) -> list[dict]:
    """팀 구성의 활성 멤버(자원배정·승인자 후보). `can_assign`(역할이 조회뿐이 아님), `can_approve`(PM·PMO·PL·팀원)."""
    from .edit import _team_candidates

    cand = _team_candidates(s, pjt_seq)
    day = today()
    members = [m for m in s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.is_active.is_(True)))
               if m.join_to is None or m.join_to >= day]
    users = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({m.user_seq for m in members} or {0})))}
    depts = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept))}
    out = []
    for m in members:
        u = users.get(m.user_seq)
        if u is None:
            continue
        roles = roles_of(s, m.team_seq)
        out.append({"user_seq": m.user_seq, "user_name": u.user_name, "dept_seq": u.dept_seq, "dept_name": depts.get(u.dept_seq),
                    "roles": roles, "can_assign": m.user_seq in cand, "can_approve": bool(set(roles) & APPROVER_ROLES)})
    out.sort(key=lambda r: (r["user_name"] or "", r["user_seq"]))
    return out


def project_head(s: Session, p, *, user_seq: int, access: dict, tasks: list, rows: list[dict]) -> dict:
    from .baseline import REASONS
    from .services import list_baselines

    lock = lock_view(s, p.pjt_seq, user_seq)
    mgmt = name_of(s, p.mgmt_status_cd)
    closed_reason = "홀드·종료된 프로젝트는 편집할 수 없습니다." if mgmt in CLOSED else None
    root = root_of(tasks)
    leaf_tasks = [t for t in tasks if t.parent_seq is not None]
    baselines = list_baselines(s, pjt_seq=p.pjt_seq)
    has_actual = any(t.act_from is not None for t in leaf_tasks if t.is_leaf)
    empty = len(leaf_tasks) == 0
    gates = gate_info(s, p.pjt_seq)
    stage_rows = {r["task_seq"]: r for r in rows}
    gate_markers = []
    for g in gates:
        t = stage_rows.get(g.get("gate_task_seq"))
        gate_markers.append({"gate_code": g.get("gate_code"), "gate_name": g.get("gate_name"), "status_name": g.get("status_name"),
                             "task_key": t["task_key"] if t else None, "plan_to": g.get("plan_to") or (t["plan_to"] if t else None)})
    units = mf_units(s, p.pjt_seq)
    due = unit_due_dates(s, p.pjt_seq)
    catchup = None
    if p.pending_catchup_seq:
        catchup = {"catchup_seq": p.pending_catchup_seq,
                   "text": f"Catch-Up Plan {_catchup_label(s, p.pending_catchup_seq)} 반영 중 — 저장한 뒤 [변경계획]으로 기준선을 남기세요"}
    sel = s.get(WbBaseline, p.current_bl_seq) if p.current_bl_seq else None
    return {
        "pjt_seq": p.pjt_seq, "pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "status_cd": p.status_cd, "status": name_of(s, p.status_cd),
        "mgmt_status": mgmt, "is_closed": closed_reason is not None, "auto_schedule_yn": bool(p.auto_schedule_yn), "today": today(),
        "me": user_seq, "tmpl_seq": p.tmpl_seq, "tmpl_ver": p.tmpl_ver, "plan_from": root.plan_from if root else None,
        "plan_to": root.plan_to if root else None, "fc_to": root.fc_to if root else None, "task_count": len(leaf_tasks),
        "role": {"is_pm": access["is_pm"], "is_pl": access["is_pl"], "roles": access["roles"], "can_edit": access["can_edit"],
                 "scope_task_seqs": None if access["scope"] is None else sorted(access["scope"]),
                 "can_edit_approver": access["is_pm"] and not access["closed"], "can_stage_edit": access["is_pm"] and not access["closed"],
                 "can_baseline": access["is_pm"] and not access["closed"], "can_template": access["is_pm"] and not access["closed"],
                 "can_force_unlock": _can_force(s, p, user_seq), "can_set_auto_schedule": access["is_pm"] and not access["closed"]},
        "lock": lock, "banner": banner_text(lock, closed_reason), "edit_blocked_reason": closed_reason, "catchup": catchup,
        "empty_wbs": empty, "can_make_from_template": empty and access["is_pm"] and not access["closed"],
        "can_rebuild": (not empty) and access["is_pm"] and not access["closed"] and not baselines and not has_actual,
        "baselines": baselines, "has_initial": any(b["bl_no"] == "BL00" for b in baselines),
        "current_baseline": sel.bl_no if sel else None, "reasons": list(REASONS), "open_counts": open_counts(s, p.pjt_seq),
        "gate_markers": gate_markers,
        "due_markers": [{"unit_seq": u["unit_seq"], "erp_unit_no": u.get("erp_unit_no"), "due_date": due.get(u["unit_seq"])}
                        for u in units if due.get(u["unit_seq"])],
        "options": {
            "stages": [{"stage_seq": x.stage_seq, "stage_name": x.stage_name, "gate_code": x.gate_code, "gate_name": x.gate_name}
                       for x in s.scalars(select(WbStage).where(WbStage.use_yn.is_(True)).order_by(WbStage.stage_order))],
            "units": [{"unit_seq": u["unit_seq"], "erp_unit_no": u.get("erp_unit_no"), "unit_name": u.get("unit_name"),
                       "unit_order": u.get("unit_order"), "due_date": u.get("due_date")} for u in units],
            "team": team_options(s, p.pjt_seq),
            "deliv_kinds": [{"kind_seq": k, "kind_name": n} for k, n in deliv_kinds(s).items()],
        },
    }


def _can_force(s: Session, p, user_seq: int) -> bool:
    if p.pm_user_seq == user_seq:
        return True
    from ..sy.services import group_members

    return user_seq in group_members("SYSADMIN", session=s)


# ---------------------------------------------------------------- 02-07: 한 행만 고쳐 저장


def save_rows_from_current(s: Session, pjt_seq: int, *, changes: dict[str, dict], dep_changes: dict[str, list[dict]] | None = None):
    """지금 저장된 표 전체를 `save_tasks` 입력으로 바꾸고 `changes = {task_key: {칸: 값}}`을 덮어 쓴다.

    돌려주는 `(rows, deps)`: 선행관계는 `dep_changes = {후속 task_key: [{"pred", "dep_type", "lag_days"}]}`가 있는 후속만 바꾸고 나머지는 그대로 다시 보낸다.
    `dep_changes`가 None이면 `deps`도 None(선행관계를 건드리지 않는다).
    """
    tasks = load_tasks(s, pjt_seq)
    by_seq = {t.task_seq: t for t in tasks}
    out = []
    for t in ordered(tasks):
        if t.parent_seq is None:
            continue
        par = by_seq[t.parent_seq]
        row = {"task_key": t.task_key, "parent": par.task_key if par.parent_seq is not None else None, "task_type_cd": t.task_type_cd}
        if t.stage_seq is not None and name_of(s, t.task_type_cd) == "STAGE":
            row["stage_seq"] = t.stage_seq
        row.update(changes.get(t.task_key, {}))
        out.append(row)
    deps = None
    if dep_changes is not None:
        deps = []
        for d in load_deps(s, pjt_seq):
            a, b = by_seq.get(d.pred_task_seq), by_seq.get(d.succ_task_seq)
            if a is None or b is None or b.task_key in dep_changes:
                continue
            deps.append({"pred": a.task_key, "succ": b.task_key, "dep_type": name_of(s, d.dep_type_cd) or "FS", "lag_days": d.lag_days or 0})
        for succ, items in dep_changes.items():
            for it in items:
                deps.append({"pred": it["pred"], "succ": succ, "dep_type": it.get("dep_type") or "FS", "lag_days": it.get("lag_days") or 0})
    return out, deps
