"""통합 검색 제공 처리 `@search_provider('프로젝트')`·`@search_provider('작업')` (02 9.2절, 01 5.19절).

프로젝트명·번호, 작업명으로 최대 20건. **볼 수 있는 프로젝트만** 낸다(`visible_projects`. 01도 결과를 한 번 더 거른다).
이 파일은 `screens/s0201.py`가 불러와서 등록된다(`autodiscover`는 `screens/` 같은 폴더만 훑는다).
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ..sy.access import visible_projects
from ..sy.search import search_provider
from .models import PjProject, WbStage, WbTask


@search_provider("프로젝트")
def search_projects(s: Session, user_seq: int, q: str, limit: int) -> list[dict]:
    rows = s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(visible_projects(s, user_seq)),
                                             or_(PjProject.pjt_name.contains(q), PjProject.erp_pjt_no.contains(q)))
                     .order_by(PjProject.erp_pjt_no).limit(limit))
    return [{"title": p.pjt_name, "pjt_seq": p.pjt_seq, "status": code_name(p.status_cd, session=s), "modified_at": p.updated_at,
             "link": {"program_id": "02-03", "cond": {"pjt_seq": p.pjt_seq}}} for p in rows]


@search_provider("작업")
def search_tasks(s: Session, user_seq: int, q: str, limit: int) -> list[dict]:
    """작업명(STAGE 행은 표준 STAGE 이름)으로 찾는다. PROJECT 행은 프로젝트 검색이 맡으므로 뺀다."""
    from plant_common.codes import code

    project_type = code("2004", "PROJECT", session=s)
    rows = s.execute(select(WbTask, WbStage.stage_name).outerjoin(WbStage, WbStage.stage_seq == WbTask.stage_seq)
                     .where(WbTask.pjt_seq.in_(visible_projects(s, user_seq)), WbTask.task_type_cd != project_type,
                            or_(WbTask.task_name.contains(q), WbStage.stage_name.contains(q)))
                     .order_by(WbTask.pjt_seq, WbTask.disp_id).limit(limit)).all()
    return [{"title": t.task_name or stage_name, "pjt_seq": t.pjt_seq, "status": code_name(t.status_cd, session=s), "modified_at": t.updated_at,
             "task_seq": t.task_seq, "link": {"program_id": "02-06", "cond": {"pjt_seq": t.pjt_seq}}} for t, stage_name in rows]
