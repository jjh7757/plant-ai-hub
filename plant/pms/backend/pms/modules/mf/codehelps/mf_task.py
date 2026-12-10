"""코드도움 `mf_task`(NCR 작업 연결 창, 설계서 05 5.4절 규칙 ④). 그 프로젝트의 말단 작업을 고른다. 칸: `mf_task_seq`, `mf_task_cd`(작업순서), `mf_task_nm`(작업명).

`ctx`: `pjt_seq`(필수), `unit_seq`(선택), `all`(참이면 후보를 좁히지 않는다). 기본 후보는 같은 호기의 작업 종류 `용접`·`검사` 작업이다(호기를 안 주면 모든 호기).
검색어는 작업순서·작업명에 건다. 보이는 프로젝트만.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ...sy.access import can, visible_projects
from ..common import TaskIndex


@codehelp("mf_task", columns=[("mf_task_cd", "작업순서"), ("mf_task_nm", "작업명"), ("proc_name", "작업 종류"), ("erp_unit_no", "호기")], value="mf_task_seq")
def mf_task_help(h: HelpRequest) -> list[dict]:
    from ..models import MfUnit

    s = h.session
    if not h.ctx.get("pjt_seq"):
        return []
    pjt = int(h.ctx["pjt_seq"])
    if pjt not in set(s.scalars(visible_projects(s, h.user.user_seq))) or not can(s, h.user.user_seq, pjt, "MF_VIEW"):  # 권한 점검 7: 동작 권한까지
        return []
    idx = TaskIndex(s, [pjt])
    leaves = [t for t in idx.rows if t.task_seq not in idx.children and t.parent_seq is not None and t.task_name]
    if not h.ctx.get("all") and not h.q:
        want = {code("2006", n, session=s) for n in ("용접", "검사")}
        leaves = [t for t in leaves if t.proc_cd in want]
        if h.ctx.get("unit_seq"):
            leaves = [t for t in leaves if t.unit_seq == int(h.ctx["unit_seq"])]
    if h.q:
        leaves = [t for t in leaves if h.q in (t.task_name or "") or h.q in str(t.disp_id or "")]
    units = {u.unit_seq: u.erp_unit_no for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == pjt))}
    leaves.sort(key=lambda t: (t.disp_id if t.disp_id is not None else 10**9, t.task_seq))
    return [{"mf_task_seq": t.task_seq, "mf_task_cd": str(t.disp_id) if t.disp_id is not None else "", "mf_task_nm": t.task_name,
             "proc_name": code_name(t.proc_cd, session=s) if t.proc_cd else None, "erp_unit_no": units.get(t.unit_seq)} for t in leaves[: h.limit]]
