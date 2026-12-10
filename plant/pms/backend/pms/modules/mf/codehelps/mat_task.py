"""코드도움 `mat_proc_task`(조달 작업)·`mat_use_task`(소요 작업): 05-07 `작업 연결` 창과 05-08 `작업 연결` 탭이 쓴다(설계서 05 5.7절 규칙 ④, 7.4절 표).

- 조달 작업: 조달 STAGE 아래 작업. 기본 후보는 작업 종류 `구매`(호기를 주면 같은 호기). 소요 작업: 제작 STAGE 아래 작업, 기본 후보는 호기를 준 경우 같은 호기의 말단 작업.
- `ctx`: `pjt_seq`(필수), `unit_seq`(선택), `all`(참이면 후보를 좁히지 않는다). 검색어를 주면 작업순서·작업명에 걸고 STAGE 안의 모든 말단 작업에서 찾는다.
- 칸: `mat_proc_task_seq`·`_cd`(작업순서)·`_nm`(작업명), `mat_use_task_seq`·`_cd`·`_nm`, 열 `proc_name`(작업 종류)·`erp_unit_no`·`plan_text`. 보이는 프로젝트만.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ...sy.access import can, visible_projects
from ..common import TaskIndex


def _rows(h: HelpRequest, kind: str, stage_name: str) -> list[dict]:
    from ...pj.models import WbStage
    from ..models import MfUnit

    s = h.session
    if not h.ctx.get("pjt_seq"):
        return []
    pjt = int(h.ctx["pjt_seq"])
    if pjt not in set(s.scalars(visible_projects(s, h.user.user_seq))) or not can(s, h.user.user_seq, pjt, "MF_VIEW"):  # 권한 점검 7: 동작 권한까지
        return []
    stage = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == stage_name))
    idx = TaskIndex(s, [pjt])
    leaves = [t for t in idx.rows if t.task_seq not in idx.children and t.parent_seq is not None and t.task_name and stage is not None and idx.stage_of(t) == stage]
    if h.q:
        leaves = [t for t in leaves if h.q in (t.task_name or "") or h.q in str(t.disp_id or "")]
    elif not h.ctx.get("all"):
        if kind == "proc":
            buy = code("2006", "구매", session=s)
            leaves = [t for t in leaves if t.proc_cd == buy]
        if h.ctx.get("unit_seq"):
            leaves = [t for t in leaves if t.unit_seq == int(h.ctx["unit_seq"])]
    units = {u.unit_seq: u.erp_unit_no for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == pjt))}
    leaves.sort(key=lambda t: (t.disp_id if t.disp_id is not None else 10**9, t.task_seq))
    pre = f"mat_{kind}_task"
    return [{f"{pre}_seq": t.task_seq, f"{pre}_cd": str(t.disp_id) if t.disp_id is not None else "", f"{pre}_nm": t.task_name,
             "proc_name": code_name(t.proc_cd, session=s) if t.proc_cd else None, "erp_unit_no": units.get(t.unit_seq),
             "plan_text": (f"{t.plan_from:%m-%d} ~ {t.plan_to:%m-%d}" if t.plan_from and t.plan_to else "")} for t in leaves[: h.limit]]


_COLS = [("{p}_cd", "작업순서"), ("{p}_nm", "작업명"), ("proc_name", "작업 종류"), ("erp_unit_no", "호기"), ("plan_text", "계획")]


@codehelp("mat_proc_task", columns=[(c.format(p="mat_proc_task"), n) for c, n in _COLS], value="mat_proc_task_seq")
def proc_task_help(h: HelpRequest) -> list[dict]:
    return _rows(h, "proc", "조달")


@codehelp("mat_use_task", columns=[(c.format(p="mat_use_task"), n) for c, n in _COLS], value="mat_use_task_seq")
def use_task_help(h: HelpRequest) -> list[dict]:
    return _rows(h, "use", "제작")
