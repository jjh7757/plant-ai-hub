"""사원등록·외부직원등록이 같이 쓰는 도우미 (ERP 01 5.7·5.8절)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.settings import env_value

from ..da.models import DaDept
from ..da.services import in_use_reason
from ..sy.models import SyUser
from .models import HrEmp, HrOrderItem

DEFAULT_EMAIL_DOMAIN = "example.local"
ENV_EMAIL_DOMAIN = "HR_EMAIL_DOMAIN"


def email_domain(s: Session) -> str:
    return (env_value(ENV_EMAIL_DOMAIN, DEFAULT_EMAIL_DOMAIN, session=s) or DEFAULT_EMAIL_DOMAIN).strip().lower().lstrip("@")


def is_external(e: HrEmp) -> bool:
    return e.emp_kind == code("2001", "외부사원")


def delete_blocker(s: Session, e: HrEmp) -> str | None:
    """발령 이력이나 사용자가 있는 사원은 지울 수 없다(5.7절). 부서장이거나 다른 모듈이 쓰는 사원도 지울 수 없다."""
    if s.scalars(select(HrOrderItem.order_seq).where(HrOrderItem.emp_seq == e.emp_seq).limit(1)).first():
        return "발령 이력이 있습니다"
    if s.scalars(select(SyUser.user_seq).where(SyUser.emp_seq == e.emp_seq).limit(1)).first():
        return "사용자 계정이 있습니다"
    if s.scalars(select(DaDept.dept_seq).where(DaDept.head_emp_seq == e.emp_seq).limit(1)).first():
        return "부서장으로 지정되어 있습니다"
    return in_use_reason(s, "hr_emp", e.emp_seq)


def user_rows(s: Session, emp_seq: int | None) -> list[dict]:
    if not emp_seq:
        return []
    return [{"user_seq": u.user_seq, "user_id": u.user_id, "login_status": u.login_status,
             "login_status_nm": code_name(u.login_status), "last_login_at": u.last_login_at, "use_to": u.use_to}
            for u in s.scalars(select(SyUser).where(SyUser.emp_seq == emp_seq, SyUser.is_deleted == False))]  # noqa: E712
