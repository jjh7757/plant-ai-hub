"""코드도움 `dept`(부서). 칸: `dept_seq`, `dept_cd`, `dept_nm`(+ 사업부 이름 `biz_unit_nm`).

사용 중인 부서만 새 입력에 낸다(종료 부서는 내지 않는다, 5.0절). 조회조건용으로 종료 부서까지 찾을 때는 `ctx.include_unused`를 참으로 보낸다.
이름·코드로 찾는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ..models import SyBizUnit, SyDept


@codehelp("dept", columns=[("dept_cd", "부서코드"), ("dept_nm", "부서명"), ("biz_unit_nm", "사업부")], value="dept_seq")
def dept_help(h: HelpRequest) -> list[dict]:
    q = (select(SyDept, SyBizUnit.biz_unit_name).join(SyBizUnit, SyBizUnit.biz_unit_seq == SyDept.biz_unit_seq)
         .order_by(SyBizUnit.sort_no, SyDept.sort_no, SyDept.dept_cd))
    if not h.ctx.get("include_unused"):
        q = q.where(SyDept.use_yn == True)  # noqa: E712
    if h.ctx.get("biz_unit_seq"):
        q = q.where(SyDept.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(or_(SyDept.dept_cd.contains(h.q), SyDept.dept_name.contains(h.q)))
    return [{"dept_seq": d.dept_seq, "dept_cd": d.dept_cd, "dept_nm": d.dept_name, "biz_unit_nm": bu}
            for d, bu in h.session.execute(q.limit(h.limit)).all()]
