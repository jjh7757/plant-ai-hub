"""코드도움 `group`(권한그룹). 칸: `group_seq`, `group_cd`, `group_nm`.

사용 중인 그룹만 낸다. 조회조건처럼 끝난 그룹도 찾을 때는 `ctx.include_unused`를 참으로 보낸다.
**협력업체 계정이 부르면 빈 목록이다**(8.5절: 권한그룹 이름은 내부 관리 정보이고 협력업체가 열 수 있는 화면은 이 도움을 쓰지 않는다).
`dept`·`biz_unit` 도움은 협력업체가 여는 프로젝트 센터(02-01)·작업(02-06)의 조회조건이라 막지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import SyRoleGroup

register_lookup("group", SyRoleGroup, "group_seq", "group_cd", "group_name")


@codehelp("group", columns=[("group_cd", "그룹코드"), ("group_nm", "그룹명")], value="group_seq")
def group_help(h: HelpRequest) -> list[dict]:
    if getattr(h.user, "is_ext", False):
        return []
    q = select(SyRoleGroup).order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(SyRoleGroup.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(SyRoleGroup.group_cd.contains(h.q), SyRoleGroup.group_name.contains(h.q)))
    return [{"group_seq": g.group_seq, "group_cd": g.group_cd, "group_nm": g.group_name} for g in h.session.scalars(q.limit(h.limit))]
