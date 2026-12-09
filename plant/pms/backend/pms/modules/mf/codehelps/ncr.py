"""코드도움 `ncr`(05-14의 NCR 선택, 설계서 05 5.14절). 03의 Over-run 등록·Catch-Up 창이 `wk_overrun_ref`(구분 `NCR`, 번호 = `ncr_seq`)에 담을 NCR을 고른다.

`ctx`: `pjt_seq`(필수), `task_key`(선택), `scope`(`task` 이 작업 · `module` 같은 모듈 · `unit` 같은 호기 · `project` 프로젝트 전체. 작업이 있으면 기본 `task`, 없으면 `project`),
`open_only`(기본 참). 칸: `ncr_seq`, `ncr_cd`(부적합번호), `ncr_nm`(표시 문구 `NCR-2027-0031 비파괴검사(RT) 불합격 보수`), 열 `task_label`·`erp_unit_no`·`proc_name`·`insp_judge`·`disp_kind`·`status`·`age_days`.
보이는 행은 8.2절과 같다(`visible_projects` + 그 프로젝트의 `IS_VIEW`). 저장하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...sy.access import can, visible_projects
from .. import ncr as ncr_mod
from ..common import TaskIndex
from ..models import MfNcr

lookups.register_lookup("ncr", MfNcr, "ncr_seq", "ncr_no", "content")


def ref_label(r: dict) -> str:
    """`wk_overrun_ref.ref_label`에 들어갈 표시 문구."""
    return " ".join(x for x in (r.get("ncr_no"), r.get("proc_name"), r.get("insp_judge"), r.get("disp_kind")) if x)


def scoped_rows(s, user_seq: int, ctx: dict, q: str = "") -> list[dict]:
    from ...sy.access import visible_projects as vp

    if not ctx.get("pjt_seq"):
        return []
    pjt = int(ctx["pjt_seq"])
    if pjt not in set(s.scalars(vp(s, user_seq))) or not can(s, user_seq, pjt, "IS_VIEW"):
        return []
    open_only = ctx.get("open_only", True) not in (False, "0", 0, "false")
    ncrs = ncr_mod.select_ncrs(s, pjt_seq=pjt, status="open" if open_only else "all")
    task_key = ctx.get("task_key")
    scope = ctx.get("scope") or ("task" if task_key else "project")
    if task_key and scope != "project":
        idx = TaskIndex(s, [pjt])
        t = idx.get(task_key)
        if t is not None:
            mod = idx.module_of(t)
            if scope == "task":
                ncrs = [n for n in ncrs if n.task_key == task_key]
            elif scope == "module":
                ncrs = [n for n in ncrs if mod is not None and n.module_seq == mod.module_seq]
            elif scope == "unit":
                ncrs = [n for n in ncrs if t.unit_seq is not None and n.unit_seq == t.unit_seq]
    rows = ncr_mod.build_rows(s, ncrs)
    if q:
        rows = [r for r in rows if q in (r["ncr_no"] or "") or q in (r["content"] or "")]
    for r in rows:
        r["ncr_cd"], r["ncr_nm"] = r["ncr_no"], ref_label(r)
    return rows


@codehelp("ncr", columns=[("ncr_cd", "부적합번호"), ("task_label", "작업"), ("erp_unit_no", "호기"), ("proc_name", "공정"), ("insp_judge", "판정"),
                          ("disp_kind", "처리유형"), ("status", "상태"), ("age_days", "경과일수")], value="ncr_seq")
def ncr_help(h: HelpRequest) -> list[dict]:
    return scoped_rows(h.session, h.user.user_seq, h.ctx, h.q)[: h.limit]
