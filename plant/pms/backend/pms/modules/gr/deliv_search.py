"""통합 검색(01-19)의 `산출물` 종류 제공 처리 (설계서 04 9.2절 `@search_provider('DELIV')`).

제목이나 산출물 종류 이름 일부로 찾는다. 볼 수 있는 프로젝트의 지우지 않은 산출물만 최대 `limit`건, 결과마다 04-15 링크(8.2절).
**통제기술 산출물은 열람 지정자·등록자·PM에게만** 나온다. `screens/s0413.py`가 이 파일을 불러와 등록한다(autodiscover가 `screens/`만 훑는다).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..sy.access import visible_projects
from ..sy.search import search_provider
from .deliv import Viewer
from .models import DvDoc, DvKind


@search_provider("산출물")
def search_deliverables(s: Session, user_seq: int, text: str, limit: int) -> list[dict]:
    kind_ids = list(s.scalars(select(DvKind.kind_seq).where(DvKind.kind_name.contains(text))))
    cond = DvDoc.title.contains(text)
    if kind_ids:
        cond = cond | DvDoc.kind_seq.in_(kind_ids)
    docs = s.scalars(select(DvDoc).where(DvDoc.is_deleted == False, DvDoc.pjt_seq.in_(visible_projects(s, user_seq)), cond)  # noqa: E712
                     .order_by(DvDoc.doc_seq.desc()).limit(limit * 5)).all()
    v = Viewer(s, user_seq)
    kinds = {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind))}
    out = []
    for d in docs:
        if v.controlled_blocked(d):
            continue
        if v.partner_only(d.pjt_seq) and d.task_seq not in v.assigned:  # 권한 점검 3: 협력업체는 자기 담당 작업의 글만(8.2절, 04-14 자물쇠 규칙)
            continue
        stamps = [x for x in (d.last_ver_at, d.updated_at, d.created_at) if x is not None]
        out.append({"title": d.title, "pjt_seq": d.pjt_seq, "status": kinds.get(d.kind_seq), "modified_at": max(stamps) if stamps else None,
                    "link": {"program_id": "04-15", "key": {"doc_seq": d.doc_seq}}})
        if len(out) >= limit:
            break
    return out
