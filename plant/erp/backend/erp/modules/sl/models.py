"""영업(sl) 테이블 — ERP 05 6.1~6.4절 (4개, 모두 2차 화면이 쓴다).

| 절 | 테이블 |
|---|---|
| 6.1 | `sl_estimate` 견적 머리 |
| 6.2 | `sl_estimate_row` 견적 명세 (품목·원가) |
| 6.3 | `sl_service` 서비스 접수 |
| 6.4 | `sl_service_hist` 서비스 처리내역과 사용부품 |

프로젝트 매출·청구·입금의 `sl_pjt_*` 테이블은 02 문서의 것이라 `modules/pj/`에 있다. 이 모듈은 만들지 않는다.
02~06 테이블(`pj_project`, `pj_unit`, `pj_budget_acct`, `ac_slip`, `lg_*`)을 가리키는 칸은 정수 칸만 둔다.

- 코드값 칸은 `char(7)`이고 대분류는 `seed/s600_sl_codes.py`(4003 견적상태, 4004·4005 접수·처리유형, 4006 유무상구분 …)다.
  설계서 3.4절이 대분류를 주지 않은 값 목록(견적행구분·견적품목구분·서비스행구분·서비스진행상태)은 4007~4010에 더했다. [자체]
- 설계서 6.1·6.3절에 없는 `attach_group_seq`(첨부 묶음 키)를 견적 머리와 서비스 접수에 더했다. 개요 4.6절이 "업무 문서는
  첨부 묶음 키 한 칸을 가진다"고 정했고 5.1·5.4절의 화면이 첨부파일관리 탭을 쓰기 때문이다. [자체]
- 등급·출처(`sec_grade`, `data_origin`)는 공통 지시 4.7절에 따라 정수 칸이다(설계서 표의 `varchar(7)` 대신).
- 변경 이력: 확정·실주·접수 상태가 바뀌는 `sl_estimate`, `sl_service` 머리만 남긴다. [자체]
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, Price, Qty, Rate, Str

from ...db import Base

Pct = Numeric(9, 4)  # dec(9,4): 조정률·예상이익률


class SlEstimate(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "sl_estimate"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "estimate_no", "rev"), Index("ix_sl_estimate_date", "est_date"))
    estimate_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    estimate_no: Mapped[str] = mapped_column(Str(20))  # YYYYMMDD + 4자리
    rev: Mapped[str] = mapped_column(Char(2), default="00")
    is_current: Mapped[bool] = mapped_column(Bit, default=True)
    est_date: Mapped[date] = mapped_column(D)
    est_name: Mapped[str] = mapped_column(NStr(200))
    cust_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))
    local_kind: Mapped[str | None] = mapped_column(Code)  # 내외구분. 01 1103 국내외구분을 쓴다(설계서가 대분류를 주지 않음)
    emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    currency: Mapped[str | None] = mapped_column(Char(3))
    exch_rate: Mapped[object | None] = mapped_column(Price)
    valid_to: Mapped[date | None] = mapped_column(D)
    deliv_date: Mapped[date | None] = mapped_column(D)
    pjt_type_seq: Mapped[int | None] = mapped_column(Int)  # 02 프로젝트유형
    unit_cnt: Mapped[int | None] = mapped_column(Int)
    ref_pjt_seqs: Mapped[str | None] = mapped_column(Str(200))  # pj_project 키를 쉼표로. 계산에만 쓴다
    est_amt: Mapped[int | None] = mapped_column(Amount)
    cost_amt: Mapped[int | None] = mapped_column(Amount)
    profit_rate: Mapped[object | None] = mapped_column(Pct)  # (견적금액 − 사전원가) ÷ 견적금액 × 100
    status: Mapped[str | None] = mapped_column(Code)  # 4003 작성·확정·수주·실주
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    lost_reason: Mapped[str | None] = mapped_column(NStr(500))
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 수주로 만든 02 pj_project
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    attach_group_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class SlEstimateRow(Base, CompanyMixin, AuditMixin):
    """견적품목(`row_kind` 품목)과 사전원가(`row_kind` 원가)를 한 테이블에 둔다."""

    __tablename__ = "sl_estimate_row"
    estimate_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_estimate.estimate_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    row_kind: Mapped[str] = mapped_column(Code)  # 4007 품목·원가
    item_kind: Mapped[str | None] = mapped_column(Code)  # 4008 품목·설명 (품목 행)
    item_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item.item_seq"))  # 설명이면 NULL
    item_desc: Mapped[str | None] = mapped_column(NStr(200))
    unit_label: Mapped[str | None] = mapped_column(NStr(20))  # 호기표시(예: 1호기). 프로젝트입력에서 호기가 된다
    qty: Mapped[object | None] = mapped_column(Qty)
    price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[int | None] = mapped_column(Amount)
    vat_amt: Mapped[int | None] = mapped_column(Amount)
    deliv_date: Mapped[date | None] = mapped_column(D)
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_budget_acct (원가 행)
    ref_cost_amt: Mapped[int | None] = mapped_column(Amount)
    ref_unit_cnt: Mapped[object | None] = mapped_column(Rate)  # dec(9,2)
    adj_rate: Mapped[object | None] = mapped_column(Pct)
    est_cost_amt: Mapped[int | None] = mapped_column(Amount)
    remark: Mapped[str | None] = mapped_column(NStr(500))


class SlService(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "sl_service"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "service_no"), Index("ix_sl_service_pjt", "pjt_seq", "unit_seq"))
    service_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    service_no: Mapped[str] = mapped_column(Str(20))
    rcpt_date: Mapped[date] = mapped_column(D)
    cust_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_project
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_unit
    serial_no: Mapped[str | None] = mapped_column(NStr(50))
    rcpt_type: Mapped[str | None] = mapped_column(Code)  # 4004
    symptom: Mapped[str | None] = mapped_column(NStr(1000))
    cust_contact: Mapped[str | None] = mapped_column(NStr(50))
    rcpt_emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    proc_dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    proc_emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    wish_date: Mapped[date | None] = mapped_column(D)
    deliv_date: Mapped[date | None] = mapped_column(D)  # 접수 시점 값 보관
    warranty_end: Mapped[date | None] = mapped_column(D)
    charge_kind: Mapped[str | None] = mapped_column(Code)  # 4006 유상·무상
    charge_change_reason: Mapped[str | None] = mapped_column(NStr(500))
    status: Mapped[str | None] = mapped_column(Code)  # 4010 접수·처리중·완료·취소
    done_date: Mapped[date | None] = mapped_column(D)
    cost_amt: Mapped[int | None] = mapped_column(Amount)
    sales_amt: Mapped[int | None] = mapped_column(Amount)
    sales_vat: Mapped[int | None] = mapped_column(Amount)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip (같은 ERP 안이지만 모듈이 달라 정수 칸)
    slip_no: Mapped[str | None] = mapped_column(Str(20))
    attach_group_seq: Mapped[int | None] = mapped_column(Int)


class SlServiceHist(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sl_service_hist"
    service_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_service.service_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    hist_kind: Mapped[str] = mapped_column(Code)  # 4009 처리·부품
    proc_date: Mapped[date | None] = mapped_column(D)
    proc_type: Mapped[str | None] = mapped_column(Code)  # 4005 (처리 행)
    emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    content: Mapped[str | None] = mapped_column(NStr(2000))
    work_hours: Mapped[object | None] = mapped_column(Rate)  # dec(9,2)
    item_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item.item_seq"))  # 부품 행
    qty: Mapped[object | None] = mapped_column(Qty)
    wh_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_wh.wh_seq"))
    price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[int | None] = mapped_column(Amount)
    charge_kind: Mapped[str | None] = mapped_column(Code)  # 4006
    out_no: Mapped[str | None] = mapped_column(Str(20))  # 04 기타출고의 원천 키
    out_seq: Mapped[int | None] = mapped_column(Int)
    out_serl: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(500))
