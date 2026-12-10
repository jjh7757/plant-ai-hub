"""인사(hr) 테이블 — ERP 01 6.2절."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Bit, Code, D, DT, Int, NStr, Str

from ...db import Base


class HrEmp(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """사원 (내부·외부직원 모두)."""

    __tablename__ = "hr_emp"
    __change_log__ = True
    __change_log_exclude__ = {"mobile"}  # 휴대전화는 변경 이력에 평문으로 남기지 않는다
    __table_args__ = (UniqueConstraint("company_seq", "emp_no"),)
    emp_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    emp_no: Mapped[str] = mapped_column(Str(20))
    emp_name: Mapped[str] = mapped_column(NStr(50))
    emp_name_en: Mapped[str | None] = mapped_column(NStr(100))
    emp_kind: Mapped[str | None] = mapped_column(Code)  # 2001
    employ_type: Mapped[str | None] = mapped_column(Code)  # 2002
    work_status: Mapped[str | None] = mapped_column(Code)  # 2003
    join_date: Mapped[date | None] = mapped_column(D)
    retire_date: Mapped[date | None] = mapped_column(D)
    dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    work_dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    grade: Mapped[str | None] = mapped_column(Code)  # 2004
    duty: Mapped[str | None] = mapped_column(Code)  # 2005
    job: Mapped[str | None] = mapped_column(Code)  # 2006
    email: Mapped[str | None] = mapped_column(Str(100))
    office_tel: Mapped[str | None] = mapped_column(Str(20))
    mobile: Mapped[str | None] = mapped_column(Str(20))  # 다른 시스템으로 보내지 않음
    contract_from: Mapped[date | None] = mapped_column(D)
    contract_to: Mapped[date | None] = mapped_column(D)
    cust_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))  # 외부직원 소속업체
    last_order_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_order.order_seq", use_alter=True))
    remark: Mapped[str | None] = mapped_column(NStr(500))


class HrOrder(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """인사발령 머리."""

    __tablename__ = "hr_order"
    __table_args__ = (UniqueConstraint("company_seq", "order_no"),)
    order_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(Str(20))
    order_date: Mapped[date] = mapped_column(D)
    order_title: Mapped[str | None] = mapped_column(NStr(100))
    remark: Mapped[str | None] = mapped_column(NStr(500))


class HrOrderItem(Base, CompanyMixin, AuditMixin):
    """인사발령 명세.

    설계서 6.2절은 `prev_grade`·`prev_duty`·`grade`·`duty`·`job`·`employ_type`을 int로 적었지만
    `hr_emp`의 같은 칸이 코드값(char(7))이므로 char(7)로 둔다.
    """

    __tablename__ = "hr_order_item"
    __table_args__ = (UniqueConstraint("order_seq", "emp_seq"),)
    order_seq: Mapped[int] = mapped_column(Int, ForeignKey("hr_order.order_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    emp_seq: Mapped[int] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    order_kind: Mapped[str] = mapped_column(Code)  # 2007
    prev_biz_unit_seq: Mapped[int | None] = mapped_column(Int)
    prev_dept_seq: Mapped[int | None] = mapped_column(Int)
    prev_grade: Mapped[str | None] = mapped_column(Code)
    prev_duty: Mapped[str | None] = mapped_column(Code)
    biz_unit_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    work_dept_seq: Mapped[int | None] = mapped_column(Int)
    grade: Mapped[str | None] = mapped_column(Code)
    duty: Mapped[str | None] = mapped_column(Code)
    job: Mapped[str | None] = mapped_column(Code)
    employ_type: Mapped[str | None] = mapped_column(Code)
    contract_to: Mapped[date | None] = mapped_column(D)
    retire_date: Mapped[date | None] = mapped_column(D)
    is_applied: Mapped[bool] = mapped_column(Bit, default=False)
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    remark: Mapped[str | None] = mapped_column(NStr(200))
