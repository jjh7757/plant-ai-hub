"""인사 모듈의 처리 (ERP 01 4.2·4.3절): 발령 반영과 퇴사·휴직·복직에 따른 계정 처리.

`apply_order_item`은 인사발령입력 화면(발령일이 오늘 이전이면 저장과 함께)과 예약 작업 `HR.ORDER.APPLY`(매일 00:05)가 같이 쓴다.
검사는 `hr_emp`를 고치기 전에 모두 끝낸다(어긋나면 아무것도 바꾸지 않고 예외). 사용자 계정 쪽 변경은 모두 계정 변경 기록
(`account_log`)과 권한 변경 기록(`auth_log`)에 남는다. 그룹을 자동으로 바꾸지 않는다(부서이동·전보는 `발령후 권한검토` 표시만).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.errors import Conflict

from ..da.models import DaBizUnit, DaDept
from ..sy.models import SySession, SyUser, SyUserGroupMember
from ..sy.services import account_log, auth_log
from .models import HrEmp, HrOrder, HrOrderItem
from .org_sync import push_emp


def user_of(s: Session, emp_seq: int) -> SyUser | None:
    return s.scalars(select(SyUser).where(SyUser.emp_seq == emp_seq, SyUser.is_deleted == False)).first()  # noqa: E712


def _status(name: str) -> str:
    return code("1001", name)


def revoke_sessions(s: Session, user_seq: int) -> None:
    s.execute(update(SySession).where(SySession.user_seq == user_seq, SySession.revoked_at.is_(None))
              .values(revoked_at=clock.now(), revoke_kind="강제"))


def _set_login_status(s: Session, u: SyUser, new_status: str, reason: str) -> None:
    old = code_name(u.login_status)
    u.login_status = _status(new_status)
    account_log(s, "로그인상태변경", u.user_seq, {"login_status": [old, new_status], "reason": reason})


def assert_not_last_admin(s: Session, emp: HrEmp, why: str) -> None:
    """로그인할 수 있는 마지막 Administrator의 계정은 퇴사·휴직으로 멈출 수 없다(5.14절 "한 명 이상 남는다").

    이미 로그인할 수 없는 계정이면 멈춰도 달라지는 것이 없어 통과시킨다. 어긋나면 `Conflict`."""
    u = user_of(s, emp.emp_seq)
    if u is None:
        return
    from ..sy.auth_services import ensure_admin_remains
    from ..sy.login import status_blocks_login

    if status_blocks_login(u) is not None:
        return
    ensure_admin_remains(s, u.user_seq, f"{emp.emp_no}({emp.emp_name}) {why}")


def retire_account(s: Session, emp: HrEmp, reason: str = "퇴사") -> None:
    """퇴사(4.2절): 로그인상태를 영구중지로, 모든 그룹 구성원에서 빼고, 열린 세션을 끊는다. 각각 기록을 남긴다."""
    u = user_of(s, emp.emp_seq)
    if u is None:
        return
    assert_not_last_admin(s, emp, "퇴사로 계정이 멈추면")
    if code_name(u.login_status) != "영구중지":
        _set_login_status(s, u, "영구중지", reason)
    for m in list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq))):
        auth_log(s, "삭제", "그룹구성원", target_group_seq=m.group_seq, target_user_seq=u.user_seq, detail={"reason": reason})
        s.delete(m)
    revoke_sessions(s, u.user_seq)


def suspend_account(s: Session, emp: HrEmp) -> None:
    """휴직(4.2절): 로그인상태를 영구중지로 바꾼다. 복직 때 되돌릴 이전 상태를 남긴다."""
    u = user_of(s, emp.emp_seq)
    if u is None:
        return
    if code_name(u.login_status) in ("영구사용", "기간사용"):
        assert_not_last_admin(s, emp, "휴직으로 계정이 멈추면")
        u.prev_login_status = u.login_status
        _set_login_status(s, u, "영구중지", "휴직")
        revoke_sessions(s, u.user_seq)


def restore_account(s: Session, emp: HrEmp) -> None:
    """복직(4.2절): 이전 상태(영구사용 또는 기간사용)로 되돌린다."""
    u = user_of(s, emp.emp_seq)
    if u is None or not u.prev_login_status or code_name(u.login_status) != "영구중지":
        return
    old = code_name(u.login_status)
    u.login_status = u.prev_login_status
    account_log(s, "로그인상태변경", u.user_seq, {"login_status": [old, code_name(u.login_status)], "reason": "복직"})
    u.prev_login_status = None


def clamp_use_to(s: Session, emp: HrEmp, contract_to: date | None, *, force: bool = False) -> None:
    """사용종료일은 계약종료일을 넘을 수 없다(4.3절). `force`(계약연장)면 계약종료일로 옮긴다."""
    u = user_of(s, emp.emp_seq)
    if u is None or contract_to is None:
        return
    if u.use_to is not None and (u.use_to > contract_to or force) and u.use_to != contract_to:
        old = u.use_to
        u.use_to = contract_to
        account_log(s, "수정", u.user_seq, {"use_to": [old, contract_to], "reason": "계약종료일"})


def mark_auth_review(s: Session, emp: HrEmp) -> None:
    u = user_of(s, emp.emp_seq)
    if u is not None and not u.auth_review_needed:
        u.auth_review_needed = True
        account_log(s, "수정", u.user_seq, {"auth_review_needed": [False, True], "reason": "발령후 권한검토"})


def check_item(s: Session, emp: HrEmp | None, item: HrOrderItem) -> None:
    """반영 전 검사. 어긋나면 아무것도 바꾸지 않고 `Conflict`."""
    if emp is None:
        raise Conflict("발령 대상 사원이 없습니다.")
    kind = code_name(item.order_kind)
    if kind in ("입사", "전보") and (s.get(DaBizUnit, item.biz_unit_seq) is None if item.biz_unit_seq else True):
        raise Conflict(f"{emp.emp_no} {kind} 발령의 사업단위가 없습니다.")
    if kind in ("입사", "부서이동", "전보") and (s.get(DaDept, item.dept_seq) is None if item.dept_seq else True):
        raise Conflict(f"{emp.emp_no} {kind} 발령의 부서가 없습니다.")
    if kind == "계약연장" and item.contract_to is None:
        raise Conflict(f"{emp.emp_no} 계약연장 발령의 계약종료일이 없습니다.")
    if kind == "퇴사" and item.retire_date is None:
        raise Conflict(f"{emp.emp_no} 퇴사 발령의 퇴사일이 없습니다.")
    # 사원 정보를 바꾸기 전에 막는다(어긋나면 아무것도 바꾸지 않는다)
    if kind == "퇴사":
        assert_not_last_admin(s, emp, "퇴사 발령으로 계정이 멈추면")
    elif kind == "휴직":
        assert_not_last_admin(s, emp, "휴직 발령으로 계정이 멈추면")


def apply_order_item(s: Session, order: HrOrder, item: HrOrderItem) -> None:
    """발령 한 행을 사원에 반영한다(4.2절, 5.10절의 발령구분별 반영 결과). 반영 직후 IF-GW-01 등을 대기열에 쌓는다."""
    emp = s.get(HrEmp, item.emp_seq)
    check_item(s, emp, item)
    kind = code_name(item.order_kind)
    work_dept = item.work_dept_seq or item.dept_seq
    if kind == "입사":
        emp.biz_unit_seq, emp.dept_seq, emp.work_dept_seq = item.biz_unit_seq, item.dept_seq, work_dept
        emp.grade, emp.duty = item.grade, item.duty
        if item.job:
            emp.job = item.job
        if item.employ_type:
            emp.employ_type = item.employ_type
        if item.contract_to:
            emp.contract_to = item.contract_to
        emp.work_status = code("2003", "재직")
    elif kind == "부서이동":
        emp.dept_seq, emp.work_dept_seq = item.dept_seq, work_dept
        mark_auth_review(s, emp)
    elif kind == "전보":
        # 설계서 표는 사업단위·부서만 적었지만 근무부서가 옛 사업단위에 남지 않게 함께 옮긴다.
        emp.biz_unit_seq, emp.dept_seq, emp.work_dept_seq = item.biz_unit_seq, item.dept_seq, work_dept
        mark_auth_review(s, emp)
    elif kind == "승진":
        emp.grade = item.grade
    elif kind == "직책변경":
        emp.duty = item.duty
    elif kind == "직무변경":
        emp.job = item.job
    elif kind == "휴직":
        emp.work_status = code("2003", "휴직")
        suspend_account(s, emp)
    elif kind == "복직":
        emp.work_status = code("2003", "재직")
        restore_account(s, emp)
    elif kind == "계약연장":
        emp.contract_to = item.contract_to
        clamp_use_to(s, emp, item.contract_to, force=True)
    elif kind == "퇴사":
        emp.work_status = code("2003", "퇴직")
        emp.retire_date = item.retire_date
        retire_account(s, emp, "퇴사")
    emp.last_order_seq = order.order_seq
    item.is_applied = True
    item.applied_at = clock.now()
    s.flush()
    log_change("hr_order_item", f"{item.order_seq},{item.serl}", "반영", {"is_applied": [False, True], "order_kind": kind},
               session=s)
    push_emp(s, emp)
