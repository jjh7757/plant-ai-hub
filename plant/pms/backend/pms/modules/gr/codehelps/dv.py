"""산출물 화면(04-13~04-18)의 코드도움 셋: `dv_kind`(산출물 종류), `dv_task`(프로젝트의 작업), `dv_stage`(표준 STAGE).

- `dv_kind`: 칸 `kind_seq` → `kind_cd`·`kind_nm`(둘 다 종류 이름). **사용 중인 종류만** 낸다(5.16절: 해제된 종류는 새 등록·작업 지정 목록에 나오지 않는다).
  `ctx.stage_seq`가 있으면 그 STAGE가 권장인 종류와 모든 STAGE 종류만 낸다.
- `dv_task`: 칸 `task_seq` → `task_cd`(작업순서)·`task_nm`(작업명). `ctx.pjt_seq`가 필수이고 볼 수 있는 프로젝트만. STAGE·PROJECT 행은 빼고 이름이 있는 작업만.
- `dv_stage`: 칸 `stage_seq` → `stage_cd`(순서)·`stage_nm`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...pj.models import WbStage, WbTask
from ...sy.access import visible_projects
from ..models import DvKind

lookups.register_lookup("dv_kind", DvKind, "kind_seq", "kind_name", "kind_name")
lookups.register_lookup("dv_task", WbTask, "task_seq", "disp_id", "task_name")
lookups.register_lookup("dv_stage", WbStage, "stage_seq", "stage_order", "stage_name")


@codehelp("dv_kind", columns=[("kind_cd", "산출물 종류"), ("stage_nm", "권장 STAGE")], value="kind_seq")
def dv_kind_help(h: HelpRequest) -> list[dict]:
    s = h.session
    stages = {w.stage_seq: w.stage_name for w in s.scalars(select(WbStage))}
    q = select(DvKind).where(DvKind.is_used == True).order_by(DvKind.sort_no, DvKind.kind_seq)  # noqa: E712
    if h.q:
        q = q.where(DvKind.kind_name.contains(h.q))
    rows = list(s.scalars(q))
    if h.ctx.get("stage_seq"):
        want = int(h.ctx["stage_seq"])
        rows = [k for k in rows if k.stage_seq in (None, want)]
    return [{"kind_seq": k.kind_seq, "kind_cd": k.kind_name, "kind_nm": k.kind_name, "stage_nm": stages.get(k.stage_seq) or "(모든 STAGE)"}
            for k in rows[: h.limit]]


@codehelp("dv_task", columns=[("task_cd", "작업순서"), ("task_nm", "작업명")], value="task_seq")
def dv_task_help(h: HelpRequest) -> list[dict]:
    s = h.session
    if not h.ctx.get("pjt_seq"):
        return []
    pjt = int(h.ctx["pjt_seq"])
    if pjt not in set(s.scalars(visible_projects(s, h.user.user_seq))):
        return []
    q = select(WbTask).where(WbTask.pjt_seq == pjt, WbTask.task_type_cd != code("2004", "PROJECT", session=s), WbTask.task_name.is_not(None))
    from ..deliv import Viewer

    v = Viewer(s, h.user.user_seq)
    if v.partner_only(pjt):  # 권한 점검 7: 협력업체는 자기 담당 작업만 후보로 본다(산출물 등록은 담당 작업만, 04 8.3절)
        q = q.where(WbTask.task_seq.in_(v.assigned or {-1}))
    if h.q:
        q = q.where(WbTask.task_name.contains(h.q))
    tasks = sorted(s.scalars(q), key=lambda t: (t.disp_id if t.disp_id is not None else 10**9, t.task_seq))
    return [{"task_seq": t.task_seq, "task_cd": str(t.disp_id) if t.disp_id is not None else "", "task_nm": t.task_name} for t in tasks[: h.limit]]


@codehelp("dv_stage", columns=[("stage_cd", "순서"), ("stage_nm", "STAGE")], value="stage_seq")
def dv_stage_help(h: HelpRequest) -> list[dict]:
    q = select(WbStage).order_by(WbStage.stage_order, WbStage.stage_seq)
    if h.q:
        q = q.where(WbStage.stage_name.contains(h.q))
    return [{"stage_seq": w.stage_seq, "stage_cd": str(w.stage_order), "stage_nm": w.stage_name} for w in h.session.scalars(q.limit(h.limit))]
