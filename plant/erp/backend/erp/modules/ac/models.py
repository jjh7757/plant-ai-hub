"""회계(ac) 테이블 — ERP 05 6.5~6.16절 (12개).

| 절 | 테이블 |
|---|---|
| 6.5 | `ac_account` 계정과목 |
| 6.6 | `ac_mgmt_item` 관리항목 |
| 6.7 | `ac_mgmt_item_value` 관리항목값 |
| 6.8 | `ac_evidence` 증빙 속성 |
| 6.9 | `ac_bank_account` 금융기관 계좌 |
| 6.10 | `ac_slip_type` 전표유형 |
| 6.11 | `ac_auto_slip_cfg` 자동전표환경설정 |
| 6.12 | `ac_auto_slip_acct` 자동전표계정설정 |
| 6.13 | `ac_slip` 전표 머리 |
| 6.14 | `ac_slip_row` 전표 행 |
| 6.15 | `ac_close` 회계월마감 |
| 6.16 | `ac_biz_close` 업무마감 |

- 01의 테이블(`da_acc_unit`, `da_slip_unit`, `da_cust`, `da_dept`, `hr_emp`)만 외래 키로 가리킨다. 02~06의 테이블
  (`co_cost_center`, `pj_project`, `pj_unit`, `co_close_run` 등)을 가리키는 칸은 정수 칸만 둔다.
- 코드값 칸은 `char(7)`(`Code`)이고 괄호 안이 사용자정의코드 대분류다(대분류는 `seed/s600_ac_codes.py`).
  설계서 3.4절이 대분류를 주지 않은 값 목록(계정대분류 등)은 같은 대역(3009~3014)에 더했다. [자체]
- `amt_source`·`acct_rule`·`cfg_kind`·`cust_source`·`cc_source`·`cost_item_source`·`evidence_source`·`group_rule`·`biz_kind`·
  `value_source`는 영문 키로 저장한다(`constants.py`).
- 변경 이력(`__change_log__`): 전표입력의 [변경내역](5.15절)이 읽는 `ac_slip`·`ac_slip_row`, "마감과 취소 이력은 변경 이력으로
  남긴다"(6.16절)의 `ac_close`·`ac_biz_close`, 분개와 계정에 영향을 주는 설정(`ac_account`·`ac_slip_type`·`ac_auto_slip_acct`·
  `ac_auto_slip_cfg`)이다. 나머지 기준 테이블은 남기지 않는다. [자체]
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, Price, Str, YearMonth

from ...db import Base


# ---------------------------------------------------------------- 6.6·6.7 관리항목 (계정이 참조하므로 먼저)


class AcMgmtItem(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_mgmt_item"
    __table_args__ = (UniqueConstraint("company_seq", "mgmt_name"),)
    mgmt_item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    mgmt_name: Mapped[str] = mapped_column(NStr(50))
    value_source: Mapped[str] = mapped_column(Str(10))  # constants.VALUE_SOURCES
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class AcMgmtItemValue(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_mgmt_item_value"
    mgmt_item_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_mgmt_item.mgmt_item_seq"), primary_key=True)
    value_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    value_code: Mapped[str] = mapped_column(Str(20))
    value_name: Mapped[str] = mapped_column(NStr(100))
    parent_value_seq: Mapped[int | None] = mapped_column(Int)  # 관리항목하위
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    sort_no: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.5 계정과목


class AcAccount(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_account"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "acct_code"),)
    acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acct_code: Mapped[str] = mapped_column(Str(10))
    acct_name: Mapped[str] = mapped_column(NStr(100))
    acct_class: Mapped[str] = mapped_column(Code)  # 3009 자산·부채·자본·수익·비용
    bal_side: Mapped[str] = mapped_column(Char(1))  # D·C
    cost_type: Mapped[str | None] = mapped_column(Code)  # 3001 제조·판관
    cost_acct_kind: Mapped[str | None] = mapped_column(Code)  # 3010 재료비·노무비·경비·판매관리비·매출액
    is_postable: Mapped[bool] = mapped_column(Bit, default=True)  # 기표가능. 집합계정은 결산전표 유형만(7.1절)
    need_cust: Mapped[bool] = mapped_column(Bit, default=False)
    need_cc: Mapped[bool] = mapped_column(Bit, default=False)
    need_evidence: Mapped[bool] = mapped_column(Bit, default=False)
    mgmt1_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_mgmt_item.mgmt_item_seq"))
    mgmt2_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_mgmt_item.mgmt_item_seq"))
    mgmt3_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_mgmt_item.mgmt_item_seq"))
    mgmt4_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_mgmt_item.mgmt_item_seq"))
    mgmt1_req: Mapped[bool] = mapped_column(Bit, default=False)
    mgmt2_req: Mapped[bool] = mapped_column(Bit, default=False)
    mgmt3_req: Mapped[bool] = mapped_column(Bit, default=False)
    mgmt4_req: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    sort_no: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.8~6.9 증빙·계좌


class AcEvidence(Base, AuditMixin):
    """증빙 속성. 키가 (`company_seq`, `evidence_cd`)라 법인 칸이 키의 일부다."""

    __tablename__ = "ac_evidence"
    company_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=1)
    evidence_cd: Mapped[str] = mapped_column(Code, primary_key=True)  # 3007
    vat_kind: Mapped[str] = mapped_column(Code)  # 3011 과세·영세·면세·불공제·없음
    is_electronic: Mapped[bool] = mapped_column(Bit, default=False)
    vat_acct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_account.acct_seq"))
    default_for_bill_kind: Mapped[str | None] = mapped_column(Code)  # 3006


class AcBankAccount(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_bank_account"
    bank_acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"))
    bank_name: Mapped[str] = mapped_column(NStr(50))
    branch_name: Mapped[str | None] = mapped_column(NStr(50))
    account_no: Mapped[str] = mapped_column(Str(30))  # 조회 화면은 뒤 4자리만
    deposit_kind: Mapped[str | None] = mapped_column(Code)  # 3012
    acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_account.acct_seq"))  # 연결계정과목
    io_use: Mapped[str | None] = mapped_column(Code)  # 3013 입금·출금·공용
    is_default_in: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


# ---------------------------------------------------------------- 6.10~6.12 전표유형과 자동전표 설정


class AcSlipType(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_slip_type"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "slip_type_name"),)
    slip_type_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    slip_type_name: Mapped[str] = mapped_column(NStr(50))
    type_kind: Mapped[str] = mapped_column(Code)  # 3002 전표유형종류
    journal_method: Mapped[str] = mapped_column(Code)  # 3003 수기분개·자동분개·시스템분개
    origin_program: Mapped[str | None] = mapped_column(Str(50))  # 원천 화면 ID
    ctl_no_amt_change: Mapped[bool] = mapped_column(Bit, default=False)
    ctl_no_date_change: Mapped[bool] = mapped_column(Bit, default=False)
    auto_approve: Mapped[bool] = mapped_column(Bit, default=False)
    ctl_no_edit: Mapped[bool] = mapped_column(Bit, default=False)
    ctl_no_delete: Mapped[bool] = mapped_column(Bit, default=False)
    need_appr: Mapped[bool] = mapped_column(Bit, default=False)
    is_close_slip: Mapped[bool] = mapped_column(Bit, default=False)  # 결산전표(마감 예외, 7.5절)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class AcAutoSlipCfg(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_auto_slip_cfg"
    __change_log__ = True
    cfg_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"))
    slip_type_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_slip_type.slip_type_seq"))  # NULL = 공통
    cfg_kind: Mapped[str] = mapped_column(Str(20))  # constants.CFG_KINDS
    acct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_account.acct_seq"))
    cfg_value: Mapped[str | None] = mapped_column(NStr(100))
    remark: Mapped[str | None] = mapped_column(NStr(200))


class AcAutoSlipAcct(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_auto_slip_acct"
    __change_log__ = True
    slip_type_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_slip_type.slip_type_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)  # 순서
    dr_cr: Mapped[str] = mapped_column(Char(1))  # D·C
    amt_source: Mapped[str] = mapped_column(Str(10))  # constants.AMT_SOURCES
    acct_rule: Mapped[str] = mapped_column(Str(10))  # constants.ACCT_RULES
    acct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("ac_account.acct_seq"))  # 고정일 때
    # 환경설정일 때 `ac_auto_slip_cfg.cfg_kind`, 품목자산분류일 때 `constants.ITEM_ASSET_ACCTS` 키(설계서는 앞의 것만 적었다)
    cfg_kind: Mapped[str | None] = mapped_column(Str(20))
    summary_fmt: Mapped[str | None] = mapped_column(NStr(100))
    cust_source: Mapped[str | None] = mapped_column(Str(10))
    cc_source: Mapped[str | None] = mapped_column(Str(10))
    cost_item_source: Mapped[str | None] = mapped_column(Str(10))
    evidence_source: Mapped[str | None] = mapped_column(Str(10))
    group_rule: Mapped[str | None] = mapped_column(Str(7))  # constants.GROUP_RULES


# ---------------------------------------------------------------- 6.13~6.14 전표


class AcSlip(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "ac_slip"
    __change_log__ = True
    __table_args__ = (
        UniqueConstraint("company_seq", "acc_unit_seq", "slip_no"),
        # 회계전표번호도 고유(6.13절). 승인 전 전표는 비어 있으므로 값이 있는 행만 유일하게 한다.
        Index("uq_ac_slip_acct_slip_no", "company_seq", "acc_unit_seq", "acct_slip_no", unique=True,
              mssql_where=text("acct_slip_no IS NOT NULL"), sqlite_where=text("acct_slip_no IS NOT NULL")),
        Index("ix_ac_slip_date", "acc_unit_seq", "acct_date"),
        Index("ix_ac_slip_origin", "origin_kind", "origin_seq"),
    )
    slip_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    slip_no: Mapped[str] = mapped_column(Str(20))  # YYYYMMDD-NNNN
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"))
    slip_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_slip_unit.slip_unit_seq"))
    slip_type_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_slip_type.slip_type_seq"))
    acct_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    remark: Mapped[str | None] = mapped_column(NStr(500))
    dr_total: Mapped[int] = mapped_column(Amount, default=0)
    cr_total: Mapped[int] = mapped_column(Amount, default=0)
    is_approved: Mapped[bool] = mapped_column(Bit, default=False)
    approved_by: Mapped[int | None] = mapped_column(Int)
    approved_at: Mapped[datetime | None] = mapped_column(DT)
    acct_slip_no: Mapped[str | None] = mapped_column(Str(20))  # 회계전표번호. 승인 때 부여
    appr_status: Mapped[str | None] = mapped_column(Code)  # 1008. 결재연동 유형만
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(Int)
    origin_kind: Mapped[str | None] = mapped_column(Str(10))  # constants.ORIGIN_KINDS
    origin_seq: Mapped[int | None] = mapped_column(Int)
    close_run_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_close_run


class AcSlipRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_slip_row"
    __change_log__ = True
    __table_args__ = (
        Index("ix_ac_slip_row_acct", "acct_seq", "cust_seq"),
        Index("ix_ac_slip_row_pjt", "pjt_seq", "unit_seq"),
        Index("ix_ac_slip_row_cc", "cc_seq"),
        Index("ix_ac_slip_row_clear", "clear_slip_seq", "clear_serl"),
    )
    slip_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_slip.slip_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("ac_account.acct_seq"))
    cost_type: Mapped[str | None] = mapped_column(Code)  # 3001. 계정에서 복사
    acct_sub_seq: Mapped[int | None] = mapped_column(Int)  # 계정세목 = 관리항목1의 값(ac_mgmt_item_value.value_seq)
    dr_amt: Mapped[int] = mapped_column(Amount, default=0)
    cr_amt: Mapped[int] = mapped_column(Amount, default=0)
    summary: Mapped[str | None] = mapped_column(NStr(200))
    evidence_cd: Mapped[str | None] = mapped_column(Code)  # 3007
    own_dept_seq: Mapped[int | None] = mapped_column(Int)
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_cost_center
    cost_item_kind: Mapped[str | None] = mapped_column(Code)  # 3004 프로젝트·호기·품목
    cost_item_seq: Mapped[int | None] = mapped_column(Int)  # pj_project / pj_unit / da_item
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_project (7.3절)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_unit
    cust_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))
    currency: Mapped[str | None] = mapped_column(Char(3))
    exch_rate: Mapped[object | None] = mapped_column(Price)
    fc_amt: Mapped[object | None] = mapped_column(Price)
    due_date: Mapped[date | None] = mapped_column(D)
    mgmt1_value: Mapped[str | None] = mapped_column(NStr(100))
    mgmt2_value: Mapped[str | None] = mapped_column(NStr(100))
    mgmt3_value: Mapped[str | None] = mapped_column(NStr(100))
    mgmt4_value: Mapped[str | None] = mapped_column(NStr(100))
    origin_kind: Mapped[str | None] = mapped_column(Str(10))
    origin_seq: Mapped[int | None] = mapped_column(Int)
    origin_serl: Mapped[int | None] = mapped_column(Int)
    clear_slip_seq: Mapped[int | None] = mapped_column(Int)  # 반제 대상 행(7.6절)
    clear_serl: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.15~6.16 마감


class AcClose(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_close"
    __change_log__ = True  # 6.16절 끝: 마감과 취소 이력
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"), primary_key=True)
    yyyymm: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    input_closed: Mapped[bool] = mapped_column(Bit, default=False)
    input_closed_at: Mapped[datetime | None] = mapped_column(DT)
    input_closed_by: Mapped[int | None] = mapped_column(Int)
    approve_closed: Mapped[bool] = mapped_column(Bit, default=False)
    approve_closed_at: Mapped[datetime | None] = mapped_column(DT)
    approve_closed_by: Mapped[int | None] = mapped_column(Int)
    super_closed: Mapped[bool] = mapped_column(Bit, default=False)
    super_closed_at: Mapped[datetime | None] = mapped_column(DT)
    super_closed_by: Mapped[int | None] = mapped_column(Int)


class AcBizClose(Base, CompanyMixin, AuditMixin):
    __tablename__ = "ac_biz_close"
    __change_log__ = True
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"), primary_key=True)
    yyyymm: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    biz_kind: Mapped[str] = mapped_column(Str(10), primary_key=True)  # constants.BIZ_KINDS
    is_closed: Mapped[bool] = mapped_column(Bit, default=False)
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    closed_by: Mapped[int | None] = mapped_column(Int)
    check_cnt: Mapped[int | None] = mapped_column(Int)
    checked_at: Mapped[datetime | None] = mapped_column(DT)

