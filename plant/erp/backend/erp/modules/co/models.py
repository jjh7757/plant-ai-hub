"""원가(co) 테이블 — ERP 06 6절(6.1~6.22, 22개). 테이블·칸 이름과 형식은 설계서 그대로다.

- 다른 모듈의 테이블(01 `da_acc_unit`·`da_dept`·`hr_emp`·`da_item`, 02 `pj_*`, 04 `pd_workcenter`·`lg_*`, 05 `ac_*`)을
  가리키는 칸은 정수 칸만 두고 외래 키를 걸지 않는다. 외래 키는 이 모듈의 테이블끼리만 건다.
- 코드값 칸은 설계서가 `varchar(7)`로 적었지만 개요 4.5절("코드값 칸은 모든 모듈이 `char(7)`")에 따라 `Code`다.
  대분류는 `seed/s600_co_codes.py`(8001~8014)와 05의 `3001`(비용구분)이다.
- 설계서가 `varchar(n)`으로 적은 칸 가운데 한글 이름 값을 담는 칸(재무제표종류, 산식계산유형 …)은 SQL Server에서
  한글이 깨지지 않게 `nvarchar`(`NStr`)로 만든다. 영문·숫자 코드만 담는 칸(`env_key`, `step_code`, `formula`)은 `varchar`다.
- 공통 칸(`company_seq`, `created_*`, `updated_*`)은 모든 테이블에 있다. 사업단위 칸(`biz_unit_seq`)은 설계서가
  코스트센터등록 시트에 사업단위를 둔 `co_cost_center`에만 둔다. 나머지는 회계단위(`acc_unit_seq`) 집계라 사업단위가 없다.
- 변경 이력(`__change_log__`): 6절이 정하지 않아 ERP 01 6.0절의 기준("주요 마스터")대로 기준·설정 테이블과 마감에만 켠다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, Price, Qty, SmallInt, Str, YearMonth

from ...db import Base

# dec(9,5): 배부 비율·지정 비율 (소수 5자리, 환경설정 5번)
Rate5 = Numeric(9, 5)


# ---------------------------------------------------------------- 6.1 환경설정·원가계산체계


class CoEnv(Base, AuditMixin):
    """키 (`company_seq`, `env_key`). 환경설정(원가) 14개와 원가계산체계 값(3.1·3.2절)."""

    __tablename__ = "co_env"
    __change_log__ = True
    company_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    env_key: Mapped[str] = mapped_column(Str(30), primary_key=True)
    env_group: Mapped[str] = mapped_column(NStr(10))  # 환경설정·원가계산체계
    env_name: Mapped[str] = mapped_column(NStr(100))
    env_value: Mapped[str | None] = mapped_column(NStr(100))
    value_type: Mapped[str] = mapped_column(NStr(10))  # 체크·숫자·콤보·계정
    remark: Mapped[str | None] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.2 코스트센터


class CoCostCenter(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "co_cost_center"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "cc_code"),)
    cc_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    cc_code: Mapped[str] = mapped_column(Str(20))  # 프로젝트 활동센터는 프로젝트번호
    cc_name: Mapped[str] = mapped_column(NStr(100))
    cc_class: Mapped[str] = mapped_column(Code)  # 8001 코스트센터분류
    cc_kind: Mapped[str] = mapped_column(Code)  # 8002 코스트센터유형
    cost_type: Mapped[str | None] = mapped_column(Code)  # 05의 3001 비용구분 (제조·판관)
    resp_emp_seq: Mapped[int | None] = mapped_column(Int)
    resp_dept_seq: Mapped[int | None] = mapped_column(Int)
    acc_unit_seq: Mapped[int | None] = mapped_column(Int)
    src_dept_seq: Mapped[int | None] = mapped_column(Int)  # → da_dept
    src_wc_seq: Mapped[int | None] = mapped_column(Int)  # → pd_workcenter
    src_pjt_seq: Mapped[int | None] = mapped_column(Int)  # → pj_project
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    remark: Mapped[str | None] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.20·6.21 재무제표·수익성분석 양식 (6.3이 가리키므로 먼저 둔다)


class CoProfitStruct(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_profit_struct"
    __change_log__ = True
    struct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    fs_kind: Mapped[str] = mapped_column(NStr(10))  # 제조원가명세서·손익계산서·수익성분석
    form_name: Mapped[str] = mapped_column(NStr(100))
    is_default: Mapped[bool] = mapped_column(Bit, default=False)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    is_template: Mapped[bool] = mapped_column(Bit, default=False)
    is_default_template: Mapped[bool] = mapped_column(Bit, default=False)
    country: Mapped[str | None] = mapped_column(Str(10))
    apply_from: Mapped[str | None] = mapped_column(YearMonth)
    apply_to: Mapped[str | None] = mapped_column(YearMonth)


class CoProfitStructRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_profit_struct_row"
    __change_log__ = True
    struct_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_profit_struct.struct_seq"), primary_key=True)
    row_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    parent_row_seq: Mapped[int | None] = mapped_column(Int)
    item_kind: Mapped[str] = mapped_column(NStr(10))  # 재무제표항목·원가계정과목·계정과목
    item_name: Mapped[str] = mapped_column(NStr(100))
    cost_acct_seq: Mapped[int | None] = mapped_column(Int)
    acct_seq: Mapped[int | None] = mapped_column(Int)  # → ac_account
    calc_type: Mapped[str | None] = mapped_column(NStr(10))  # 트리하위합계·산식
    formula: Mapped[str | None] = mapped_column(Str(100))  # 예: A-B
    formula_text: Mapped[str | None] = mapped_column(NStr(200))
    formula_vars: Mapped[str | None] = mapped_column(NStr(500))  # A=row_seq;B=row_seq
    sign: Mapped[int | None] = mapped_column(SmallInt)
    sort_no: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.3~6.5 원가계정범위·원가계정·원가전표대체계정


class CoAcctScope(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_acct_scope"
    __change_log__ = True
    scope_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    fs_kind: Mapped[str] = mapped_column(NStr(10))  # 제조원가명세서·손익계산서·수익성분석
    struct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("co_profit_struct.struct_seq"))
    scope_kind: Mapped[str] = mapped_column(NStr(10))  # 재료비·노무비계정·경비계정·판매관리비계정·매출액계정
    fs_row_seq: Mapped[int | None] = mapped_column(Int)  # → co_profit_struct_row. 재료비 행은 NULL
    acct_seq: Mapped[int | None] = mapped_column(Int)  # 재료비 행만. → ac_account
    cost_type: Mapped[str | None] = mapped_column(Code)


class CoCostAcct(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_cost_acct"
    __change_log__ = True
    cost_acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    cost_acct_name: Mapped[str] = mapped_column(NStr(100))  # 예: (제)급여(제조)
    acct_seq: Mapped[int] = mapped_column(Int)  # → ac_account
    cost_type: Mapped[str | None] = mapped_column(Code)
    cost_elem: Mapped[str] = mapped_column(Code)  # 8003 원가요소
    mgmt_value: Mapped[str | None] = mapped_column(NStr(100))
    is_outsource: Mapped[bool] = mapped_column(Bit, default=False)  # 외주가공비 구분(5.21 `그중 외주가공비`). 이름 글자가 아니라 이 칸이 정한다
    name_changed: Mapped[bool] = mapped_column(Bit, default=False)
    reg_date: Mapped[date | None] = mapped_column(D)


class CoSlipAcct(Base, AuditMixin):
    """키 (`company_seq`, `fs_kind`, `item_code`)."""

    __tablename__ = "co_slip_acct"
    __change_log__ = True
    company_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    fs_kind: Mapped[str] = mapped_column(NStr(10), primary_key=True)
    item_code: Mapped[str] = mapped_column(NStr(20), primary_key=True)  # 원가전표 사용계정항목(3.5절 행)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    inv_acct_seq: Mapped[int | None] = mapped_column(Int)  # 프로젝트 재료비계정의 짝이 되는 재고 계정
    acct_seq: Mapped[int | None] = mapped_column(Int)
    cost_type: Mapped[str | None] = mapped_column(Code)


# ---------------------------------------------------------------- 6.6·6.7 배부기준·배부기준값


class CoAllocBasis(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_alloc_basis"
    __change_log__ = True
    basis_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    basis_name: Mapped[str] = mapped_column(NStr(50))
    is_auto: Mapped[bool] = mapped_column(Bit, default=False)
    use_mfg: Mapped[bool] = mapped_column(Bit, default=False)
    use_sga: Mapped[bool] = mapped_column(Bit, default=False)
    use_pjt: Mapped[bool] = mapped_column(Bit, default=False)
    use_corp_sga: Mapped[bool] = mapped_column(Bit, default=False)
    is_combo: Mapped[bool] = mapped_column(Bit, default=False)
    basis_source: Mapped[str | None] = mapped_column(Str(20))  # 자동 집계 함수 코드
    source_kind: Mapped[str | None] = mapped_column(Code)  # 8010 원천구분 (ERP)
    sort_no: Mapped[int | None] = mapped_column(Int)
    basis_desc: Mapped[str | None] = mapped_column(NStr(200))
    is_system: Mapped[bool] = mapped_column(Bit, default=False)


class CoAllocBasisValue(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_alloc_basis_value"
    __change_log__ = True
    __table_args__ = (Index("ix_co_alloc_basis_value_unit_ym", "acc_unit_seq", "yyyymm", "basis_seq"),)
    basis_value_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int)
    yyyymm: Mapped[str] = mapped_column(YearMonth)
    basis_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_alloc_basis.basis_seq"))
    from_cc_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 공통 값
    target_kind: Mapped[str] = mapped_column(Code)  # 8007 받는 대상구분 (코스트센터·프로젝트·호기)
    to_cc_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    basis_value: Mapped[Decimal] = mapped_column(Numeric(19, 5), default=0)
    is_manual: Mapped[bool] = mapped_column(Bit, default=False)  # 프로젝트배부기준등록에서 넣은 값
    run_seq: Mapped[int | None] = mapped_column(Int)  # 자동 집계한 결산 실행


# ---------------------------------------------------------------- 6.8·6.9 배부방법


class CoAllocMethod(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_alloc_method"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("acc_unit_seq", "yyyymm", "scope", "alloc_name"),)
    method_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int)
    yyyymm: Mapped[str] = mapped_column(YearMonth)
    scope: Mapped[str] = mapped_column(Code)  # 8004 PJT·MFG·SGA
    step_no: Mapped[int | None] = mapped_column(Int)  # PJT: 1 공통→간접/직접, 2 간접→직접
    alloc_name: Mapped[str] = mapped_column(NStr(100))
    method: Mapped[str] = mapped_column(Code)  # 8008 배부방법
    sort_no: Mapped[int | None] = mapped_column(Int)


class CoAllocMethodRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_alloc_method_row"
    __change_log__ = True
    method_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_alloc_method.method_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    from_cc_seq: Mapped[int | None] = mapped_column(Int)
    cost_acct_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 모든 계정과목에 일괄적용
    basis_seq: Mapped[int | None] = mapped_column(Int)  # 자원동인법
    to_scope: Mapped[str | None] = mapped_column(Code)  # 8009 분류전체·지정목록
    to_cc_seq: Mapped[int | None] = mapped_column(Int)  # 지정법·지정목록 행
    rate: Mapped[Decimal | None] = mapped_column(Rate5)  # 지정법


# ---------------------------------------------------------------- 6.10·6.11 결산 실행·단계


class CoCloseRun(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_close_run"
    __change_log__ = True  # 실행·재실행·취소를 누가 언제 했는지 남긴다(단계 기록은 같은 키로 덮이므로)
    __table_args__ = (UniqueConstraint("acc_unit_seq", "yyyymm", "close_kind"),)
    run_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int)
    yyyymm: Mapped[str] = mapped_column(YearMonth)
    close_kind: Mapped[str] = mapped_column(Code)  # 8004 PJT·MFG·SGA
    status: Mapped[str] = mapped_column(Code)  # 8005 미실행·진행중·완료·마감
    started_at: Mapped[datetime | None] = mapped_column(DT)
    finished_at: Mapped[datetime | None] = mapped_column(DT)
    last_worker_seq: Mapped[int | None] = mapped_column(Int)
    # [자체] 결산처리·취소 중 표시(두 사람이 같은 달을 동시에 돌리지 않게). 처리 끝에 비운다. 오래된 표시는 만료로 본다
    locked_at: Mapped[datetime | None] = mapped_column(DT)
    locked_by: Mapped[int | None] = mapped_column(Int)


class CoCloseStep(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_close_step"
    __change_log__ = True
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"), primary_key=True)
    step_code: Mapped[str] = mapped_column(Str(20), primary_key=True)  # 예: T1_1_1_PRECHECK
    tab_no: Mapped[int | None] = mapped_column(Int)
    sort_no: Mapped[int | None] = mapped_column(Int)
    level: Mapped[int | None] = mapped_column(Int)  # 대분류(1)·하위(2)·세부(3)
    step_name: Mapped[str] = mapped_column(NStr(100))
    is_done: Mapped[bool] = mapped_column(Bit, default=False)
    is_error: Mapped[bool] = mapped_column(Bit, default=False)
    is_skipped: Mapped[bool] = mapped_column(Bit, default=False)
    start_time: Mapped[datetime | None] = mapped_column(DT)
    end_time: Mapped[datetime | None] = mapped_column(DT)
    result_msg: Mapped[str | None] = mapped_column(NStr(500))
    worker_seq: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.12 코스트센터별 비용 집계와 배부 결과


class CoCcCost(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_cc_cost"
    __table_args__ = (Index("ix_co_cc_cost_run_cc", "run_seq", "cc_seq"),)
    cc_cost_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"))
    cc_seq: Mapped[int] = mapped_column(Int)
    cost_acct_seq: Mapped[int] = mapped_column(Int)
    amt_kind: Mapped[str] = mapped_column(Code)  # 8006 자체발생·배부받음·배부함
    counter_cc_seq: Mapped[int | None] = mapped_column(Int)  # 배부 행의 상대
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    method_seq: Mapped[int | None] = mapped_column(Int)
    basis_value: Mapped[Decimal | None] = mapped_column(Numeric(19, 5))
    rate: Mapped[Decimal | None] = mapped_column(Rate5)
    amt: Mapped[int] = mapped_column(Amount, default=0)
    is_pjt: Mapped[bool] = mapped_column(Bit, default=False)  # 프로젝트제조비용 여부


# ---------------------------------------------------------------- 6.13 제품별 원가 (2차)


class CoItemCost(Base, CompanyMixin, AuditMixin):
    """표준 제조원가의 결과(2차). 1차에는 쓰지 않는다. 키 (`run_seq`, `item_seq`, `cost_elem`)."""

    __tablename__ = "co_item_cost"
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"), primary_key=True)
    item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    cost_elem: Mapped[str] = mapped_column(Code, primary_key=True)
    begin_wip: Mapped[int | None] = mapped_column(Amount)
    input_amt: Mapped[int | None] = mapped_column(Amount)
    semi_input_amt: Mapped[int | None] = mapped_column(Amount)
    end_wip: Mapped[int | None] = mapped_column(Amount)
    mfg_cost: Mapped[int | None] = mapped_column(Amount)
    in_qty: Mapped[Decimal | None] = mapped_column(Qty)
    unit_cost: Mapped[Decimal | None] = mapped_column(Price)


# ---------------------------------------------------------------- 6.14 프로젝트개별법 단가


class CoPjtStockPrice(Base, CompanyMixin, AuditMixin):
    """키 (`run_seq`, `item_seq`, `pool_pjt_seq`). `pool_pjt_seq` = 0이면 공용 재고 풀."""

    __tablename__ = "co_pjt_stock_price"
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"), primary_key=True)
    item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    pool_pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)
    eval_method: Mapped[str] = mapped_column(NStr(10))  # 프로젝트개별법·월총평균(상품)
    is_qty_only: Mapped[bool] = mapped_column(Bit, default=False)  # 사내제작 품목(수량관리)
    begin_qty: Mapped[Decimal | None] = mapped_column(Qty)
    begin_amt: Mapped[int | None] = mapped_column(Amount)
    in_qty: Mapped[Decimal | None] = mapped_column(Qty)
    in_amt: Mapped[int | None] = mapped_column(Amount)
    trans_in_qty: Mapped[Decimal | None] = mapped_column(Qty)
    trans_in_amt: Mapped[int | None] = mapped_column(Amount)
    prod_in_qty: Mapped[Decimal | None] = mapped_column(Qty)  # 사내제작 생산입고(금액 없음)
    out_qty: Mapped[Decimal | None] = mapped_column(Qty)
    out_amt: Mapped[int | None] = mapped_column(Amount)
    other_out_qty: Mapped[Decimal | None] = mapped_column(Qty)
    other_out_amt: Mapped[int | None] = mapped_column(Amount)
    trans_out_qty: Mapped[Decimal | None] = mapped_column(Qty)
    trans_out_amt: Mapped[int | None] = mapped_column(Amount)
    unit_price: Mapped[Decimal | None] = mapped_column(Price)
    end_qty: Mapped[Decimal | None] = mapped_column(Qty)
    end_amt: Mapped[int | None] = mapped_column(Amount)
    rounding_amt: Mapped[int | None] = mapped_column(Amount)


# ---------------------------------------------------------------- 6.15 프로젝트 원가 집계


class CoPjtCost(Base, CompanyMixin, AuditMixin):
    """한 행 = 프로젝트 × 호기 × 원가계정 × 연월 × 원천. 호기배부 행은 공통에서 빠지는 음수 행과 호기에 들어가는 양수 행 한 쌍."""

    __tablename__ = "co_pjt_cost"
    __table_args__ = (Index("ix_co_pjt_cost_ym_pjt", "yyyymm", "pjt_seq", "unit_seq", "cost_acct_seq"),)
    pjt_cost_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    run_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("co_close_run.run_seq"))  # 일일 잠정 집계면 NULL
    yyyymm: Mapped[str] = mapped_column(YearMonth)
    is_provisional: Mapped[bool] = mapped_column(Bit, default=False)
    pjt_seq: Mapped[int] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 공통
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # → pj_budget_acct. 예산구조에 없으면 NULL(기타금액)
    cost_elem: Mapped[str] = mapped_column(Code)  # 8003 재료비·노무비·경비
    cost_acct_seq: Mapped[int | None] = mapped_column(Int)
    src_kind: Mapped[str] = mapped_column(Code)  # 8013 자재출고·직접전표·코스트센터배부·호기배부
    src_cc_seq: Mapped[int | None] = mapped_column(Int)
    amt: Mapped[int] = mapped_column(Amount, default=0)


# ---------------------------------------------------------------- 6.16·6.17 호기배부기준·호기별 원가


class CoUnitAllocBasis(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_unit_alloc_basis"
    __change_log__ = True
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    apply_from: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    cost_elem: Mapped[str] = mapped_column(Code, primary_key=True)  # 8011 전체·재료비·노무비·경비
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)
    basis_kind: Mapped[str] = mapped_column(Code)  # 8012 균등·계약금액비율·직접원가비율·공수비율·지정비율
    rate: Mapped[Decimal | None] = mapped_column(Rate5)


class CoUnitCost(Base, CompanyMixin, AuditMixin):
    """키 (`run_seq`, `pjt_seq`, `unit_seq`, `cost_elem`). `unit_seq` = 0은 프로젝트 공통 잔여."""

    __tablename__ = "co_unit_cost"
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"), primary_key=True)
    yyyymm: Mapped[str] = mapped_column(YearMonth)
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)
    cost_elem: Mapped[str] = mapped_column(Code, primary_key=True)
    begin_wip: Mapped[int | None] = mapped_column(Amount)
    direct_amt: Mapped[int | None] = mapped_column(Amount)
    alloc_amt: Mapped[int | None] = mapped_column(Amount)
    alloc_basis_kind: Mapped[str | None] = mapped_column(Code)
    alloc_basis_value: Mapped[Decimal | None] = mapped_column(Numeric(19, 5))
    alloc_rate: Mapped[Decimal | None] = mapped_column(Rate5)
    cogs_rate: Mapped[Decimal | None] = mapped_column(Rate5)  # 0 또는 1 (7.7절)
    cogs_amt: Mapped[int | None] = mapped_column(Amount)
    end_wip: Mapped[int | None] = mapped_column(Amount)
    deliv_date: Mapped[date | None] = mapped_column(D)


# ---------------------------------------------------------------- 6.18 결산전표처리 내역


class CoCogsSlip(Base, CompanyMixin, AuditMixin):
    """프로젝트원가결산전표처리(5.14절)의 내역 행. 세 구분(재료비대체·프로젝트원가대체·프로젝트매출원가)을 함께 담는다."""

    __tablename__ = "co_cogs_slip"
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("co_close_run.run_seq"), primary_key=True)
    slip_kind: Mapped[str] = mapped_column(NStr(10), primary_key=True)  # 전표처리구분
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_class: Mapped[str | None] = mapped_column(Code)  # 품목자산분류. 재료비대체
    proc_desc: Mapped[str | None] = mapped_column(NStr(50))
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    cost_elem: Mapped[str | None] = mapped_column(Code)  # 프로젝트원가대체
    dr_acct_seq: Mapped[int | None] = mapped_column(Int)
    dr_amt: Mapped[int | None] = mapped_column(Amount)
    cr_acct_seq: Mapped[int | None] = mapped_column(Int)
    cr_amt: Mapped[int | None] = mapped_column(Amount)
    cc_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # → ac_slip
    slip_serl: Mapped[int | None] = mapped_column(Int)  # → ac_slip_row
    last_work_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.19 예산 대비 실적 집계


class CoPjtBudgetActual(Base, CompanyMixin, AuditMixin):
    """키 (`yyyymm`, `pjt_seq`, `budget_acct_seq`). `budget_acct_seq` = 0은 기타금액."""

    __tablename__ = "co_pjt_budget_actual"
    yyyymm: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    budget_acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)
    budget_rev: Mapped[str | None] = mapped_column(Char(2))  # 쓴 예산 차수
    budget_amt: Mapped[int | None] = mapped_column(Amount)  # 확정 최종 차수
    appro_amt: Mapped[int | None] = mapped_column(Amount)  # 품의 단계 집행(당월)
    appro_cum: Mapped[int | None] = mapped_column(Amount)  # 품의 단계 집행(누계)
    cost_amt: Mapped[int | None] = mapped_column(Amount)  # 원가 단계 집행(당월)
    cost_cum: Mapped[int | None] = mapped_column(Amount)  # 원가 단계 집행(누계)
    is_final: Mapped[bool] = mapped_column(Bit, default=False)  # 결산 확정값
    calc_at: Mapped[datetime | None] = mapped_column(DT)
    sent_at: Mapped[datetime | None] = mapped_column(DT)  # IF-PMS-07로 마지막 보낸 시각
    send_no: Mapped[int | None] = mapped_column(Int)  # [자체] IF-PMS-07 송신 순번(프로젝트별로 늘어나는 번호, 연동 계약 4.2절)


class CoPjtBudgetSend(Base, CompanyMixin, AuditMixin):
    """[자체] IF-PMS-07의 프로젝트 × 연월별 마지막 송신. 그 달의 행이 모두 없어졌을 때 빈 본문을 한 번 보내려면(받는 쪽에 옛 값이
    남지 않게) 전에 무엇을 보냈는지 알아야 한다. 행이 없어지면 행에 적어 둔 송신 순번도 사라지므로 순번도 여기에 남긴다."""

    __tablename__ = "co_pjt_budget_send"
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    yyyymm: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    send_no: Mapped[int] = mapped_column(Int)  # 마지막 송신 순번
    row_cnt: Mapped[int] = mapped_column(Int, default=0)  # 마지막으로 보낸 본문의 행 수(0이면 빈 본문을 보냈다)
    is_final: Mapped[bool] = mapped_column(Bit, default=False)
    sent_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.22 원가 마감


class CoClose(Base, CompanyMixin, AuditMixin):
    __tablename__ = "co_close"
    __change_log__ = True
    acc_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    yyyymm: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    close_kind: Mapped[str] = mapped_column(Code, primary_key=True)  # 8004 PJT·MFG·SGA
    is_closed: Mapped[bool] = mapped_column(Bit, default=False)
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    closed_by: Mapped[int | None] = mapped_column(Int)
    diff_amt: Mapped[int | None] = mapped_column(Amount)  # 마감 시점의 재무/원가 차이금액
