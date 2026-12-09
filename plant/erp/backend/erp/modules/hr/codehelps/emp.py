"""코드도움: 사원(`emp`). 퇴직 사원은 새 입력에 내지 않는다(ERP 01 5.0절).

행: `emp_seq`, `emp_no`(보이는 코드), `emp_nm`, `dept_nm`. `ctx.dept_seq`로 부서를 좁힐 수 있다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from ...da.models import DaDept
from ..models import HrEmp


@codehelp("emp", columns=[("emp_no", "사원번호"), ("emp_nm", "성명"), ("dept_nm", "부서")], value="emp_seq",
          code_auth_kind="사원")
def emp_help(h: HelpRequest) -> list[dict]:
    q = select(HrEmp, DaDept).join(DaDept, DaDept.dept_seq == HrEmp.dept_seq, isouter=True)
    if not h.ctx.get("include_unused"):
        q = q.where(or_(HrEmp.work_status.is_(None), HrEmp.work_status != code("2003", "퇴직")))
    if h.ctx.get("dept_seq"):
        q = q.where(HrEmp.dept_seq == int(h.ctx["dept_seq"]))
    if h.q:
        q = q.where(or_(HrEmp.emp_no.contains(h.q), HrEmp.emp_name.contains(h.q)))
    q = q.order_by(HrEmp.emp_no).limit(h.limit)
    return [{"emp_seq": e.emp_seq, "emp_no": e.emp_no, "emp_nm": e.emp_name, "dept_nm": d.dept_name if d else None}
            for e, d in h.session.execute(q)]
