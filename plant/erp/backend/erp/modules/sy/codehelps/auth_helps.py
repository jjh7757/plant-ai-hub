"""코드도움: 사용자(`auth_user`), 사용자그룹(`auth_group`) — 사용자·권한 화면(ERP 01 5.12~5.25절)이 쓴다.

종류 이름에 `auth_`를 붙인 것은 다른 묶음이 같은 이름의 코드도움을 등록해도 부딪치지 않게 하려는 것이다.
행: `user_seq`, `user_id`, `user_nm`(사원 성명, 없으면 사용자ID), `dept_nm` / `group_seq`, `group_name`.
삭제 표시된 사용자는 새 입력에 내지 않는다. `ctx.include_unused`가 참이면(조회조건용) 낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ...da.models import DaDept
from ...hr.models import HrEmp
from ..models import SyUser, SyUserGroup


@codehelp("auth_user", columns=[("user_id", "사용자ID"), ("user_nm", "사원"), ("dept_nm", "부서")], value="user_seq")
def auth_user_help(h: HelpRequest) -> list[dict]:
    q = (select(SyUser, HrEmp, DaDept)
         .join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True)
         .join(DaDept, DaDept.dept_seq == HrEmp.dept_seq, isouter=True))
    if not h.ctx.get("include_unused"):
        q = q.where(SyUser.is_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(or_(SyUser.user_id.contains(h.q), HrEmp.emp_name.contains(h.q), HrEmp.emp_no.contains(h.q)))
    q = q.order_by(SyUser.user_id).limit(h.limit)
    return [{"user_seq": u.user_seq, "user_id": u.user_id, "user_nm": e.emp_name if e else u.user_id,
             "dept_nm": d.dept_name if d else None} for u, e, d in h.session.execute(q)]


@codehelp("auth_group", columns=[("group_name", "그룹명"), ("remark", "비고")], value="group_seq")
def auth_group_help(h: HelpRequest) -> list[dict]:
    q = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_name)
    if h.q:
        q = q.where(SyUserGroup.group_name.contains(h.q))
    return [{"group_seq": g.group_seq, "group_name": g.group_name, "remark": g.remark}
            for g in h.session.scalars(q.limit(h.limit))]
