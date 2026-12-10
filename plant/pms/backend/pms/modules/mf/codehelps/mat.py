"""코드도움 `mat`(05-14의 조달 선택, 설계서 05 5.14절). 03의 Over-run 등록·Catch-Up Plan 창이 `wk_overrun_ref`(구분 `조달`, 번호 = `mat_seq`)에 담을 자재를 고른다.

`ctx`는 `ncr`과 같다: `pjt_seq`(필수), `task_key`(선택), `scope`(`task` 이 작업 · `module` 같은 모듈 · `unit` 같은 호기 · `project` 프로젝트 전체. 작업이 있으면 기본 `task`, 없으면 `project`),
`alert_only`(기본 참: 경고·주의만). 칸 `mat_seq`, `mat_cd`(품번), `mat_nm`(품명), `ref_label`(표시 문구 `고압 헤더 가공품 납품예정 01-22`), 열 5.14절(품명(품번) · 호기 · 진행 단계 ·
최초/현재 납품예정일 · 지연 일수(ERP) · 제작 영향 일수 · 경고 · 최근 발주번호). `작업`·`모듈`·`호기` 범위는 그 작업을 조달 작업이나 소요 작업으로 가진 자재, 같은 모듈 아래 작업을 가진 자재,
같은 호기의 자재다. 보이는 행은 8.2절과 같다(`visible_projects` + 그 프로젝트의 `MF_VIEW`). 저장하지 않는다.
"""

from __future__ import annotations

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...sy.access import can, visible_projects
from .. import mat as mat_mod
from ..common import TaskIndex
from ..models import MfMat

lookups.register_lookup("mat", MfMat, "mat_seq", "item_no", "item_name")


def ref_label(r: dict) -> str:
    """`wk_overrun_ref.ref_label`에 들어갈 표시 문구: `{품명} 납품예정 {MM-DD}`(현재 납품예정일이 없으면 품명만)."""
    d = r.get("cur_due_date")
    return f"{r.get('item_name') or r.get('item_no') or ''} 납품예정 {d:%m-%d}".strip() if d else str(r.get("item_name") or r.get("item_no") or "")


def scoped_rows(s, user_seq: int, ctx: dict, q: str = "") -> list[dict]:
    if not ctx.get("pjt_seq"):
        return []
    pjt = int(ctx["pjt_seq"])
    if pjt not in set(s.scalars(visible_projects(s, user_seq))) or not can(s, user_seq, pjt, "MF_VIEW"):
        return []
    alert_only = ctx.get("alert_only", True) not in (False, "0", 0, "false")
    rows = mat_mod.mat_rows(s, mat_mod.select_mats(s, pjt_seqs=[pjt]))
    if alert_only:
        rows = [r for r in rows if r["alert_level"] in (1, 2)]
    task_key = ctx.get("task_key")
    scope = ctx.get("scope") or ("task" if task_key else "project")
    if task_key and scope != "project":
        idx = TaskIndex(s, [pjt])
        t = idx.get(task_key)
        if t is not None:
            mod = idx.module_of(t)
            if scope == "task":
                rows = [r for r in rows if task_key in (r["proc_task_key"], r["use_task_key"])]
            elif scope == "module":
                def in_module(r: dict) -> bool:
                    for k in (r["proc_task_key"], r["use_task_key"]):
                        x = idx.get(k)
                        if x is not None and mod is not None and (m2 := idx.module_of(x)) is not None and m2.module_seq == mod.module_seq:
                            return True
                    return False

                rows = [r for r in rows if in_module(r)]
            elif scope == "unit":
                rows = [r for r in rows if t.unit_seq is not None and r["unit_seq"] == t.unit_seq]
    if q:
        rows = [r for r in rows if q in (r["item_no"] or "") or q in (r["item_name"] or "")]
    for r in rows:
        r["mat_cd"], r["mat_nm"], r["ref_label"] = r["item_no"], r["item_name"], ref_label(r)
    return rows


@codehelp("mat", columns=[("mat_nm", "품명"), ("mat_cd", "품번"), ("erp_unit_no", "호기"), ("stage", "진행 단계"), ("orig_due_date", "최초 납품예정일"),
                          ("cur_due_date", "현재 납품예정일"), ("erp_delay_days", "지연 일수(ERP)"), ("impact_days", "제작 영향 일수"), ("alert_kind", "경고"),
                          ("last_po_no", "최근 발주번호")], value="mat_seq")
def mat_help(h: HelpRequest) -> list[dict]:
    return scoped_rows(h.session, h.user.user_seq, h.ctx, h.q)[: h.limit]
