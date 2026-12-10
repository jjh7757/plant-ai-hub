"""통합 검색(01-19)의 `이슈` 종류 제공 처리 (설계서 04 9.2절 `@search_provider('ISSUE')`).

제목 일부나 ID(`I-001`, `i1`)로 찾는다. 볼 수 있는 프로젝트의 이슈만(`visible_projects`, 8.2절) 최대 `limit`건, 결과마다 04-09 링크.
`screens/s0407.py`가 이 파일을 불러와 등록한다(autodiscover가 `screens/`만 훑기 때문이다). 산출물 검색은 산출물 쪽 일이다.
"""

from __future__ import annotations

import re

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ..sy.access import can, visible_projects
from ..sy.search import search_provider
from . import qutil as q
from .models import IsIssue

_LABEL = re.compile(r"^[Ii]-?0*(\d+)$")


@search_provider("이슈")
def search_issues(s: Session, user_seq: int, text: str, limit: int) -> list[dict]:
    cond = [IsIssue.title.contains(text)]
    m = _LABEL.match(text.strip())
    if m:
        cond.append(IsIssue.issue_no == int(m.group(1)))
    visible = visible_projects(s, user_seq)
    # 권한 점검 3: 보이는 프로젝트라도 그 프로젝트의 `IS_VIEW`가 없으면(협력업체 등, 8.3절) 이슈 제목을 내주지 않는다. 프로젝트 수만큼만 판정한다
    cand = list(s.scalars(select(IsIssue.pjt_seq).where(IsIssue.pjt_seq.in_(visible), or_(*cond)).distinct()))
    allowed = [p for p in cand if can(s, user_seq, p, "IS_VIEW")]
    if not allowed:
        return []
    rows = s.scalars(select(IsIssue).where(IsIssue.pjt_seq.in_(allowed), or_(*cond))
                     .order_by(IsIssue.issue_seq.desc()).limit(limit)).all()
    return [{"title": f"{q.issue_label(i.issue_no)} {i.title}", "pjt_seq": i.pjt_seq, "status": code_name(i.status_cd, session=s),
             "modified_at": i.updated_at or i.created_at, "link": {"program_id": "04-09", "key": {"issue_seq": i.issue_seq}}} for i in rows]
