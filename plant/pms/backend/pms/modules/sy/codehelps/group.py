"""코드도움 `group`(권한그룹). 칸: `group_seq`, `group_cd`, `group_nm`.

사용 중인 그룹만 낸다. 조회조건처럼 끝난 그룹도 찾을 때는 `ctx.include_unused`를 참으로 보낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import SyRoleGroup

register_lookup("group", SyRoleGroup, "group_seq", "group_cd", "group_name")


@codehelp("group", columns=[("group_cd", "그룹코드"), ("group_nm", "그룹명")], value="group_seq")
def group_help(h: HelpRequest) -> list[dict]:
    q = select(SyRoleGroup).order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(SyRoleGroup.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(SyRoleGroup.group_cd.contains(h.q), SyRoleGroup.group_name.contains(h.q)))
    return [{"group_seq": g.group_seq, "group_cd": g.group_cd, "group_nm": g.group_name} for g in h.session.scalars(q.limit(h.limit))]
