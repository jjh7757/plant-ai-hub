"""작업 편집 저장 (PMS 02 5.3절 규칙 9, 7.1·7.2·7.4·7.12·7.13·7.15절).

02-06 화면이 보내는 **편집한 표 전체**를 한 번에 받는 처리다. 화면은 저장 전 바꿈을 브라우저에만 갖고 있다가 [저장] 때 표 전체와 선행관계 전체를 보낸다.
서버는 검사하고, 지금 WBS와 맞춰 행을 더하고 고치고 지운다. 커밋하지 않는다(부른 쪽 트랜잭션).

### `save_tasks(s, *, pjt_seq, rows, deps, user_seq, session_id=None, base_date=None, path="화면")`

`rows`: PROJECT 행을 뺀 **작업 행 전체**(위에서 아래, 깊이 우선 순서 = 형제 순서). 없는 행은 삭제로 본다.
```
{"task_key": str | None,        # 있는 행은 키, 새 행은 비움
 "ref": str | None,             # 새 행을 가리키는 화면의 임시 이름(새 행의 하위·선행에서 쓴다). 안 주면 `new#행번호`
 "parent": str | None,          # 상위 행의 task_key 또는 ref. 비우면 PROJECT 바로 아래(STAGE)
 "task_name", "task_type"(또는 task_type_cd: PROJECT 아닌 STAGE·모듈·TASK), "task_flag"(주요·Key·비움), "stage_seq"(STAGE 행),
 "proc"(공정 구분 이름·코드), "unit_seq", "dept_seq", "is_milestone", "plan_from", "plan_to", "plan_days",
 "approver_user_seq", "deliv_kind_seq", "memo", "guide_text",
 "assignees": [{"user_seq", "unit_pct"(1~100, 기본 100), "is_main"}]}    # 키가 없으면 배정을 건드리지 않는다. 빈 목록이면 모두 뺀다
```
- 있는 행에서 안 보낸 칸은 지금 값을 쓴다. 날짜 칸은 날짜 또는 `YYYY-MM-DD` 글. 코드 칸은 이름도 되고 코드값도 된다.
- 날짜(7.2절): 마일스톤이면 기간 0, 시작 = 완료. 아니면 시작·완료가 있으면 기간은 그 차이 + 1. 시작과 기간만 오면 완료를 구하고, 기간을 보내고 완료를 안 보내면 완료를 다시 구한다.
- 요약 행(하위가 있는 행)의 날짜·가중치·계획공수·완료율·실적일은 서버가 하위에서 계산한다. 보낸 값은 버린다. 실적(실적시작·완료율)이 있는 작업 아래에 하위 작업을 넣을 수 없다.

`deps`: `[{"pred": task_key|ref, "succ": task_key|ref, "dep_type": "FS", "lag_days": int}]` 전체. `None`이면 선행관계를 건드리지 않는다(지운 행의 것만 지운다).

검사(오류는 `Invalid`의 `errors[]`에 모아 한 번에): 계층 규칙·깊이 6단·같은 STAGE 두 번·이름·모듈의 호기·날짜·담당 후보(02-05 규칙 3)·선행(말단끼리, FS만, 순환 시 순환한 ID)·PL의 맡긴 범위.
`Conflict`: 홀드·종료 프로젝트(`project_closed`), 편집 잠금 없음·남의 것(`lock_required`·`lock_lost`), 지울 수 없는 작업(`delete_blocked`, 본문 `blocked`).
`Forbidden`: PM도 맡긴 범위가 있는 PL도 아닌 사람, PL이 범위 밖을 고침·STAGE를 더하거나 지움·승인자를 고침.

저장 순서(5.3절 규칙 9): 검사 → 계획 칸 쓰기(지운 행은 03·04·05로 다시 센 뒤 지움) → 05 `register_module`·`release_module` → 번호 다시 매김 → 자동일정이면 7.4절 →
`recalc_summary` → `recalc_forecast` → 스냅샷 `편집 저장`·히스토리 `작업` → 04 `gate_sync` → 03 `wk_rejudge` → 05 `on_tasks_deleted`.

출력: `{"ok", "pjt_seq", "added", "updated", "deleted", "task_count"(PROJECT 행 제외), "id_map"({ref: task_key}), "batch_no", "snap_seq", "warnings"
[{"code", "message", …}], "schedule": {"moved": [task_key…], "violations": [{"succ_key", "pred_key", "need"}…]}, "forecast", "gate", "rejudge"}`.
`warnings.code`: `SCHEDULE_VIOLATION`(자동일정 미사용인데 식을 어긴 후속, 02-06이 선행작업 칸에 빨간 테두리), `SHIP_LATE`(출하 마일스톤 계획이 납품예정일보다 늦음, `unit_seq`·`late_days`),
`GATE`(04 `gate_sync` 경고 글), `ERP_WBS_DELETE`(마지막 기준선에 있는 작업을 지움).

### `check_delete(s, *, pjt_seq, task_keys)` — 삭제 버튼을 누를 때(7.12절)
출력 `{"ok": bool, "target_count", "blocked": [{"task_seq", "task_key", "disp_id", "task_name", "reasons": [{"doc": "03"|"04"|"05"|"02", "label", "count"}], "text"}], "warnings": […]}`.
`text`는 "실적 승인 요청 2건(03), 이슈 1건(04)"처럼 문서별로 적은 글. 화면은 줄을 누르면 그 작업의 02-07 `연결` 칸으로 보낸다. 저장 때 같은 검사를 다시 한다.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, Forbidden, Invalid

from ..sy.models import SyDept, SyUser
from .common import (
    cd, cfg_int, children_map, days_inclusive, gr_gate_sync, is_work_leaf, label_of, load_deps, load_tasks, mf_units, name_of, ordered, project_of,
    root_of, stage_names, title_of, to_cd, today, type_cds, unit_due_dates, user_name_map, wk_rejudge, add_days, fmt,
)
from .history import History
from .models import PjPlScope, PjTeam, PjTeamRole, WbBaseline, WbBaselineTask, WbDep, WbStage, WbTask, WbTaskAssign

TRACKED = [("task_name", "작업명"), ("task_type_cd", "작업유형"), ("task_flag_cd", "작업종류"), ("proc_cd", "종류"), ("unit_seq", "호기"),
           ("dept_seq", "담당 부서"), ("is_milestone", "마일스톤"), ("plan_from", "계획시작"), ("plan_to", "계획완료"), ("plan_days", "기간"),
           ("approver_user_seq", "승인자"), ("deliv_kind_seq", "산출물"), ("memo", "메모"), ("guide_text", "가이드 설명")]
DATE_COLS = ("plan_from", "plan_to")


def _date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _int(v) -> int | None:
    return None if v is None or v == "" else int(v)


class _Node:
    __slots__ = ("id", "idx", "row", "existing", "parent_id", "vals", "children", "task", "assignees", "is_new")

    def __init__(self, nid: str, idx: int, row: dict, existing: WbTask | None):
        self.id, self.idx, self.row, self.existing = nid, idx, row, existing
        self.parent_id: str | None = None
        self.vals: dict[str, Any] = {}
        self.children: list[_Node] = []
        self.task: WbTask | None = existing
        self.assignees: list[dict] | None = None
        self.is_new = existing is None


# ---------------------------------------------------------------- 삭제 점검 (7.12절)


def _targets_with_descendants(tasks: list[WbTask], keys: list[str]) -> list[WbTask]:
    by_key = {t.task_key: t for t in tasks}
    ch = children_map(tasks)
    out: dict[int, WbTask] = {}
    stack = [by_key[k] for k in keys if k in by_key]
    while stack:
        t = stack.pop()
        if t.task_seq in out:
            continue
        out[t.task_seq] = t
        stack.extend(ch.get(t.task_seq, []))
    return sorted(out.values(), key=lambda t: t.disp_id or 0)


def _blocked(s: Session, p, targets: list[WbTask], stages: dict[int, str]) -> tuple[list[dict], list[dict]]:
    """문서별 걸린 건수를 센다. `(blocked, warnings)`."""
    seqs = [t.task_seq for t in targets]
    keys = [t.task_key for t in targets]
    reasons: dict[int, list[dict]] = defaultdict(list)
    for t in targets:
        if t.is_leaf and (t.act_from is not None or (t.done_rate or 0) > 0):
            reasons[t.task_seq].append({"doc": "02", "label": "실적", "count": 1})
    try:
        from pms.modules.wk import services as wk

        for seq, v in (wk.wk_count_refs(s, task_seqs=seqs) or {}).items():
            for k, label in (("req_cnt", "실적 승인 요청"), ("overrun_cnt", "Over-run"), ("catchup_cnt", "Catch-Up Plan 대상")):
                if v.get(k):
                    reasons[seq].append({"doc": "03", "label": label, "count": v[k]})
    except ImportError:
        pass
    try:
        from pms.modules.gr import services as gr

        for seq, v in (gr.ref_count_by_task(s, task_seqs=seqs) or {}).items():
            for k, label in (("issue_count", "이슈"), ("risk_count", "리스크"), ("doc_count", "산출물"), ("check_count", "게이트 점검 항목"),
                             ("gate_count", "게이트")):
                if v.get(k):
                    reasons[seq].append({"doc": "04", "label": label, "count": v[k]})
    except ImportError:
        pass
    try:
        from pms.modules.mf import services as mf

        by_key = {t.task_key: t.task_seq for t in targets}
        for key, v in (mf.count_refs(s, task_keys=keys) or {}).items():
            if not v.get("removable", True):
                for k, label in (("ncr_cnt", "NCR"), ("insp_cnt", "검사 결과")):
                    if v.get(k):
                        reasons[by_key[key]].append({"doc": "05", "label": label, "count": v[k]})
    except ImportError:
        pass
    blocked = []
    for t in targets:
        rs = reasons.get(t.task_seq)
        if rs:
            blocked.append({"task_seq": t.task_seq, "task_key": t.task_key, "disp_id": t.disp_id, "task_name": title_of(t, stages), "reasons": rs,
                            "text": ", ".join(f"{r['label']} {r['count']}건({r['doc']})" if r["doc"] != "02" else r["label"] + "이 있음" for r in rs)})
    warnings = []
    if name_of(s, p.kind_cd) != "자체 투자":
        last = s.scalar(select(WbBaseline.bl_seq).where(WbBaseline.pjt_seq == p.pjt_seq).order_by(WbBaseline.bl_no.desc()))
        if last is not None:
            in_bl = set(s.scalars(select(WbBaselineTask.task_key).where(WbBaselineTask.bl_seq == last, WbBaselineTask.task_key.in_(keys))))
            if in_bl:
                warnings.append({"code": "ERP_WBS_DELETE", "count": len(in_bl),
                                 "message": "ERP 프로젝트WBS등록에 있는 작업입니다. ERP 문서가 가리키고 있으면 ERP에서는 `삭제됨`으로 남습니다."})
    return blocked, warnings


def check_delete(s: Session, *, pjt_seq: int, task_keys: list[str]) -> dict:
    p = project_of(s, pjt_seq)
    tasks = load_tasks(s, pjt_seq)
    root = root_of(tasks)
    keys = [k for k in task_keys if root is None or k != root.task_key]
    targets = _targets_with_descendants(tasks, keys)
    blocked, warnings = _blocked(s, p, targets, stage_names(s))
    if root is not None and root.task_key in task_keys:
        blocked.insert(0, {"task_seq": root.task_seq, "task_key": root.task_key, "disp_id": root.disp_id, "task_name": root.task_name,
                           "reasons": [{"doc": "02", "label": "PROJECT 행", "count": 1}], "text": "PROJECT 행은 지울 수 없습니다"})
    return {"ok": not blocked, "target_count": len(targets), "blocked": blocked, "warnings": warnings}


# ---------------------------------------------------------------- 권한(PL의 맡긴 범위)


def _editor_scope(s: Session, p, user_seq: int, tasks: list[WbTask]) -> set[int] | None:
    """None = PM(제한 없음). 집합 = PL의 맡긴 범위(그 행과 하위 전부)의 task_seq. PM도 PL도 아니면 `Forbidden`."""
    member = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == p.pjt_seq, PjTeam.user_seq == user_seq)).first()
    roles = {name_of(s, r) for r in s.scalars(select(PjTeamRole.role_cd).where(PjTeamRole.team_seq == member.team_seq))} if member else set()
    if p.pm_user_seq == user_seq or "PM" in roles:
        return None
    if "PL" not in roles:
        raise Forbidden("작업을 편집할 수 있는 사람은 PM과 맡긴 범위가 있는 PL입니다.")
    ch = children_map(tasks)
    by_seq = {t.task_seq: t for t in tasks}
    scope: set[int] = set()
    stack = [by_seq[r] for r in s.scalars(select(PjPlScope.task_seq).where(PjPlScope.team_seq == member.team_seq)) if r in by_seq]
    while stack:
        t = stack.pop()
        if t.task_seq in scope:
            continue
        scope.add(t.task_seq)
        stack.extend(ch.get(t.task_seq, []))
    return scope


# ---------------------------------------------------------------- 저장


def _team_candidates(s: Session, pjt_seq: int) -> set[int]:
    """담당자 후보: 활성 멤버(참여 종료일이 없거나 오늘 이후) 중 역할이 `조회`뿐인 사람을 뺀 사람(02-05 규칙 3)."""
    day = today()
    out: set[int] = set()
    for m in s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.is_active.is_(True))):
        if m.join_to is not None and m.join_to < day:
            continue
        roles = {name_of(s, r) for r in s.scalars(select(PjTeamRole.role_cd).where(PjTeamRole.team_seq == m.team_seq))}
        if roles and roles <= {"조회"}:
            continue
        out.add(m.user_seq)
    return out


def _assign_text(s: Session, rows: list[tuple[int, int, bool]], names: dict[int, str]) -> str | None:
    if not rows:
        return None
    return ", ".join(f"{names.get(u, u)}({pct}%)" for u, pct, _m in sorted(rows, key=lambda r: (not r[2], r[0])))


def _check_refs(s: Session, pjt_seq: int, seq_order: list[_Node], errs: Errors) -> None:
    """호기·승인자·산출물 종류·담당 부서가 그 프로젝트의(또는 전역 기준값에 있는) 것인지 대조한다(권한 점검 6).
    **값이 바뀐 행만** 본다(예전부터 있던 값은 그대로 둔다): 호기는 05 `list_units`, 승인자는 02-06 `options.team`의 `can_approve`(활성 멤버 중 PM·PMO·PL·팀원),
    산출물 종류는 04 `dv_kind`, 부서는 01 `sy_dept`에 있어야 한다."""
    from .wbsview import deliv_kinds, team_options

    units = approvers = kinds = depts = None
    for n in seq_order:
        v, e = n.vals, n.existing
        for col, label in (("unit_seq", "호기"), ("approver_user_seq", "승인자"), ("deliv_kind_seq", "산출물 종류"), ("dept_seq", "담당 부서")):
            val = v.get(col)
            if val is None or (e is not None and val == getattr(e, col)):
                continue
            if col == "unit_seq":
                units = {u["unit_seq"] for u in mf_units(s, pjt_seq)} if units is None else units
                ok = val in units
            elif col == "approver_user_seq":
                approvers = {m["user_seq"] for m in team_options(s, pjt_seq) if m["can_approve"]} if approvers is None else approvers
                ok = val in approvers
            elif col == "deliv_kind_seq":
                kinds = set(deliv_kinds(s)) if kinds is None else kinds
                ok = val in kinds
            else:
                depts = set(s.scalars(select(SyDept.dept_seq))) if depts is None else depts
                ok = val in depts
            if not ok:
                errs.add("rows", n.idx, col, {"unit_seq": "이 프로젝트의 호기가 아닙니다.", "approver_user_seq": "승인자는 팀 구성의 활성 멤버(PM·PMO·PL·팀원)여야 합니다.",
                                              "deliv_kind_seq": "없는 산출물 종류입니다.", "dept_seq": "없는 부서입니다."}[col])


def save_tasks(s: Session, *, pjt_seq: int, rows: list[dict], deps: list[dict] | None, user_seq: int, session_id: str | None = None,
               base_date: date | None = None, path: str = "화면") -> dict:
    from . import schedule, snapshot, wbs
    from .lock import require_lock

    p = project_of(s, pjt_seq)
    if name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        raise Conflict("홀드·종료된 프로젝트는 편집할 수 없습니다.", code="project_closed")
    require_lock(s, pjt_seq=pjt_seq, user_seq=user_seq, session_id=session_id)
    tasks = load_tasks(s, pjt_seq)
    root = root_of(tasks)
    if root is None:
        raise Invalid("WBS에 PROJECT 행이 없습니다.")
    scope = _editor_scope(s, p, user_seq, tasks)
    by_key = {t.task_key: t for t in tasks}
    types = type_cds(s)
    type_name = {v: k for k, v in types.items()}
    stage_seqs = {x.stage_seq for x in s.scalars(select(WbStage).where(WbStage.use_yn.is_(True)))}
    stages = stage_names(s)
    max_depth = cfg_int(s, "PJ_WBS_MAX_DEPTH", 6)
    errs = Errors()

    # ---- 1) 행 읽기
    nodes: dict[str, _Node] = {}
    seq_order: list[_Node] = []
    for idx, row in enumerate(rows):
        key = row.get("task_key")
        if key:
            t = by_key.get(key)
            if t is None or t.parent_seq is None:
                errs.add("rows", idx, "task_key", "이 프로젝트에 없는 작업입니다." if t is None else "PROJECT 행은 행 목록에 넣지 않습니다.")
                continue
            nid = key
        else:
            t = None
            nid = row.get("ref") or f"new#{idx}"
        if nid in nodes:
            errs.add("rows", idx, "task_key", "같은 행이 두 번 있습니다.")
            continue
        n = _Node(nid, idx, row, t)
        nodes[nid] = n
        seq_order.append(n)
    errs.raise_if_any()
    parents_by_seq = {t.task_seq: t for t in tasks}

    for n in seq_order:
        row, t = n.row, n.existing
        if "parent" in row:
            n.parent_id = row["parent"] or None
        elif t is not None:
            pt = parents_by_seq.get(t.parent_seq)
            n.parent_id = pt.task_key if pt is not None and pt.parent_seq is not None else None
        if n.parent_id is not None and n.parent_id not in nodes:
            errs.add("rows", n.idx, "parent", "상위 작업이 행 목록에 없습니다(지워졌거나 잘못된 키).")
            n.parent_id = None
            continue
        v: dict[str, Any] = {}
        tcd = to_cd(s, "2004", row.get("task_type") or row.get("task_type_cd")) if ("task_type" in row or "task_type_cd" in row) else (
            t.task_type_cd if t else types["TASK"])
        v["task_type_cd"] = tcd
        v["task_flag_cd"] = (to_cd(s, "2005", row.get("task_flag") or row.get("task_flag_cd")) if ("task_flag" in row or "task_flag_cd" in row)
                             else (t.task_flag_cd if t else None))
        v["proc_cd"] = (to_cd(s, "2006", row.get("proc") or row.get("proc_cd")) if ("proc" in row or "proc_cd" in row) else (t.proc_cd if t else None))
        for k in ("task_name", "unit_seq", "dept_seq", "is_milestone", "approver_user_seq", "deliv_kind_seq", "memo", "guide_text", "stage_seq",
                  "plan_from", "plan_to", "plan_days"):
            cur = getattr(t, k) if t is not None else None
            val = row.get(k, cur) if k in row else cur
            if k in DATE_COLS:
                val = _date(val)
            elif k in ("unit_seq", "dept_seq", "approver_user_seq", "deliv_kind_seq", "stage_seq", "plan_days"):
                val = _int(val)
            elif k == "is_milestone":
                val = bool(val)
            elif k == "task_name":
                val = (val or "").strip() or None
            v[k] = val
        n.vals = v
        if "assignees" in row and row["assignees"] is not None:
            n.assignees = [{"user_seq": int(a["user_seq"]), "unit_pct": int(a.get("unit_pct") or 100), "is_main": bool(a.get("is_main"))}
                           for a in row["assignees"]]
    errs.raise_if_any()
    for n in seq_order:
        if n.parent_id:
            nodes[n.parent_id].children.append(n)

    # ---- 2) 계층·깊이
    def depth_of(n: _Node) -> int:
        d, seen, cur = 1, {n.id}, n
        while cur.parent_id:
            cur = nodes[cur.parent_id]
            if cur.id in seen:
                return 999
            seen.add(cur.id)
            d += 1
        return d

    for n in seq_order:
        v = n.vals
        tn = type_name.get(v["task_type_cd"])
        if tn is None or tn == "PROJECT":
            errs.add("rows", n.idx, "task_type", "작업유형은 STAGE·모듈·TASK 중 하나여야 합니다.")
            continue
        d = depth_of(n)
        if d == 999:
            errs.add("rows", n.idx, "parent", "상위 작업이 순환합니다.")
            continue
        if d > max_depth:
            errs.add("rows", n.idx, "parent", f"깊이는 {max_depth}단까지입니다.")
        par = nodes[n.parent_id] if n.parent_id else None
        ptn = type_name.get(par.vals["task_type_cd"]) if par else "PROJECT"
        if tn == "STAGE" and ptn != "PROJECT":
            errs.add("rows", n.idx, "parent", "STAGE는 PROJECT 바로 아래에만 둘 수 있습니다.")
        elif tn == "모듈" and ptn != "STAGE":
            errs.add("rows", n.idx, "parent", "모듈은 STAGE 아래에만 둘 수 있습니다.")
        elif tn == "TASK" and ptn not in ("STAGE", "모듈", "TASK"):
            errs.add("rows", n.idx, "parent", "TASK는 STAGE·모듈·TASK 아래에 둡니다.")
        if tn == "STAGE":
            if v.get("stage_seq") not in stage_seqs:
                errs.add("rows", n.idx, "stage_seq", "표준 STAGE를 골라야 합니다.")
            v["task_name"] = None
        elif not v["task_name"]:
            errs.add("rows", n.idx, "task_name", "작업명은 필수입니다.")
        if tn == "모듈" and v.get("unit_seq") is None:
            errs.add("rows", n.idx, "unit_seq", "모듈 작업에는 호기를 지정해야 합니다.")
    seen_stage: dict[int, _Node] = {}
    for n in seq_order:
        if type_name.get(n.vals["task_type_cd"]) == "STAGE" and n.vals.get("stage_seq") is not None:
            if n.vals["stage_seq"] in seen_stage:
                errs.add("rows", n.idx, "stage_seq", "같은 STAGE는 한 프로젝트에 한 번만 둘 수 있습니다.")
            seen_stage[n.vals["stage_seq"]] = n
    errs.raise_if_any()

    # ---- 3) 날짜·말단/요약
    for n in seq_order:
        v = n.vals
        if n.children:  # 요약 행: 일정 칸은 서버가 계산한다
            e = n.existing
            if e is not None and not ordered_has_children(e, tasks) and (e.act_from is not None or (e.done_rate or 0) > 0):
                errs.add("rows", n.idx, "parent", "실적이 있는 작업 아래에는 하위 작업을 넣을 수 없습니다.")
            v.update(is_milestone=False)
            continue
        if type_name[v["task_type_cd"]] != "TASK":
            v.update(plan_from=None, plan_to=None, plan_days=None, is_milestone=False)
            continue
        f, t_, d, ms = v["plan_from"], v["plan_to"], v["plan_days"], v["is_milestone"]
        row = n.row
        if ms:
            f = f or t_
            t_, d = f, 0
        else:
            if "plan_days" in row and "plan_to" not in row and f is not None and d is not None:
                t_ = add_days(f, d - 1)
            elif f is not None and t_ is not None:
                d = days_inclusive(f, t_)
            elif f is not None and d is not None:
                t_ = add_days(f, d - 1)
            elif t_ is not None and d is not None:
                f = add_days(t_, -(d - 1))
            if f is not None and t_ is not None and t_ < f:
                errs.add("rows", n.idx, "plan_to", "계획완료가 계획시작보다 앞섭니다.")
            if d is not None and d < 1:
                errs.add("rows", n.idx, "plan_days", "기간은 1일 이상이어야 합니다(마일스톤은 0).")
        v.update(plan_from=f, plan_to=t_, plan_days=d)
    errs.raise_if_any()

    # ---- 4) 담당·승인자
    cand = _team_candidates(s, pjt_seq)
    for n in seq_order:
        if n.assignees is None:
            continue
        if n.children:
            n.assignees = []
            continue
        mains = sum(1 for a in n.assignees if a["is_main"])
        if len({a["user_seq"] for a in n.assignees}) != len(n.assignees):
            errs.add("rows", n.idx, "assignees", "같은 사람을 두 번 배정할 수 없습니다.")
        if mains > 1:
            errs.add("rows", n.idx, "assignees", "대표는 한 명이어야 합니다.")
        for a in n.assignees:
            if not 1 <= a["unit_pct"] <= 100:
                errs.add("rows", n.idx, "assignees", "단위(%)는 1~100입니다.")
            if a["user_seq"] not in cand:
                errs.add("rows", n.idx, "assignees", "담당자는 팀 구성의 활성 멤버여야 합니다(역할이 조회뿐인 사람은 뺍니다).")
        if n.assignees and not mains:
            n.assignees[0]["is_main"] = True
    gate_flag = cd(s, "2005", "Key")
    for n in seq_order:
        if n.vals["task_flag_cd"] == gate_flag:
            n.vals["approver_user_seq"] = None  # 게이트 작업은 늘 승인자 없음(04 심사)
    _check_refs(s, pjt_seq, seq_order, errs)
    errs.raise_if_any()

    # ---- 5) 서있는 행 순서(깊이 우선)와 예상 ID
    def walk(parent_id: str | None) -> list[_Node]:
        out: list[_Node] = []
        for n in seq_order:
            if n.parent_id == parent_id:
                out.append(n)
                out.extend(walk(n.id))
        return out

    flat = walk(None)
    pred_id_of = {n.id: i + 2 for i, n in enumerate(flat)}  # PROJECT 행이 1

    # ---- 6) 선행관계
    new_deps: list[tuple[str, str, str, int]] | None = None
    if deps is not None:
        new_deps = []
        pairs: set[tuple[str, str]] = set()
        for i, d in enumerate(deps):
            a, b = d.get("pred"), d.get("succ")
            if a not in nodes or b not in nodes:
                errs.add("deps", i, "pred", "선행·후속 작업이 행 목록에 없습니다.")
                continue
            if a == b:
                errs.add("deps", i, "succ", "자기 자신을 선행으로 둘 수 없습니다.")
                continue
            typ = d.get("dep_type") or "FS"
            if typ != "FS":
                errs.add("deps", i, "dep_type", "1차에는 FS만 쓸 수 있습니다.")
                continue
            for who, nid in (("선행", a), ("후속", b)):
                nn = nodes[nid]
                if nn.children or type_name[nn.vals["task_type_cd"]] != "TASK":
                    errs.add("deps", i, "pred" if nid == a else "succ", f"{who} 작업은 말단 작업이어야 합니다(요약 행에는 선행을 걸지 않습니다).")
            if (a, b) in pairs:
                errs.add("deps", i, "succ", "같은 선행관계가 두 번 있습니다.")
                continue
            pairs.add((a, b))
            lag = _int(d.get("lag_days")) or 0
            if abs(lag) > 3650:
                errs.add("deps", i, "lag_days", "지연일수가 너무 큽니다.")
            new_deps.append((a, b, "FS", lag))
        errs.raise_if_any()
        graph: dict[int, list[tuple[int, int]]] = defaultdict(list)
        ids = {n.id: i for i, n in enumerate(flat)}
        for a, b, _t, lag in new_deps:
            graph[ids[b]].append((ids[a], lag))
        cyc = schedule.find_cycle(list(ids.values()), graph)
        if cyc:
            idnames = sorted(pred_id_of[flat[i].id] for i in cyc)
            raise Invalid(f"선행관계가 순환합니다: ID {', '.join(map(str, idnames))}", [], cycle_ids=idnames)

    # ---- 7) 삭제 대상과 점검
    kept = {n.id for n in seq_order if n.existing is not None}
    gone = [t for t in tasks if t.parent_seq is not None and t.task_key not in kept]
    targets = sorted(gone, key=lambda t: t.disp_id or 0)
    blocked, warns = _blocked(s, p, targets, stages)
    if blocked:
        raise Conflict("지울 수 없는 작업이 있습니다: " + "; ".join(f"ID {b['disp_id']} {b['task_name'] or ''} - {b['text']}" for b in blocked[:5]),
                       code="delete_blocked", blocked=blocked)

    # ---- 8) 권한
    if scope is not None:
        stage_t = types["STAGE"]
        if any(t.task_type_cd == stage_t for t in gone) or any(n.vals["task_type_cd"] == stage_t and n.is_new for n in seq_order):
            raise Forbidden("STAGE를 더하거나 지우는 것은 PM만 할 수 있습니다.")

        def in_scope(n: _Node) -> bool:
            if n.existing is not None:
                return n.existing.task_seq in scope
            return bool(n.parent_id) and in_scope(nodes[n.parent_id])

        for t in gone:
            if t.task_seq not in scope:
                raise Forbidden("맡긴 범위 밖의 작업은 지울 수 없습니다.")
        for n in seq_order:
            t = n.existing
            if t is None:
                if not in_scope(n):
                    raise Forbidden("맡긴 범위 안에만 새 작업을 넣을 수 있습니다.")
                if n.vals["approver_user_seq"] is not None:
                    raise Forbidden("승인자는 PM만 지정합니다.")
                continue
            if n.vals["approver_user_seq"] != t.approver_user_seq and n.vals["task_flag_cd"] != gate_flag:
                raise Forbidden("승인자는 PM만 고칠 수 있습니다.")
            if n.parent_id is None:
                parent_changed = t.parent_seq != root.task_seq
            else:
                pe = nodes[n.parent_id].existing
                parent_changed = pe is None or pe.task_seq != t.parent_seq
            changed = (parent_changed or any(n.vals[k] != getattr(t, k) for k, _ in TRACKED if k != "approver_user_seq")
                       or (n.assignees is not None and not _same_assign(s, n, t)))
            if changed and t.task_seq not in scope:
                raise Forbidden("맡긴 범위 밖의 작업은 고칠 수 없습니다.")
        if new_deps is not None:  # 선행관계 전체 교체도 범위를 본다: 더하거나 빼거나 바꾸는 선행의 후속 작업이 범위 밖이면 막는다(권한 점검 1)
            fs_cd = cd(s, "2007", "FS")
            key_of = {t.task_seq: t.task_key for t in tasks}
            old_set = {(key_of.get(d.pred_task_seq), key_of.get(d.succ_task_seq), d.dep_type_cd, d.lag_days or 0) for d in load_deps(s, pjt_seq)}
            new_set = {(a, b, fs_cd, lag) for a, b, _t, lag in new_deps}
            for pred_id, succ_id, _tp, _lag in old_set ^ new_set:
                sn = nodes.get(succ_id)
                if sn is None or pred_id not in nodes:  # 지워진 작업에 걸린 선행관계(지우는 권한은 위에서 이미 봤다)
                    continue
                if not in_scope(sn):
                    raise Forbidden("맡긴 범위 밖 작업의 선행관계는 고칠 수 없습니다.")
        for pid, group in _group_by_parent(seq_order).items():
            par = nodes[pid].existing if pid else None
            exist = [n for n in group if n.existing is not None and (n.existing.parent_seq == (par.task_seq if par else root.task_seq))]
            if [n.existing.task_seq for n in exist] != [t.task_seq for t in sorted((n.existing for n in exist), key=lambda t: (t.sort_no or 0, t.task_seq))]:
                if par is None or par.task_seq not in scope:
                    raise Forbidden("맡긴 범위 밖에서는 순서를 바꿀 수 없습니다.")

    # ================= 여기부터 쓴다 =================
    h = History(s, pjt_seq, user_seq, path)
    old_ids = {t.task_seq: t.disp_id for t in tasks}
    unit_order = {u["unit_seq"]: u.get("unit_order") for u in mf_units(s, pjt_seq)}
    names = user_name_map(s, [x for n in seq_order for x in ([n.vals["approver_user_seq"]] + [a["user_seq"] for a in (n.assignees or [])])]
                          + [t.approver_user_seq for t in tasks])
    dept_names = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept))}
    cur_assign: dict[int, list[WbTaskAssign]] = defaultdict(list)
    for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_([t.task_seq for t in tasks]))):
        cur_assign[a.task_seq].append(a)
    names.update(user_name_map(s, [a.user_seq for v in cur_assign.values() for a in v]))
    before_vals = {t.task_seq: {k: getattr(t, k) for k, _ in TRACKED} | {"stage_seq": t.stage_seq, "parent": t.parent_seq} for t in tasks}
    before_label = {t.task_seq: label_of(t, stages) for t in tasks}
    before_assign = {t.task_seq: _assign_text(s, [(a.user_seq, a.unit_pct, a.is_main) for a in cur_assign.get(t.task_seq, [])], names) for t in tasks}
    old_deps = load_deps(s, pjt_seq)

    def pred_txt(dlist: list[tuple[int, int]]) -> str | None:
        parts = [f"{i}{'+' if lag > 0 else ''}{lag if lag else ''}" for i, lag in sorted(dlist)]
        return ", ".join(parts) or None

    old_pred_by_succ: dict[int, list[tuple[int, int]]] = defaultdict(list)
    old_pred_keys: dict[int, set] = defaultdict(set)
    for d in old_deps:
        old_pred_by_succ[d.succ_task_seq].append((old_ids.get(d.pred_task_seq) or 0, d.lag_days or 0))
        old_pred_keys[d.succ_task_seq].add((d.pred_task_seq, d.lag_days or 0))

    # 지우기: 선행관계·배정·맡긴 범위, 깊은 행부터
    gone_seqs = [t.task_seq for t in targets]
    gone_keys = [t.task_key for t in targets]
    module_gone = [t.task_key for t in targets if t.task_type_cd == types["모듈"]]
    was_module = {t.task_key for t in tasks if t.task_type_cd == types["모듈"]}
    if gone_seqs:
        s.execute(delete(WbDep).where(WbDep.pjt_seq == pjt_seq, (WbDep.pred_task_seq.in_(gone_seqs)) | (WbDep.succ_task_seq.in_(gone_seqs))))
        s.execute(delete(WbTaskAssign).where(WbTaskAssign.task_seq.in_(gone_seqs)))
        s.execute(delete(PjPlScope).where(PjPlScope.task_seq.in_(gone_seqs)))
        for t in targets:
            h.add("작업", "행 삭제", before=title_of(t, stages), task=t, label=before_label[t.task_seq])
        for depth in sorted({t.depth or 0 for t in targets}, reverse=True):  # 상위 작업(자기 참조 외래 키)보다 하위 행을 먼저 지운다
            for t in (x for x in targets if (x.depth or 0) == depth):
                s.delete(t)
            s.flush()

    # 새 행 만들기 → 모든 행에 칸 쓰기
    added = 0
    for n in seq_order:
        if n.existing is None:
            n.task = WbTask(task_key=str(uuid.uuid4()), pjt_seq=pjt_seq, parent_seq=root.task_seq, sort_no=n.idx + 1, depth=1,
                            task_type_cd=n.vals["task_type_cd"], is_leaf=True)
            s.add(n.task)
            added += 1
    s.flush()
    for n in seq_order:
        t, v = n.task, n.vals
        t.task_type_cd, t.task_flag_cd, t.proc_cd = v["task_type_cd"], v["task_flag_cd"], v["proc_cd"]
        t.task_name, t.unit_seq, t.dept_seq, t.is_milestone = v["task_name"], v["unit_seq"], v["dept_seq"], v["is_milestone"]
        t.approver_user_seq, t.deliv_kind_seq, t.memo, t.guide_text = v["approver_user_seq"], v["deliv_kind_seq"], v["memo"], v["guide_text"]
        if type_name[v["task_type_cd"]] == "STAGE":
            t.stage_seq = v["stage_seq"]
        if not n.children and type_name[v["task_type_cd"]] == "TASK":
            t.plan_from, t.plan_to, t.plan_days = v["plan_from"], v["plan_to"], v["plan_days"]
            t.weight_days = v["plan_days"] if v["plan_days"] is not None else None
        if n.children and n.existing is not None and n.existing.is_leaf:
            t.plan_from = t.plan_to = t.plan_days = t.weight_days = None  # 말단이던 행이 요약이 된다. 값은 recalc_summary가 채운다
    s.flush()
    for n in seq_order:  # 부모·형제 순서
        n.task.parent_seq = nodes[n.parent_id].task.task_seq if n.parent_id else root.task_seq
    sib_count: dict[int | None, int] = defaultdict(int)
    for n in seq_order:
        sib_count[n.parent_id] += 1
        n.task.sort_no = sib_count[n.parent_id]
    s.flush()
    new_ids = {n.id: n.task for n in seq_order}

    # 배정
    for n in seq_order:
        if n.assignees is None and not (n.children and n.existing is not None):
            continue
        want = n.assignees if n.assignees is not None else []
        cur = {a.user_seq: a for a in cur_assign.get(n.task.task_seq, [])}
        if want or cur:
            s.execute(delete(WbTaskAssign).where(WbTaskAssign.task_seq == n.task.task_seq))
            for a in want:
                s.add(WbTaskAssign(task_seq=n.task.task_seq, user_seq=a["user_seq"], unit_pct=a["unit_pct"], is_main=a["is_main"]))
    s.flush()

    # 선행관계
    if new_deps is not None:
        s.execute(delete(WbDep).where(WbDep.pjt_seq == pjt_seq))
        fs = cd(s, "2007", "FS")
        for a, b, _t, lag in new_deps:
            s.add(WbDep(pred_task_seq=new_ids[a].task_seq, succ_task_seq=new_ids[b].task_seq, pjt_seq=pjt_seq, dep_type_cd=fs, lag_days=lag))
        s.flush()

    # 번호 다시 매기기 → 자동일정(7.4절) → 모듈 등록(05) → 요약 재계산
    wbs.renumber(s, pjt_seq)
    s.flush()
    all_tasks = load_tasks(s, pjt_seq)
    all_deps = load_deps(s, pjt_seq)
    plan_res = schedule.push_plan(s, all_tasks, all_deps, auto=bool(p.auto_schedule_yn))
    s.flush()
    by_seq_new = {t.task_seq: t for t in all_tasks}

    _register_modules(s, pjt_seq, seq_order, types, module_gone, was_module)
    wbs.recalc_summary(s, pjt_seq=pjt_seq)
    forecast = schedule.recalc_forecast(s, pjt_seq=pjt_seq, base_date=base_date)

    # 히스토리 `작업`
    after_assign_rows: dict[int, list[WbTaskAssign]] = defaultdict(list)
    for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_([n.task.task_seq for n in seq_order]))):
        after_assign_rows[a.task_seq].append(a)
    names.update(user_name_map(s, [a.user_seq for v in after_assign_rows.values() for a in v]))
    new_pred_by_succ: dict[int, list[tuple[int, int]]] = defaultdict(list)
    new_pred_keys: dict[int, set] = defaultdict(set)
    for d in all_deps:
        new_pred_by_succ[d.succ_task_seq].append((by_seq_new[d.pred_task_seq].disp_id or 0, d.lag_days or 0))
        new_pred_keys[d.succ_task_seq].add((d.pred_task_seq, d.lag_days or 0))

    def show(col: str, v):
        if v is None:
            return None
        if col in ("task_type_cd", "task_flag_cd", "proc_cd"):
            return name_of(s, v)
        if col == "unit_seq":
            return f"{unit_order.get(v) or v}호기"
        if col == "dept_seq":
            return dept_names.get(v, v)
        if col == "approver_user_seq":
            return names.get(v) or v
        if col == "is_milestone":
            return "예" if v else "아니오"
        return v

    updated = 0
    for n in seq_order:
        t = n.task
        label = label_of(t, stages)
        if n.is_new:
            h.add("작업", "행 추가", after=title_of(t, stages), task=t, label=label)
            new_a = _assign_text(s, [(a.user_seq, a.unit_pct, a.is_main) for a in after_assign_rows.get(t.task_seq, [])], names)
            if new_a:
                h.add("작업", "담당자", after=new_a, task=t, label=label)
            continue
        old = before_vals[t.task_seq]
        changed = False
        summary = bool(n.children)
        for col, item in TRACKED:
            if summary and col in ("plan_from", "plan_to", "plan_days", "is_milestone"):
                continue
            a_, b_ = old[col], getattr(t, col)
            if a_ != b_:
                h.add("작업", item, before=show(col, a_), after=show(col, b_), task=t, label=label)
                changed = True
        if type_name[t.task_type_cd] == "STAGE" and old["stage_seq"] != t.stage_seq:
            h.add("작업", "STAGE", before=stages.get(old["stage_seq"]), after=stages.get(t.stage_seq), task=t, label=label)
            changed = True
        if old["parent"] != t.parent_seq:
            h.add("작업", "상위 작업", before=(before_label.get(old["parent"]) or ""), after=label_of(by_seq_new[t.parent_seq], stages), task=t, label=label)
            changed = True
        if old_pred_keys.get(t.task_seq, set()) != new_pred_keys.get(t.task_seq, set()):
            h.add("작업", "선행작업", before=pred_txt(old_pred_by_succ.get(t.task_seq, [])), after=pred_txt(new_pred_by_succ.get(t.task_seq, [])),
                  task=t, label=label)
            changed = True
        new_a = _assign_text(s, [(a.user_seq, a.unit_pct, a.is_main) for a in after_assign_rows.get(t.task_seq, [])], names)
        if before_assign.get(t.task_seq) != new_a:
            h.add("작업", "담당자", before=before_assign.get(t.task_seq), after=new_a, task=t, label=label)
            changed = True
        updated += 1 if changed else 0

    snap_seq = snapshot.make_snapshot(s, pjt_seq=pjt_seq, trigger="편집 저장", user_seq=user_seq)
    h.attach_snapshot(snap_seq)
    s.flush()

    gate = gr_gate_sync(s, pjt_seq)
    rejudge = wk_rejudge(s, pjt_seq)
    if gone_keys:
        _on_tasks_deleted(s, gone_keys)

    # 경고
    warnings = list(warns)
    keymap = {t.task_seq: t.task_key for t in all_tasks}
    for v in plan_res["violations"]:
        warnings.append({"code": "SCHEDULE_VIOLATION", "succ_key": keymap[v["succ_seq"]], "pred_key": keymap[v["pred_seq"]],
                         "message": f"선행작업의 일정을 어겼습니다(ID {by_seq_new[v['succ_seq']].disp_id})."})
    warnings += ship_late_warnings(s, pjt_seq, all_tasks)
    warnings += [{"code": "GATE", "message": w} for w in (gate.get("warnings") or [])]
    return {"ok": True, "pjt_seq": pjt_seq, "added": added, "updated": updated, "deleted": len(gone_seqs), "task_count": len(all_tasks) - 1,
            "id_map": {n.id: n.task.task_key for n in seq_order if n.is_new}, "batch_no": h.batch_no, "snap_seq": snap_seq, "warnings": warnings,
            "schedule": {"moved": [keymap[x] for x in plan_res["moved"]],
                         "violations": [{"succ_key": keymap[v["succ_seq"]], "pred_key": keymap[v["pred_seq"]], "need": v["need"]}
                                        for v in plan_res["violations"]]},
            "forecast": forecast, "gate": gate, "rejudge": rejudge}


# ---------------------------------------------------------------- 도우미


def ordered_has_children(t: WbTask, tasks: list[WbTask]) -> bool:
    return any(x.parent_seq == t.task_seq for x in tasks)


def _group_by_parent(nodes: list[_Node]) -> dict[str | None, list[_Node]]:
    g: dict[str | None, list[_Node]] = defaultdict(list)
    for n in nodes:
        g[n.parent_id].append(n)
    return g


def _same_assign(s: Session, n: _Node, t: WbTask) -> bool:
    cur = sorted((a.user_seq, a.unit_pct, a.is_main) for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t.task_seq)))
    return cur == sorted((a["user_seq"], a["unit_pct"], a["is_main"]) for a in (n.assignees or []))


def _register_modules(s: Session, pjt_seq: int, seq_order: list[_Node], types: dict[str, str], module_gone: list[str],
                      was_module: set[str]) -> None:
    """모듈 행: 새로 만들었거나 호기·이름이 바뀌었으면 05 `register_module`, 지웠거나 다른 유형으로 바뀌었으면 `release_module`(7.1절)."""
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return
    for key in module_gone:
        mf.release_module(s, task_key=key)
    for n in seq_order:
        if n.task.task_key in was_module and n.task.task_type_cd != types["모듈"]:
            mf.release_module(s, task_key=n.task.task_key)
    for n in sorted((x for x in seq_order if x.task.task_type_cd == types["모듈"]), key=lambda x: x.task.disp_id or 0):
        t = n.task
        res = mf.register_module(s, pjt_seq=pjt_seq, task_seq=t.task_seq, task_key=t.task_key, unit_seq=t.unit_seq, task_name=t.task_name)
        if isinstance(res, dict) and not res.get("ok", True):
            raise Invalid(res.get("message") or "모듈 작업에는 호기를 지정해야 합니다.")


def _on_tasks_deleted(s: Session, keys: list[str]) -> None:
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return
    mf.on_tasks_deleted(s, task_keys=keys)


def ship_late_warnings(s: Session, pjt_seq: int, tasks: list[WbTask]) -> list[dict]:
    """7.4절 마지막 줄: 출하 마일스톤이 그 호기의 납품예정일을 넘게 밀리면 경고한다(막지 않는다)."""
    due = unit_due_dates(s, pjt_seq)
    ship = cd(s, "2006", "출하")
    out = []
    for t in tasks:
        if t.is_milestone and t.proc_cd == ship and t.unit_seq is not None and t.plan_to and due.get(t.unit_seq) and t.plan_to > due[t.unit_seq]:
            late = (t.plan_to - due[t.unit_seq]).days
            out.append({"code": "SHIP_LATE", "unit_seq": t.unit_seq, "task_key": t.task_key, "late_days": late,
                        "message": f"출하 마일스톤이 납품예정일보다 {late}일 늦습니다(ID {t.disp_id})."})
    return out
