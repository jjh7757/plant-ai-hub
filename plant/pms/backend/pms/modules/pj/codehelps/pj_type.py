"""코드도움 `pj_type`(프로젝트유형) — 프로젝트 센터(02-01)의 조회조건 `프로젝트유형`. 칸: `type_seq`, `type_cd`(ERP 유형 코드), `type_nm`.

사용 중지된 유형도 조회조건에는 낸다(그 유형의 프로젝트가 이미 있을 수 있다). 이름·ERP 코드 일부로 찾는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ..models import PjType

lookups.register_lookup("pj_type", PjType, "type_seq", "erp_type_cd", "type_name")


@codehelp("pj_type", columns=[("type_nm", "프로젝트유형"), ("type_cd", "ERP 유형 코드")], value="type_seq")
def pj_type_help(h: HelpRequest) -> list[dict]:
    q = select(PjType).order_by(PjType.use_yn.desc(), PjType.type_name)
    if h.q:
        q = q.where(or_(PjType.type_name.contains(h.q), PjType.erp_type_cd.contains(h.q)))
    return [{"type_seq": t.type_seq, "type_cd": t.erp_type_cd, "type_nm": t.type_name} for t in h.session.scalars(q.limit(h.limit))]
