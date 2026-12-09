"""외주(os) 테이블 — ERP 03 6.15~6.22절 (8개). 화면은 2차이지만 테이블은 1차에 만든다.

- 이름과 형식은 설계서 6절 그대로다. 구매(`pu_`) 모듈과 코드를 섞지 않으려고 믹스인을 이 파일에 따로 둔다.
- 다른 모듈(02 `pj_*`, 05 `ac_slip`, 06 `co_cost_center`)을 가리키는 칸은 정수 칸만 둔다. 같은 모듈 안의 머리·명세만 외래 키를 건다.
- 설계서와 다르게 한 곳: `price_unit`(단가단위)은 설계서가 `char(7)`이라 적었으나 단위는 `da_unit.unit_seq`(int)이므로 int로 둔다.
  `os_settle_row.cc_seq`는 06이 코스트센터가 없으면 빈 값을 돌려주므로(06 4.5절) 비울 수 있게 했다.
  `os_contract.attach_group_seq`는 설계서 6.17절에 없으나 5.23절에 첨부파일관리 탭이 있어 개요 4.6절대로 더했다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, Price, Qty, Str

from ...db import Base

PayRate = Numeric(7, 4)


class _ProjectCols:
    """명세 행의 프로젝트·호기·WBS (ERP 개요 4.4절)."""

    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 호기(pj_unit)
    wbs_key: Mapped[str | None] = mapped_column(Str(50))


class _FromCols:
    from_kind: Mapped[str | None] = mapped_column(Str(10))
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)


class _StopCols:
    is_stopped: Mapped[bool] = mapped_column(Bit, default=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DT)
    stopped_by: Mapped[int | None] = mapped_column(Int)


class _ConfirmCols:
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)


class _PayCols:
    """지급조건·지급예정의 지급금액 묶음."""

    pay_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    pay_vat: Mapped[Decimal] = mapped_column(Price, default=0)
    tot_pay: Mapped[Decimal] = mapped_column(Price, default=0)


# ---------------------------------------------------------------- 6.15·6.16 외주계약요청


class OsContractReq(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "os_contract_req"
    __table_args__ = (UniqueConstraint("company_seq", "creq_no"),)
    creq_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    creq_no: Mapped[str] = mapped_column(Str(30))  # YYYYMMDD + 4자리
    creq_date: Mapped[date] = mapped_column(D)
    emp_seq: Mapped[int] = mapped_column(Int)
    dept_seq: Mapped[int] = mapped_column(Int)
    os_type: Mapped[str] = mapped_column(Code)  # 5010
    cur_code: Mapped[str | None] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal | None] = mapped_column(Price)
    req_name: Mapped[str | None] = mapped_column(NStr(200))
    req_motive: Mapped[str | None] = mapped_column(NStr(1000))
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class OsContractReqRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _ConfirmCols, _StopCols, _FromCols):
    __tablename__ = "os_contract_req_row"
    __table_args__ = (Index("ix_os_contract_req_row_from", "from_kind", "from_seq", "from_serl"),)
    creq_seq: Mapped[int] = mapped_column(Int, ForeignKey("os_contract_req.creq_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    is_std_item: Mapped[bool] = mapped_column(Bit, default=False)  # 표준자원여부
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[Decimal] = mapped_column(Qty)
    price: Mapped[Decimal] = mapped_column(Price, default=0)
    amt: Mapped[Decimal] = mapped_column(Price, default=0)
    ctr_proc_kind: Mapped[str | None] = mapped_column(Code)  # 계약조달구분
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 재료자원에서 승계, 없으면 외주계약유형별 기본값
    ctr_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # 계약수량. 계약 저장·삭제 때 갱신(7.1절)
    progress: Mapped[str] = mapped_column(Code)  # 진행구분 작성 / 완료 (5005)
    # from_kind = 'PJBOM'(pjt_seq, pj_bom.serl) / null. 02의 재료자원 진행수량 갱신의 키


# ---------------------------------------------------------------- 6.17~6.19 외주계약


class OsContract(Base, CompanyMixin, BizUnitMixin, AuditMixin, _ConfirmCols):
    """외주계약 머리. 차수마다 한 줄이고 `ctr_seq`도 차수마다 새 값이다(개요 4.2절과 다르게 설계서 6.17절이 정했다)."""

    __tablename__ = "os_contract"
    __table_args__ = (UniqueConstraint("company_seq", "ctr_no", "rev"),)
    ctr_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    ctr_no: Mapped[str] = mapped_column(Str(30))  # 차수 사이에 같다
    rev: Mapped[str] = mapped_column(Char(2))  # 00부터
    is_current: Mapped[bool] = mapped_column(Bit, default=True)  # 현재 차수 한 줄만 1
    rev_reason: Mapped[str | None] = mapped_column(NStr(500))  # 차수생성사유
    ctr_name: Mapped[str] = mapped_column(NStr(200))
    ctr_from: Mapped[date | None] = mapped_column(D)
    ctr_to: Mapped[date | None] = mapped_column(D)
    cust_seq: Mapped[int] = mapped_column(Int)
    ctr_date: Mapped[date] = mapped_column(D)
    os_type: Mapped[str] = mapped_column(Code)  # 5010
    emp_seq: Mapped[int] = mapped_column(Int)
    dept_seq: Mapped[int] = mapped_column(Int)
    cur_code: Mapped[str] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal] = mapped_column(Price, default=1)
    ctr_amt: Mapped[Decimal] = mapped_column(Price, default=0)  # 조달자원 금액 합
    status: Mapped[str] = mapped_column(Code)  # 진행구분 작성 / 확정 (1018)
    appr_status: Mapped[str | None] = mapped_column(Code)  # 1008
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(Int)
    confirm_fail_msg: Mapped[str | None] = mapped_column(NStr(500))
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 첨부파일관리 탭(5.23절, 개요 4.6절)
    remark: Mapped[str | None] = mapped_column(NStr(1000))  # 비고 탭도 여기


class OsContractItem(Base, CompanyMixin, AuditMixin, _ProjectCols, _FromCols):
    """외주계약 조달자원. `from_kind = 'OSREQ'`이고 차수등록으로 복사된 행은 앞 차수 원천을 그대로 가진다."""

    __tablename__ = "os_contract_item"
    __table_args__ = (Index("ix_os_contract_item_from", "from_kind", "from_seq", "from_serl"),)
    ctr_seq: Mapped[int] = mapped_column(Int, ForeignKey("os_contract.ctr_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    price: Mapped[Decimal] = mapped_column(Price, default=0)
    price_unit: Mapped[int | None] = mapped_column(Int)  # 단가단위 = da_unit.unit_seq
    amt: Mapped[Decimal] = mapped_column(Price, default=0)
    vat_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    tot_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    krw_price: Mapped[Decimal] = mapped_column(Price, default=0)
    krw_amt: Mapped[int] = mapped_column(Amount, default=0)
    due_date: Mapped[date] = mapped_column(D)  # 납기예정일
    delv_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # 7.12절. 확정 뒤에도 입력
    last_delv_date: Mapped[date | None] = mapped_column(D)
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 06의 품의 단계 집계와 예산 통제가 읽는다


class OsContractPayCond(Base, CompanyMixin, AuditMixin, _PayCols):
    __tablename__ = "os_contract_pay_cond"
    ctr_seq: Mapped[int] = mapped_column(Int, ForeignKey("os_contract.ctr_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    pay_cond: Mapped[str] = mapped_column(Code)  # 5011 선급금 / 중도금 / 잔금
    pay_rate: Mapped[Decimal] = mapped_column(PayRate)  # 합 100
    krw_pay_amt: Mapped[int] = mapped_column(Amount, default=0)
    krw_pay_vat: Mapped[int] = mapped_column(Amount, default=0)
    krw_tot_pay: Mapped[int] = mapped_column(Amount, default=0)
    pay_due_date: Mapped[date] = mapped_column(D)


# ---------------------------------------------------------------- 6.20 외주 지급예정


class OsPayPlan(Base, CompanyMixin, BizUnitMixin, AuditMixin, _ProjectCols, _PayCols, _StopCols):
    """조달자원별 지급내역. 계약 확정 때 `is_confirmed`가 켜진다."""

    __tablename__ = "os_pay_plan"
    __table_args__ = (Index("ix_os_pay_plan_ctr", "ctr_seq", "item_serl", "cond_serl"),)
    plan_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    ctr_seq: Mapped[int] = mapped_column(Int, ForeignKey("os_contract.ctr_seq"))  # 만든 차수
    item_serl: Mapped[int] = mapped_column(Int)  # os_contract_item.serl
    cond_serl: Mapped[int] = mapped_column(Int)  # os_contract_pay_cond.serl
    pay_rate: Mapped[Decimal] = mapped_column(PayRate)
    krw_pay_amt: Mapped[int] = mapped_column(Amount, default=0)
    krw_pay_vat: Mapped[int] = mapped_column(Amount, default=0)
    krw_tot_pay: Mapped[int] = mapped_column(Amount, default=0)
    pay_due_date: Mapped[date] = mapped_column(D)
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    settle_status: Mapped[str] = mapped_column(Code)  # 5008 미정산 / 정산
    settle_seq: Mapped[int | None] = mapped_column(Int)  # os_settle


# ---------------------------------------------------------------- 6.21·6.22 외주정산


class OsSettle(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "os_settle"
    __table_args__ = (UniqueConstraint("company_seq", "settle_no"),)
    settle_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    settle_no: Mapped[str] = mapped_column(Str(30))  # YYYYMMDD + 4자리
    settle_date: Mapped[date] = mapped_column(D)  # 회계일 기본값
    cust_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)  # 작성자
    dept_seq: Mapped[int] = mapped_column(Int)  # 작성부서
    tax_inv_date: Mapped[date | None] = mapped_column(D)
    evid_code: Mapped[str | None] = mapped_column(Code)
    krw_amt_sum: Mapped[int] = mapped_column(Amount, default=0)
    krw_vat_sum: Mapped[int] = mapped_column(Amount, default=0)
    krw_tot_sum: Mapped[int] = mapped_column(Amount, default=0)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip. 전표유형 외주정산처리
    slip_no: Mapped[str | None] = mapped_column(Str(30))
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class OsSettleRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _PayCols):
    """외주정산 명세. `from_kind = 'OSPAY'`, `from_seq = plan_seq`(원천 행 번호는 없다). 06이 외주비를 호기별로 모은다."""

    __tablename__ = "os_settle_row"
    settle_seq: Mapped[int] = mapped_column(Int, ForeignKey("os_settle.settle_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    from_kind: Mapped[str] = mapped_column(Str(10))
    from_seq: Mapped[int] = mapped_column(Int)
    ctr_seq: Mapped[int] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    cur_code: Mapped[str] = mapped_column(Char(3))
    krw_amt: Mapped[int] = mapped_column(Amount, default=0)  # 원화지급금액
    krw_vat: Mapped[int] = mapped_column(Amount, default=0)  # 원화VAT
    krw_tot: Mapped[int] = mapped_column(Amount, default=0)  # 원화합계금액
    summary: Mapped[str | None] = mapped_column(NStr(200))
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 조달자원에서 복사
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 프로젝트의 활동센터. 06 co_cost_center
