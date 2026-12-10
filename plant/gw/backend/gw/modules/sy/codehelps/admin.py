"""사용자·권한 화면(01-07~01-11)이 쓰는 코드도움: 부서·사원·권한그룹.

종류 이름에 `sy_`를 붙인 까닭: 다른 문서의 화면이 `emp`·`dept` 같은 이름으로 따로 등록할 수 있어, 겹쳐 서버가 뜨지 않는 일을 피한다.
행의 키는 종류 이름을 따른다(`sy_emp_seq`·`sy_emp_no`·`sy_emp_nm`) — 화면 틀의 기본 채움 규칙(규격 2.5절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen.codehelp import HelpRequest, codehelp

from ...og.models import OgDept, OgEmp
from ..models import SyUserGroup


@codehelp("sy_dept", columns=[("sy_dept_cd", "부서코드"), ("sy_dept_nm", "부서명")], value="sy_dept_seq")
def dept_help(h: HelpRequest) -> list[dict]:
    q = select(OgDept).where(OgDept.use_yn == True, OgDept.erp_deleted == False).order_by(OgDept.dept_cd)  # noqa: E712
    if h.q:
        q = q.where(OgDept.dept_name.contains(h.q) | OgDept.dept_cd.contains(h.q))
    return [{"sy_dept_seq": d.dept_seq, "sy_dept_cd": d.dept_cd, "sy_dept_nm": d.dept_name} for d in h.session.scalars(q.limit(h.limit))]


@codehelp("sy_emp", columns=[("sy_emp_no", "사번"), ("sy_emp_nm", "이름"), ("sy_emp_dept", "부서")], value="sy_emp_seq")
def emp_help(h: HelpRequest) -> list[dict]:
    """새 입력에 내는 사원: 재직 중인 내부사원(외부직원·퇴직·휴직은 내지 않는다, 5.8·5.10절)."""
    s = h.session
    q = (select(OgEmp).where(OgEmp.emp_kind == code("2001", "내부사원", session=s), OgEmp.work_status == code("2003", "재직", session=s),
                             OgEmp.erp_deleted == False).order_by(OgEmp.emp_no))  # noqa: E712
    if h.q:
        q = q.where(OgEmp.emp_name.contains(h.q) | OgEmp.emp_no.contains(h.q))
    depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
    return [{"sy_emp_seq": e.emp_seq, "sy_emp_no": e.emp_no, "sy_emp_nm": e.emp_name, "sy_emp_dept": depts.get(e.dept_cd) or e.dept_cd}
            for e in s.scalars(q.limit(h.limit))]


@codehelp("sy_group", columns=[("sy_group_cd", "그룹코드"), ("sy_group_nm", "그룹명")], value="sy_group_seq")
def group_help(h: HelpRequest) -> list[dict]:
    q = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd)
    if h.q:
        q = q.where(SyUserGroup.group_name.contains(h.q) | SyUserGroup.group_cd.contains(h.q))
    return [{"sy_group_seq": g.group_seq, "sy_group_cd": g.group_cd, "sy_group_nm": g.group_name} for g in h.session.scalars(q.limit(h.limit))]


@codehelp("sy_prog", columns=[("sy_prog_cd", "화면ID"), ("sy_prog_nm", "화면명")], value="sy_prog_seq")
def prog_help(h: HelpRequest) -> list[dict]:
    """권한을 줄 수 있는 화면: `설정` 탭 묶음의 화면(5.9절 [사용자 예외])."""
    from .. import admin_services as adm

    rows = adm.settings_programs(h.session)
    if h.q:
        rows = [p for p in rows if h.q in p.program_id or h.q in p.program_name]
    return [{"sy_prog_seq": p.program_seq, "sy_prog_cd": p.program_id, "sy_prog_nm": p.program_name} for p in rows[:h.limit]]
