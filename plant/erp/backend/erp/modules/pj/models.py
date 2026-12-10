"""프로젝트(pj)와 프로젝트 매출·청구·입금(sl_pjt) 테이블 — ERP 02 6절 43개.

| 소절 | 테이블 수 |
|---|---|
| 6.2 기준정보 | 15 |
| 6.3 프로젝트와 호기 | 5 |
| 6.4 WBS와 진척 | 3 |
| 6.5 인적자원 | 3 |
| 6.6 실행예산 | 2 |
| 6.7 비용 | 2 |
| 6.8 재료자원 | 1 |
| 6.9 자재출고 | 4 |
| 6.10 매출·청구·입금 | 8 |

- 테이블·칸 이름은 설계서 글자 그대로다. 2차 화면용 테이블과 칸도 모두 둔다.
- 다른 모듈(01 `da_*`·`hr_*`, 03·04·05·06)을 가리키는 칸은 정수 칸만 두고 외래 키를 걸지 않는다.
  이 폴더 안의 머리·명세, 기준과 하위 행(키가 한 칸인 것)만 외래 키를 건다. 프로젝트(`pj_project`)는 키가 (`pjt_seq`, `rev`)라
  다른 테이블이 `pjt_seq`만으로 가리키므로 외래 키를 걸 수 없다(개요 4.2절).
- 구현에서 정한 것(설계서가 비웠거나 다른 곳의 결정과 맞춘 것):
  * 등급·출처는 설계서가 `sec_grade_cd`·`data_origin_cd`(char(7))로 적었으나 구현 공통 지시 4절 7항이 정수 `sec_grade`·`data_origin`으로 정했다.
  * `guid`(작업 키 `wbs_key`)는 04·03·품질 모듈이 쓰는 `varchar(36)`(하이픈 있는 소문자 문자열)로 둔다. SQLite와 SQL Server에서 같은 값으로 맞는다.
  * `pj_project.attach_group_seq`는 설계서 6.3절 표에 없으나 S15의 첨부파일관리 탭과 개요 4.6절이 요구해 더했다.
  * `pjt_seq`는 차수가 바뀌어도 같은 값이라 (`pjt_seq`, `rev`) 복합 키의 앞 칸이다. 자동 증가를 쓸 수 없어
    `services.new_pjt_seq()`가 최대값 + 1을 준다.
  * 비어 있을 수 있는 칸이 걸린 유일성(`pj_resource.emp_seq`, 프로젝트번호·프로젝트명)은 SQL Server가 NULL을 같은 값으로 보거나
    차수마다 값이 겹치므로 DB 제약으로 걸지 않고 색인만 둔다. 저장 처리가 검사한다.
  * 번호 칸(`…_no`)은 항상 채워지므로 법인 안에서 유일하게 건다.
  * 변경 이력(`__change_log__`): 설계서가 명시한 것은 권한 변경(S12 `pj_auth`, `pj_super_auth`)뿐이다. 나머지는 01 7.8절의 "주요 마스터"와
    확정·마감을 따라 유형·품목생성기본값·예산과목·예산구조·마감·프로젝트·실행예산에 켠다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import (
    Amount, Bit, Char, Code, D, DT, Int, NStr, NText, Price, Qty, SmallInt, Str, YearMonth,
)

from ...db import Base

Rate4 = Numeric(9, 4)  # 설계서 `rate`: 환율·비율·실적가중치
Pct = Numeric(7, 2)  # 설계서 `pct`: 백분율
Guid = Str(36)  # 설계서 `guid`(작업 키). 위 설명 참고

_NO = Str(20)  # 문서 번호


def _pk(autoincrement: bool = False):
    return mapped_column(Int, primary_key=True, autoincrement=autoincrement)


def _flag(default: bool = False):
    return mapped_column(Bit, default=default)


# ================================================================ 6.2 기준정보 (15)


class PjType(Base, CompanyMixin, AuditMixin):
    """프로젝트유형(템플릿)."""

    __tablename__ = "pj_type"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "type_name"),)
    type_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    type_name: Mapped[str] = mapped_column(NStr(100))
    sales_basis_cd: Mapped[str | None] = mapped_column(Code)  # 7001
    bill_basis_cd: Mapped[str | None] = mapped_column(Code)  # 7002
    inv_sales_point_cd: Mapped[str | None] = mapped_column(Code)  # 7006. 매출인식기준·청구기준에서 계산해 저장
    cogs_point_cd: Mapped[str | None] = mapped_column(Code)  # 7007. 비울 수 있다
    cc_class_cd: Mapped[str | None] = mapped_column(Code)  # 06의 코드(8001)
    cc_cost_kind_cd: Mapped[str | None] = mapped_column(Code)  # 06의 코드
    item_gen_cd: Mapped[str | None] = mapped_column(Code)  # 7008
    class_s_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item_class(소분류)
    type_item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item(유형 품목)
    mh_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_mh_unit.mh_unit_seq"))
    auto_no_yn: Mapped[bool] = _flag()
    ext_key_rule_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_ext_key_rule
    no_initial: Mapped[str | None] = mapped_column(NStr(10))
    inspect_sales_yn: Mapped[bool] = _flag()
    cc_unused_yn: Mapped[bool] = _flag()
    unit_mgmt_yn: Mapped[bool] = _flag()
    summary: Mapped[str | None] = mapped_column(NStr(500))
    is_unused: Mapped[bool] = _flag()


class PjTypeTab(Base, CompanyMixin, AuditMixin):
    """유형별 탭 구성. `tab_cd`: CONTRACT, DELIVERY, BILLING, UNIT, ATTACH, NOTE, MGMT, PROGRESS."""

    __tablename__ = "pj_type_tab"
    type_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_type.type_seq"), primary_key=True)
    tab_cd: Mapped[str] = mapped_column(Str(20), primary_key=True)
    tab_desc: Mapped[str | None] = mapped_column(NStr(100))
    use_yn: Mapped[bool] = _flag()
    is_locked: Mapped[bool] = _flag()


class PjItemDefault(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """품목생성기본값. (사업단위, 자산분류, 소분류) 유일."""

    __tablename__ = "pj_item_default"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "biz_unit_seq", "asset_seq", "class_s_seq"),)
    item_default_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    asset_seq: Mapped[int] = mapped_column(Int)  # 01 da_item_asset
    class_s_seq: Mapped[int] = mapped_column(Int)  # 01 da_item_class(소분류)
    stock_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit. create_item에 기준단위로 넘긴다
    item_status_cd: Mapped[str | None] = mapped_column(Code)  # 01 1105
    in_out_cd: Mapped[str | None] = mapped_column(Code)  # 01 1106
    lot_yn: Mapped[bool] = _flag()
    vat_kind_cd: Mapped[str | None] = mapped_column(Code)  # 01 1108
    vat_type_cd: Mapped[str | None] = mapped_column(Code)  # 01 1109
    sale_vat_incl_yn: Mapped[bool] = _flag()
    pur_vat_incl_yn: Mapped[bool] = _flag()
    routing_seq: Mapped[int | None] = mapped_column(Int)  # 04 pd_routing_type
    is_unused: Mapped[bool] = _flag()


class PjMhUnit(Base, CompanyMixin, AuditMixin):
    """공수단위. 기준단위로 바꾼 공수 = 공수 × 환산분자 ÷ 환산분모."""

    __tablename__ = "pj_mh_unit"
    mh_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    unit_name: Mapped[str] = mapped_column(NStr(30))
    conv_num: Mapped[object] = mapped_column(Qty, default=1)
    conv_den: Mapped[object] = mapped_column(Qty, default=1)  # 0 불가
    is_base: Mapped[bool] = _flag()  # 하나만 1
    is_unused: Mapped[bool] = _flag()


class PjPosition(Base, CompanyMixin, AuditMixin):
    __tablename__ = "pj_position"
    position_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    position_name: Mapped[str] = mapped_column(NStr(50))
    short_name: Mapped[str | None] = mapped_column(NStr(20))
    summary: Mapped[str | None] = mapped_column(NStr(200))
    is_unused: Mapped[bool] = _flag()


class PjGrade(Base, CompanyMixin, AuditMixin):
    __tablename__ = "pj_grade"
    grade_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    grade_name: Mapped[str] = mapped_column(NStr(50))
    summary: Mapped[str | None] = mapped_column(NStr(200))
    is_unused: Mapped[bool] = _flag()


class PjResRate(Base, CompanyMixin, AuditMixin):
    """인적자원 단가표. 변경기준일마다 `rate_rev`가 1씩 오른다."""

    __tablename__ = "pj_res_rate"
    __table_args__ = (UniqueConstraint("company_seq", "apply_from", "position_seq", "grade_seq", "curr_cd"),)
    rate_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    apply_from: Mapped[date] = mapped_column(D)
    rate_rev: Mapped[int] = mapped_column(Int, default=1)
    position_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_position.position_seq"))
    grade_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_grade.grade_seq"))
    curr_cd: Mapped[str | None] = mapped_column(Code)
    unit_price: Mapped[object] = mapped_column(Price, default=0)
    price_mh_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_mh_unit.mh_unit_seq"))


class PjResource(Base, CompanyMixin, AuditMixin):
    """인적자원. 내부자원이면 `emp_seq` 필수·한 사원에 한 줄(저장 처리가 검사한다)."""

    __tablename__ = "pj_resource"
    __table_args__ = (Index("ix_pj_resource_emp", "emp_seq"),)
    res_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    is_internal: Mapped[bool] = _flag(True)
    emp_seq: Mapped[int | None] = mapped_column(Int)  # 01 hr_emp
    res_name: Mapped[str] = mapped_column(NStr(50))
    res_kind_cd: Mapped[str | None] = mapped_column(Code)  # 7012
    grade_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_grade.grade_seq"))
    position_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_position.position_seq"))
    mgmt_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    work_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust. 외부자원의 소속 협력사
    contract_from: Mapped[date | None] = mapped_column(D)
    contract_to: Mapped[date | None] = mapped_column(D)
    curr_cd: Mapped[str | None] = mapped_column(Code)
    std_price: Mapped[object | None] = mapped_column(Price)
    price_mh_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_mh_unit.mh_unit_seq"))
    is_stopped: Mapped[bool] = _flag()
    note: Mapped[str | None] = mapped_column(NStr(200))


class PjReportPeriod(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """진척보고 주기. 차수명 `2026-49W`(주차), `YYYY-MM`+`M`(월차), `YYYY-n`+`P`(순차)."""

    __tablename__ = "pj_report_period"
    __table_args__ = (UniqueConstraint("company_seq", "biz_unit_seq", "period_kind_cd", "period_name"),)
    period_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    period_kind_cd: Mapped[str] = mapped_column(Code)  # 7013
    period_name: Mapped[str] = mapped_column(Str(20))
    from_date: Mapped[date] = mapped_column(D)
    to_date: Mapped[date] = mapped_column(D)


class PjCostItem(Base, CompanyMixin, AuditMixin):
    """비용항목(2차 화면)."""

    __tablename__ = "pj_cost_item"
    cost_item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    type_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_type.type_seq"))  # 비우면 공통
    cost_item_name: Mapped[str] = mapped_column(NStr(50))
    account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account
    mgmt_item_cd: Mapped[str | None] = mapped_column(Str(20))  # 05의 관리항목 코드
    mgmt_sub_cd: Mapped[str | None] = mapped_column(Str(20))
    summary: Mapped[str | None] = mapped_column(NStr(100))
    evid_cd: Mapped[str | None] = mapped_column(Code)  # 05의 코드
    use_yn: Mapped[bool] = _flag(True)
    sort_no: Mapped[int | None] = mapped_column(Int)


class PjBudgetAcct(Base, CompanyMixin, AuditMixin):
    """예산관리항목: 1레벨 예산분류, 2레벨 예산과목."""

    __tablename__ = "pj_budget_acct"
    __change_log__ = True
    budget_acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acct_name: Mapped[str] = mapped_column(NStr(50))
    parent_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_budget_acct.budget_acct_seq"))  # 1레벨이면 비움
    acct_level: Mapped[int] = mapped_column(SmallInt, default=1)  # 1 또는 2
    progress_sales_yn: Mapped[bool] = _flag()  # 2레벨에서만 뜻이 있다
    sort_no: Mapped[int | None] = mapped_column(Int)
    is_unused: Mapped[bool] = _flag()


class PjBudgetStruct(Base, CompanyMixin, AuditMixin):
    """예산구조(2레벨 예산과목 ← 원가계정과목). 원가계정은 회사 안에서 한 과목 아래에만 둔다."""

    __tablename__ = "pj_budget_struct"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "account_seq"),)
    struct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    budget_acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_budget_acct.budget_acct_seq"))
    account_seq: Mapped[int] = mapped_column(Int)  # 05 ac_account
    sort_no: Mapped[int | None] = mapped_column(Int)


class PjAuth(Base, CompanyMixin, AuditMixin):
    """프로젝트권한. (pjt_seq, emp_seq) 유일. `grant_kind`: 수동 / 자동(확정 때 책임자·PM)."""

    __tablename__ = "pj_auth"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("pjt_seq", "emp_seq"),)
    auth_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)  # 01 hr_emp. pj_resource에 연결된 사원만
    grant_kind: Mapped[str | None] = mapped_column(Str(10))
    granted_by: Mapped[int | None] = mapped_column(Int)
    granted_at: Mapped[datetime | None] = mapped_column(DT)


class PjSuperAuth(Base, CompanyMixin, AuditMixin):
    """프로젝트 슈퍼 권한. 모든 프로젝트에 등록·조회 권한이 있다."""

    __tablename__ = "pj_super_auth"
    __change_log__ = True
    emp_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)  # 01 hr_emp
    granted_by: Mapped[int | None] = mapped_column(Int)
    granted_at: Mapped[datetime | None] = mapped_column(DT)
    note: Mapped[str | None] = mapped_column(NStr(200))


class PjClose(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트마감. 사업단위 × 연월마다 `마감`과 `공수마감`."""

    __tablename__ = "pj_close"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "biz_unit_seq", "close_ym"),)
    close_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    close_ym: Mapped[str] = mapped_column(YearMonth)
    is_closed: Mapped[bool] = _flag()
    is_mh_closed: Mapped[bool] = _flag()
    closed_by: Mapped[int | None] = mapped_column(Int)  # 마지막 변경
    closed_at: Mapped[datetime | None] = mapped_column(DT)


# ================================================================ 6.3 프로젝트와 호기 (5)


class PjProject(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트(차수별). `pjt_seq`는 차수가 바뀌어도 같고 현재 차수는 `is_current = 1`인 한 줄이다."""

    __tablename__ = "pj_project"
    __change_log__ = True
    __table_args__ = (
        Index("ix_pj_project_no", "pjt_no"),  # 현재 차수 안에서 유일 — 저장 처리가 검사한다
        Index("ix_pj_project_name", "pjt_name"),
        Index("ix_pj_project_cur", "pjt_seq", "is_current"),
    )
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    rev: Mapped[str] = mapped_column(Char(2), primary_key=True)  # `00`부터
    is_current: Mapped[bool] = _flag(True)
    rev_reason: Mapped[str | None] = mapped_column(NStr(200))
    pjt_no: Mapped[str] = mapped_column(Str(30))
    pjt_name: Mapped[str] = mapped_column(NStr(100))
    type_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_type.type_seq"))
    sales_basis_cd: Mapped[str | None] = mapped_column(Code)  # 유형에서 복사
    bill_basis_cd: Mapped[str | None] = mapped_column(Code)
    cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust. 매출처
    dom_exp_cd: Mapped[str | None] = mapped_column(Code)  # 내외구분
    plan_from: Mapped[date | None] = mapped_column(D)
    plan_to: Mapped[date | None] = mapped_column(D)
    contract_from: Mapped[date | None] = mapped_column(D)
    contract_to: Mapped[date | None] = mapped_column(D)
    write_date: Mapped[date | None] = mapped_column(D)
    contract_date: Mapped[date | None] = mapped_column(D)
    resp_emp_seq: Mapped[int | None] = mapped_column(Int)  # 01 hr_emp
    resp_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    pm_emp_seq: Mapped[int | None] = mapped_column(Int)  # 01 hr_emp
    curr_cd: Mapped[str | None] = mapped_column(Code)
    exch_rate: Mapped[object | None] = mapped_column(Rate4)
    pjt_amt: Mapped[object | None] = mapped_column(Price)  # 계약품목 계약금액 합계
    stock_amt: Mapped[object | None] = mapped_column(Price)
    nonstock_amt: Mapped[object | None] = mapped_column(Price)
    related_pjt_seq: Mapped[int | None] = mapped_column(Int)
    estimate_seq: Mapped[int | None] = mapped_column(Int)  # 05 sl_estimate. 관련활동(원천 견적)
    warranty_months: Mapped[int | None] = mapped_column(Int)  # 2차. 05의 서비스접수가 읽는다
    unit_count: Mapped[int | None] = mapped_column(Int)
    status_cd: Mapped[str | None] = mapped_column(Code)  # 7003
    is_confirmed: Mapped[bool] = _flag()
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    done_date: Mapped[date | None] = mapped_column(D)  # 완료·중단 처리
    done_by: Mapped[int | None] = mapped_column(Int)
    done_note: Mapped[str | None] = mapped_column(NStr(200))
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item. 대표품명·대표품번(프로젝트 품목)
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_cost_center. 활동센터
    sec_grade: Mapped[int | None] = mapped_column(Int)  # 개요 4.6절
    data_origin: Mapped[int | None] = mapped_column(Int)
    appr_status: Mapped[str | None] = mapped_column(Code)  # 개요 4.5절. 2차
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(SmallInt)
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 설계서 6.3절 표에 없으나 S15 첨부 탭이 쓴다
    note: Mapped[str | None] = mapped_column(NStr(500))


class PjContractItem(Base, CompanyMixin, AuditMixin):
    """계약품목(차수별). `serl`은 차수를 넘어 이어진다."""

    __tablename__ = "pj_contract_item"
    pjt_seq: Mapped[int] = _pk()
    rev: Mapped[str] = mapped_column(Char(2), primary_key=True)
    serl: Mapped[int] = _pk()
    line_kind: Mapped[str | None] = mapped_column(NStr(4))  # 품목 / 설명
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item. 구분이 설명이면 비움
    item_text: Mapped[str | None] = mapped_column(NStr(200))
    spec: Mapped[str | None] = mapped_column(NStr(100))
    qty_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    unit_seq: Mapped[int | None] = mapped_column(Int)  # pj_unit
    qty: Mapped[object | None] = mapped_column(Qty)
    price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_price: Mapped[object | None] = mapped_column(Price)
    krw_amt: Mapped[int | None] = mapped_column(Amount)
    krw_vat_amt: Mapped[int | None] = mapped_column(Amount)
    krw_total_amt: Mapped[int | None] = mapped_column(Amount)
    stock_mgmt_yn: Mapped[bool] = _flag()


class PjBillCond(Base, CompanyMixin, AuditMixin):
    """청구조건(차수별). 후속 문서는 `from_kind = 'PJBIL'`로 가리킨다."""

    __tablename__ = "pj_bill_cond"
    pjt_seq: Mapped[int] = _pk()
    rev: Mapped[str] = mapped_column(Char(2), primary_key=True)
    serl: Mapped[int] = _pk()
    contract_serl: Mapped[int | None] = mapped_column(Int)  # 계약품목 행
    bill_kind_cd: Mapped[str | None] = mapped_column(Code)  # 7004
    bill_plan_date: Mapped[date | None] = mapped_column(D)
    collect_plan_date: Mapped[date | None] = mapped_column(D)
    bill_rate: Mapped[object | None] = mapped_column(Pct)
    bill_amt: Mapped[object | None] = mapped_column(Price)
    bill_vat: Mapped[object | None] = mapped_column(Price)
    bill_total: Mapped[object | None] = mapped_column(Price)
    krw_bill_amt: Mapped[int | None] = mapped_column(Amount)
    krw_bill_vat: Mapped[int | None] = mapped_column(Amount)
    krw_bill_total: Mapped[int | None] = mapped_column(Amount)
    bill_desc: Mapped[str | None] = mapped_column(NStr(200))
    progress_cd: Mapped[str | None] = mapped_column(Code)  # 작성 / 완료 (1018)
    delay_reason: Mapped[str | None] = mapped_column(NStr(200))  # S44
    delay_plan_date: Mapped[date | None] = mapped_column(D)


class PjDelivItem(Base, CompanyMixin, AuditMixin):
    """납품품목(차수별). 후속 문서는 `from_kind = 'PJDELV'`로 가리킨다."""

    __tablename__ = "pj_deliv_item"
    pjt_seq: Mapped[int] = _pk()
    rev: Mapped[str] = mapped_column(Char(2), primary_key=True)
    serl: Mapped[int] = _pk()
    deliv_kind_cd: Mapped[str | None] = mapped_column(Code)  # 7005
    deliv_plan_date: Mapped[date | None] = mapped_column(D)
    inspect_plan_date: Mapped[date | None] = mapped_column(D)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    spec: Mapped[str | None] = mapped_column(NStr(100))
    qty_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    unit_seq: Mapped[int | None] = mapped_column(Int)  # pj_unit
    qty: Mapped[object | None] = mapped_column(Qty)
    non_sales_yn: Mapped[bool] = _flag()  # 매출대상외
    price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_price: Mapped[object | None] = mapped_column(Price)
    krw_amt: Mapped[int | None] = mapped_column(Amount)
    deliv_qty: Mapped[object | None] = mapped_column(Qty, default=0)  # 기납품수량. 거래명세서·매출대상외출고 누계
    progress_cd: Mapped[str | None] = mapped_column(Code)  # 미진행 / 진행중 / 완료 (1019)
    delay_reason: Mapped[str | None] = mapped_column(NStr(200))  # 2차
    delay_plan_date: Mapped[date | None] = mapped_column(D)


class PjUnit(Base, CompanyMixin, AuditMixin):
    """호기(프로젝트의 호기 품목). (pjt_seq, unit_order) 유일."""

    __tablename__ = "pj_unit"
    __table_args__ = (UniqueConstraint("pjt_seq", "unit_order"),)
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    unit_order: Mapped[int] = mapped_column(Int)  # 1부터
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item. 호기 품목
    unit_no: Mapped[str | None] = mapped_column(Str(40))  # `프로젝트번호-NN`. 품목의 품번과 같다
    unit_name: Mapped[str | None] = mapped_column(NStr(100))  # "프로젝트명 N호기"
    spec: Mapped[str | None] = mapped_column(NStr(100))
    deliv_plan_date: Mapped[date | None] = mapped_column(D)
    is_delivered: Mapped[bool] = _flag()
    deliv_date: Mapped[date | None] = mapped_column(D)
    inv_seq: Mapped[int | None] = mapped_column(Int)  # 납품 처리한 거래명세서 행 sl_pjt_invoice_row
    inv_serl: Mapped[int | None] = mapped_column(Int)
    created_rev: Mapped[str | None] = mapped_column(Char(2))  # 호기를 만든 프로젝트 차수
    note: Mapped[str | None] = mapped_column(NStr(200))


# ================================================================ 6.4 WBS와 진척 (3, PMS에서 받음)


class PjWbs(Base, CompanyMixin, AuditMixin):
    """WBS. (pjt_seq, wbs_key) 유일. 다른 문서의 `wbs_key`가 이것을 가리킨다."""

    __tablename__ = "pj_wbs"
    __table_args__ = (UniqueConstraint("pjt_seq", "wbs_key"),)
    wbs_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    wbs_key: Mapped[str] = mapped_column(Guid)  # PMS 작업 키
    parent_key: Mapped[str | None] = mapped_column(Guid)
    wbs_order: Mapped[str | None] = mapped_column(Str(30))  # `1.2.3`
    wbs_name: Mapped[str | None] = mapped_column(NStr(200))
    task_type: Mapped[str | None] = mapped_column(Str(10))  # STAGE / 모듈 / TASK
    task_flag: Mapped[str | None] = mapped_column(NStr(10))  # 주요 / Key / 비움
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 받은 호기번호로 찾은 pj_unit
    unit_no_recv: Mapped[str | None] = mapped_column(Str(40))  # 받은 호기번호 원문
    plan_from: Mapped[date | None] = mapped_column(D)
    plan_to: Mapped[date | None] = mapped_column(D)
    plan_days: Mapped[int | None] = mapped_column(Int)
    weight: Mapped[object | None] = mapped_column(Rate4)  # 실적가중치
    plan_mh: Mapped[object | None] = mapped_column(Qty)  # 계획공수(ManDay). PMS가 보내지 않으면 비움
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    is_leaf: Mapped[bool] = _flag()
    is_deleted: Mapped[bool] = _flag()  # PMS에서 지웠지만 ERP 문서가 참조 중
    baseline_no: Mapped[str | None] = mapped_column(Str(20))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class PjProgressReport(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """진척보고 머리. (pjt_seq, period_seq) 유일."""

    __tablename__ = "pj_progress_report"
    __table_args__ = (UniqueConstraint("pjt_seq", "period_seq"),)
    report_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    period_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_report_period.period_seq"))
    report_date: Mapped[date | None] = mapped_column(D)
    reporter_emp_seq: Mapped[int | None] = mapped_column(Int)  # 01 hr_emp. PMS 승인자 사번으로 찾은 사원
    plan_rate: Mapped[object | None] = mapped_column(Pct)
    prog_rate: Mapped[object | None] = mapped_column(Pct)
    achv_rate: Mapped[object | None] = mapped_column(Pct)
    current_stage: Mapped[str | None] = mapped_column(NStr(100))
    summary_text: Mapped[str | None] = mapped_column(NText)  # ERP에서 적는다
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 01의 첨부 묶음(주간보고서첨부)
    recv_at: Mapped[datetime | None] = mapped_column(DT)
    is_closed: Mapped[bool] = _flag()  # IF-PMS-05 마감 통지를 받았다. 마감 통지가 그 차수의 최종 값이다(연동 계약 4.2절)


class PjProgressReportRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "pj_progress_report_row"
    report_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_progress_report.report_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    wbs_key: Mapped[str | None] = mapped_column(Guid)
    is_done: Mapped[bool] = _flag()
    plan_rate: Mapped[object | None] = mapped_column(Pct)
    prog_rate: Mapped[object | None] = mapped_column(Pct)
    achv_rate: Mapped[object | None] = mapped_column(Pct)
    act_from: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)
    note: Mapped[str | None] = mapped_column(NStr(200))


# ================================================================ 6.5 인적자원 (3)


class PjOrg(Base, CompanyMixin, AuditMixin):
    """수행조직(2차 화면). (pjt_seq, res_seq) 유일."""

    __tablename__ = "pj_org"
    __table_args__ = (UniqueConstraint("pjt_seq", "res_seq"),)
    pjt_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    res_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_resource.res_seq"))
    grade_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_grade.grade_seq"))
    position_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_position.position_seq"))
    curr_cd: Mapped[str | None] = mapped_column(Code)
    exch_rate: Mapped[object | None] = mapped_column(Rate4)
    plan_mh: Mapped[object | None] = mapped_column(Qty)  # 유형의 할당공수단위
    unit_price: Mapped[object | None] = mapped_column(Price)
    price_mh_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_mh_unit.mh_unit_seq"))
    amt: Mapped[int | None] = mapped_column(Amount)  # 7.4절
    budget_acct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_budget_acct.budget_acct_seq"))
    note: Mapped[str | None] = mapped_column(NStr(200))


class PjResAssign(Base, CompanyMixin, AuditMixin):
    """인적자원 월별 배정(2차 화면). (pjt_seq, res_seq, assign_ym) 유일."""

    __tablename__ = "pj_res_assign"
    __table_args__ = (UniqueConstraint("pjt_seq", "res_seq", "assign_ym"),)
    assign_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    res_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_resource.res_seq"))
    assign_ym: Mapped[str] = mapped_column(YearMonth)
    assign_mh: Mapped[object | None] = mapped_column(Qty)


class PjResActual(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """인적자원 실적(월별, 호기별. 2차 화면). (res, pjt, unit, wbs, ym) 유일 — 호기·WBS가 비면 호기 공통."""

    __tablename__ = "pj_res_actual"
    __table_args__ = (UniqueConstraint("res_seq", "pjt_seq", "unit_seq", "wbs_key", "work_ym"),)
    actual_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    res_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_resource.res_seq"))
    pjt_seq: Mapped[int] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # pj_unit. 비우면 호기 공통
    wbs_key: Mapped[str | None] = mapped_column(Guid)
    work_ym: Mapped[str] = mapped_column(YearMonth)
    work_from: Mapped[date | None] = mapped_column(D)  # 월 1일
    work_to: Mapped[date | None] = mapped_column(D)  # 말일
    work_mh: Mapped[object | None] = mapped_column(Qty)
    mh_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_mh_unit.mh_unit_seq"))
    work_note: Mapped[str | None] = mapped_column(NStr(200))
    is_approved: Mapped[bool] = _flag()
    appr_date: Mapped[date | None] = mapped_column(D)
    appr_mh: Mapped[object | None] = mapped_column(Qty)
    appr_note: Mapped[str | None] = mapped_column(NStr(200))
    appr_by: Mapped[int | None] = mapped_column(Int)


# ================================================================ 6.6 실행예산 (2)


class PjBudget(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """실행예산 머리(차수별). 결재 연동 문서 `PjtBudget`의 원천."""

    __tablename__ = "pj_budget"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("pjt_seq", "rev"), UniqueConstraint("company_seq", "budget_no"))
    budget_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    rev: Mapped[int] = mapped_column(Int, default=0)  # 0부터
    is_current: Mapped[bool] = _flag(True)  # 최종 차수
    budget_no: Mapped[str] = mapped_column(_NO)
    rev_reason: Mapped[str | None] = mapped_column(NStr(200))
    write_date: Mapped[date | None] = mapped_column(D)
    writer_emp_seq: Mapped[int | None] = mapped_column(Int)  # 01 hr_emp
    write_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    contract_amt: Mapped[int | None] = mapped_column(Amount)  # 작성 당시 프로젝트금액(원화)
    total_amt: Mapped[int | None] = mapped_column(Amount)  # 예산신청합계금액
    status_cd: Mapped[str | None] = mapped_column(Code)  # 작성 / 확정 (7003의 001·002)
    is_confirmed: Mapped[bool] = _flag()
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    appr_status: Mapped[str | None] = mapped_column(Code)  # 개요 4.5절
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(SmallInt)
    note: Mapped[str | None] = mapped_column(NStr(500))


class PjBudgetRow(Base, CompanyMixin, AuditMixin):
    """실행예산 과목별. (budget_seq, budget_acct_seq) 유일."""

    __tablename__ = "pj_budget_row"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("budget_seq", "budget_acct_seq"),)
    budget_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_budget.budget_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    budget_acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_budget_acct.budget_acct_seq"))  # 2레벨
    req_amt: Mapped[int | None] = mapped_column(Amount, default=0)
    calc_kind: Mapped[str | None] = mapped_column(NStr(4))  # 계산 / 입력
    note: Mapped[str | None] = mapped_column(NStr(200))


# ================================================================ 6.7 비용 (2, 2차 화면)


class PjCost(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트비용 머리."""

    __tablename__ = "pj_cost"
    __table_args__ = (UniqueConstraint("company_seq", "cost_no"),)
    cost_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    cost_no: Mapped[str] = mapped_column(_NO)
    write_date: Mapped[date | None] = mapped_column(D)
    writer_emp_seq: Mapped[int | None] = mapped_column(Int)
    write_dept_seq: Mapped[int | None] = mapped_column(Int)
    contra_account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account
    cost_total: Mapped[int | None] = mapped_column(Amount)
    vat_total: Mapped[int | None] = mapped_column(Amount)
    total_amt: Mapped[int | None] = mapped_column(Amount)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip
    slip_no: Mapped[str | None] = mapped_column(_NO)
    note: Mapped[str | None] = mapped_column(NStr(500))


class PjCostRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "pj_cost_row"
    cost_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_cost.cost_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Guid)
    cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust
    evid_cd: Mapped[str | None] = mapped_column(Code)
    cost_item_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_cost_item.cost_item_seq"))
    account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account
    cost_kind_cd: Mapped[str | None] = mapped_column(Code)  # 제조 / 판관
    cost_amt: Mapped[int | None] = mapped_column(Amount)
    vat_yn: Mapped[bool] = _flag()
    vat_account_seq: Mapped[int | None] = mapped_column(Int)
    vat_amt: Mapped[int | None] = mapped_column(Amount)
    mgmt_item_val: Mapped[str | None] = mapped_column(NStr(50))
    mgmt_sub_val: Mapped[str | None] = mapped_column(NStr(50))
    summary: Mapped[str | None] = mapped_column(NStr(200))
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_cost_center. 프로젝트의 활동센터


# ================================================================ 6.8 재료자원 (1)


class PjBom(Base, CompanyMixin, AuditMixin):
    """프로젝트 재료자원(BOM). 다른 문서는 `from_kind='PJBOM'`, `from_seq=pjt_seq`, `from_serl=serl`."""

    __tablename__ = "pj_bom"
    __table_args__ = (UniqueConstraint("pjt_seq", "bom_level"),)
    pjt_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    bom_level: Mapped[str] = mapped_column(Str(30))  # `1.1.2`
    parent_serl: Mapped[int | None] = mapped_column(Int)
    std_item_yn: Mapped[bool] = _flag()
    proc_cd: Mapped[str | None] = mapped_column(Code)  # 7010
    asset_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item_asset
    class_s_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item_class(소분류)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    spec: Mapped[str | None] = mapped_column(NStr(100))
    pur_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    base_qty: Mapped[object | None] = mapped_column(Qty)
    make_cnt: Mapped[object | None] = mapped_column(Qty)
    spare_qty: Mapped[object | None] = mapped_column(Qty)
    total_qty: Mapped[object | None] = mapped_column(Qty)  # 7.7절
    unit_price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[int | None] = mapped_column(Amount)
    budget_acct_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_budget_acct.budget_acct_seq"))
    unit_seq: Mapped[int | None] = mapped_column(Int)  # pj_unit. 비우면 프로젝트 공통
    reg_kind_cd: Mapped[str | None] = mapped_column(Code)  # 7009
    del_yn: Mapped[bool] = _flag()
    mod_yn: Mapped[bool] = _flag()
    check_yn: Mapped[bool] = _flag()
    change_note: Mapped[str | None] = mapped_column(NStr(300))
    in_req_date: Mapped[date | None] = mapped_column(D)
    out_req_date: Mapped[date | None] = mapped_column(D)
    progress_qty: Mapped[object | None] = mapped_column(Qty, default=0)  # 재료자원 진행수량 갱신 처리가 쓴다
    progress_cd: Mapped[str | None] = mapped_column(Code)  # 미진행 / 진행중 / 완료 (1019)
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # 재료자원가져오기의 원천
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    dwg_url1: Mapped[str | None] = mapped_column(NStr(500))
    dwg_url2: Mapped[str | None] = mapped_column(NStr(500))
    note: Mapped[str | None] = mapped_column(NStr(200))


# ================================================================ 6.9 자재출고 (4)


class PjMatOutReq(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """출고·반품 요청 머리. `req_kind`: 출고요청 / 반품요청."""

    __tablename__ = "pj_mat_out_req"
    __table_args__ = (UniqueConstraint("company_seq", "req_no"),)
    req_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    req_no: Mapped[str] = mapped_column(_NO)
    req_kind: Mapped[str] = mapped_column(NStr(6))
    req_date: Mapped[date | None] = mapped_column(D)
    req_emp_seq: Mapped[int | None] = mapped_column(Int)
    req_dept_seq: Mapped[int | None] = mapped_column(Int)
    note: Mapped[str | None] = mapped_column(NStr(500))


class PjMatOutReqRow(Base, CompanyMixin, AuditMixin):
    __tablename__ = "pj_mat_out_req_row"
    req_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_mat_out_req.req_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Guid)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    qty_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    wh_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_wh
    req_qty: Mapped[object | None] = mapped_column(Qty)
    done_qty: Mapped[object | None] = mapped_column(Qty, default=0)  # 출고(반품) 누계
    progress_cd: Mapped[str | None] = mapped_column(Code)  # 미진행 / 진행중 / 완료 (1019)
    is_stopped: Mapped[bool] = _flag()
    wo_seq: Mapped[int | None] = mapped_column(Int)  # 04 pd_workorder
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # 입고 행(PUIN 또는 04 생산입고 행), PJBOM, 원 출고 행
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    note: Mapped[str | None] = mapped_column(NStr(200))


class PjMatOut(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """자재출고·반품 머리. 출고구분 `out_kind_cd`(7011)."""

    __tablename__ = "pj_mat_out"
    __table_args__ = (UniqueConstraint("company_seq", "out_no"),)
    out_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    out_no: Mapped[str] = mapped_column(_NO)
    out_date: Mapped[date | None] = mapped_column(D)
    emp_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    out_kind_cd: Mapped[str | None] = mapped_column(Code)  # 7011
    outsrc_cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust. 사급출고일 때 외주처
    note: Mapped[str | None] = mapped_column(NStr(500))


class PjMatOutRow(Base, CompanyMixin, AuditMixin):
    """자재출고·반품 명세. 저장하면 04의 수불 기록 처리로 `PJOUT`(출고)·`PJRET`(반품) 원장 한 줄을 남긴다."""

    __tablename__ = "pj_mat_out_row"
    out_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_mat_out.out_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Guid)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    wh_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_wh
    qty_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    qty: Mapped[object | None] = mapped_column(Qty)  # 반품도 양수. 구분은 머리의 출고구분
    base_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    base_qty: Mapped[object | None] = mapped_column(Qty)
    lot_seq: Mapped[int | None] = mapped_column(Int)  # 04 lg_lot
    wo_seq: Mapped[int | None] = mapped_column(Int)  # 04 pd_workorder
    is_valued: Mapped[bool] = _flag(True)  # 평가대상. 저장 때 01 da_item.is_valued를 읽어 넣는다
    out_price: Mapped[object | None] = mapped_column(Price)  # 06의 출고 단가 되쓰기 처리가 채운다
    out_amt: Mapped[int | None] = mapped_column(Amount)
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # 출고요청 행, 입고 행, 납품품목 행(PJDELV), 원 출고 행
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    mes_notice_seq: Mapped[int | None] = mapped_column(Int)  # IF-MES-09 통지 순번
    note: Mapped[str | None] = mapped_column(NStr(200))


# ================================================================ 6.10 매출·청구·입금 (8)


class SlPjtProgressSales(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """예산진행률 매출(2차 화면). (pjt_seq, sales_ym) 유일."""

    __tablename__ = "sl_pjt_progress_sales"
    __table_args__ = (UniqueConstraint("pjt_seq", "sales_ym"), Index("ix_sl_pjt_progress_sales_no", "sales_no"))
    prog_sales_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    sales_ym: Mapped[str] = mapped_column(YearMonth)
    budget_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_budget.budget_seq"))  # 쓴 실행예산 차수
    contract_amt: Mapped[int | None] = mapped_column(Amount)
    budget_amt: Mapped[int | None] = mapped_column(Amount)  # 진행률매출여부 과목 합
    prev_cost_cum: Mapped[int | None] = mapped_column(Amount)
    prev_rate: Mapped[object | None] = mapped_column(Pct)
    month_cost: Mapped[int | None] = mapped_column(Amount)  # 06 co_pjt_cost에서
    cost_cum: Mapped[int | None] = mapped_column(Amount)
    sys_rate: Mapped[object | None] = mapped_column(Pct)  # 시스템 계산 진행률
    applied_rate: Mapped[object | None] = mapped_column(Pct)  # 사용자가 고친 값
    month_sales: Mapped[int | None] = mapped_column(Amount)
    cum_sales: Mapped[int | None] = mapped_column(Amount)
    remain_sales: Mapped[int | None] = mapped_column(Amount)
    sales_no: Mapped[str | None] = mapped_column(_NO)
    sales_date: Mapped[date | None] = mapped_column(D)  # 월말
    is_processed: Mapped[bool] = _flag()
    is_confirmed: Mapped[bool] = _flag()
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip
    slip_no: Mapped[str | None] = mapped_column(_NO)


class SlPjtInvoice(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 거래명세서 머리. `over_credit_yn`은 쓰지 않으며 늘 0이다(여신한도를 만들지 않음)."""

    __tablename__ = "sl_pjt_invoice"
    __table_args__ = (UniqueConstraint("company_seq", "inv_no"),)
    inv_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    inv_no: Mapped[str] = mapped_column(_NO)
    inv_date: Mapped[date | None] = mapped_column(D)
    local_cd: Mapped[str | None] = mapped_column(Code)
    cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust
    emp_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    out_kind_cd: Mapped[str | None] = mapped_column(Code)  # 05의 코드(정상판매)
    consign_cd: Mapped[str | None] = mapped_column(Code)
    sales_point_cd: Mapped[str | None] = mapped_column(Code)  # 7006
    is_shipped: Mapped[bool] = _flag()  # 출고확인
    shipped_at: Mapped[datetime | None] = mapped_column(DT)
    shipped_by: Mapped[int | None] = mapped_column(Int)
    curr_cd: Mapped[str | None] = mapped_column(Code)
    exch_rate: Mapped[object | None] = mapped_column(Rate4)
    sales_amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_sales_amt: Mapped[int | None] = mapped_column(Amount)
    krw_vat_amt: Mapped[int | None] = mapped_column(Amount)
    krw_total_amt: Mapped[int | None] = mapped_column(Amount)
    vat_account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account
    ar_account_seq: Mapped[int | None] = mapped_column(Int)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip. 출고매출 전표
    slip_no: Mapped[str | None] = mapped_column(_NO)
    over_credit_yn: Mapped[bool] = _flag()
    over_disc_yn: Mapped[bool] = _flag()
    note: Mapped[str | None] = mapped_column(NStr(500))


class SlPjtInvoiceRow(Base, CompanyMixin, AuditMixin):
    """거래명세서 명세. 원천은 `PJDELV`(pjt_seq, 납품품목 serl). 출고하면 04의 수불 `SLINV`가 남는다."""

    __tablename__ = "sl_pjt_invoice_row"
    inv_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_pjt_invoice.inv_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    sale_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    std_price: Mapped[object | None] = mapped_column(Price)
    price: Mapped[object | None] = mapped_column(Price)
    qty: Mapped[object | None] = mapped_column(Qty)
    vat_incl_yn: Mapped[bool] = _flag()
    amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_amt: Mapped[int | None] = mapped_column(Amount)
    krw_vat_amt: Mapped[int | None] = mapped_column(Amount)
    krw_total_amt: Mapped[int | None] = mapped_column(Amount)
    base_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    base_qty: Mapped[object | None] = mapped_column(Qty)
    wh_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_wh
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # PJDELV, pjt_seq, 납품품목 serl
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    billed_qty: Mapped[object | None] = mapped_column(Qty, default=0)  # 세금계산서로 넘어간 수량


class SlPjtTaxBill(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 세금계산서 머리(청구·매출). `bill_kind`: 청구 / 매출."""

    __tablename__ = "sl_pjt_tax_bill"
    __table_args__ = (UniqueConstraint("company_seq", "bill_no"),)
    bill_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    bill_kind: Mapped[str] = mapped_column(NStr(4))
    bill_no: Mapped[str] = mapped_column(_NO)
    bill_date: Mapped[date | None] = mapped_column(D)
    local_cd: Mapped[str | None] = mapped_column(Code)
    bill_cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust. 기본값 프로젝트 매출처
    bill_type_cd: Mapped[str | None] = mapped_column(Code)  # 05의 코드
    sales_kind_cd: Mapped[str | None] = mapped_column(Code)  # 프로젝트매출
    collect_plan_date: Mapped[date | None] = mapped_column(D)
    emp_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    supplier_biz_no: Mapped[str | None] = mapped_column(Str(20))
    receipt_type: Mapped[str | None] = mapped_column(NStr(2))  # 영수 / 청구
    evid_cd: Mapped[str | None] = mapped_column(Code)
    book_no: Mapped[str | None] = mapped_column(Str(10))
    book_seq: Mapped[str | None] = mapped_column(Str(10))
    curr_cd: Mapped[str | None] = mapped_column(Code)
    exch_rate: Mapped[object | None] = mapped_column(Rate4)
    sales_amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_sales_amt: Mapped[int | None] = mapped_column(Amount)
    krw_vat_amt: Mapped[int | None] = mapped_column(Amount)
    krw_total_amt: Mapped[int | None] = mapped_column(Amount)
    contra_account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account. 청구
    settle_account_seq: Mapped[int | None] = mapped_column(Int)  # 청구. 납품기준이면 선수금, 예산투입진행률이면 미수금
    vat_account_seq: Mapped[int | None] = mapped_column(Int)
    received_amt: Mapped[int | None] = mapped_column(Amount, default=0)  # 누계입금액. 입금 배분 합
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip
    slip_no: Mapped[str | None] = mapped_column(_NO)
    print_date_yn: Mapped[bool] = _flag()
    print_supplier_yn: Mapped[bool] = _flag()
    note: Mapped[str | None] = mapped_column(NStr(500))


class SlPjtTaxBillRow(Base, CompanyMixin, AuditMixin):
    """세금계산서 명세. 원천은 `PJBIL`(청구조건) 또는 `SLINV`(거래명세서 행)."""

    __tablename__ = "sl_pjt_tax_bill_row"
    bill_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_pjt_tax_bill.bill_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_item
    sale_unit_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_unit
    base_unit_seq: Mapped[int | None] = mapped_column(Int)
    base_qty: Mapped[object | None] = mapped_column(Qty)
    std_price: Mapped[object | None] = mapped_column(Price)
    price: Mapped[object | None] = mapped_column(Price)
    qty: Mapped[object | None] = mapped_column(Qty)
    vat_rate: Mapped[object | None] = mapped_column(Pct)
    vat_incl_yn: Mapped[bool] = _flag()
    amt: Mapped[object | None] = mapped_column(Price)
    vat_amt: Mapped[object | None] = mapped_column(Price)
    total_amt: Mapped[object | None] = mapped_column(Price)
    krw_amt: Mapped[int | None] = mapped_column(Amount)
    krw_vat_amt: Mapped[int | None] = mapped_column(Amount)
    sales_account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account. 매출일 때
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # PJBIL 또는 SLINV
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)


class SlPjtReceipt(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 입금 머리. 차액(`diff_amt`)이 0이어야 저장한다."""

    __tablename__ = "sl_pjt_receipt"
    __table_args__ = (UniqueConstraint("company_seq", "rcpt_no"),)
    rcpt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    rcpt_no: Mapped[str] = mapped_column(_NO)
    rcpt_date: Mapped[date | None] = mapped_column(D)
    payer_cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust. 수금처. 기본값 프로젝트 매출처
    emp_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    is_advance: Mapped[bool] = _flag()  # 선수금
    contra_account_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_account
    curr_cd: Mapped[str | None] = mapped_column(Code)
    exch_rate: Mapped[object | None] = mapped_column(Rate4)
    rcpt_amt: Mapped[object | None] = mapped_column(Price)
    krw_rcpt_amt: Mapped[int | None] = mapped_column(Amount)
    bill_amt: Mapped[object | None] = mapped_column(Price)  # 세금계산서금액. 배분 합
    krw_bill_amt: Mapped[int | None] = mapped_column(Amount)
    diff_amt: Mapped[object | None] = mapped_column(Price)
    krw_diff_amt: Mapped[int | None] = mapped_column(Amount)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip
    slip_no: Mapped[str | None] = mapped_column(_NO)
    note: Mapped[str | None] = mapped_column(NStr(500))


class SlPjtReceiptRow(Base, CompanyMixin, AuditMixin):
    """입금내역(입금 수단). 계좌번호는 화면에서 뒤 4자리만 보인다."""

    __tablename__ = "sl_pjt_receipt_row"
    rcpt_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_pjt_receipt.rcpt_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    rcpt_kind_cd: Mapped[str | None] = mapped_column(Code)  # 05의 사용자정의코드(계정 연결)
    amt: Mapped[object | None] = mapped_column(Price)
    krw_amt: Mapped[int | None] = mapped_column(Amount)
    bank_branch: Mapped[str | None] = mapped_column(NStr(50))
    account_no: Mapped[str | None] = mapped_column(Str(30))
    note_no: Mapped[str | None] = mapped_column(Str(30))  # 어음번호
    note_bank: Mapped[str | None] = mapped_column(NStr(50))
    due_date: Mapped[date | None] = mapped_column(D)
    issue_date: Mapped[date | None] = mapped_column(D)
    issuer: Mapped[str | None] = mapped_column(NStr(50))
    endorser: Mapped[str | None] = mapped_column(NStr(50))
    notice: Mapped[str | None] = mapped_column(NStr(100))
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SlPjtReceiptAlloc(Base, CompanyMixin, AuditMixin):
    """입금 배분(세금계산서별 금회입금액)."""

    __tablename__ = "sl_pjt_receipt_alloc"
    rcpt_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_pjt_receipt.rcpt_seq"), primary_key=True)
    serl: Mapped[int] = _pk()
    bill_seq: Mapped[int] = mapped_column(Int, ForeignKey("sl_pjt_tax_bill.bill_seq"))
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 세금계산서의 대표 프로젝트
    this_amt: Mapped[object | None] = mapped_column(Price)
    this_krw_amt: Mapped[int | None] = mapped_column(Amount)


# ================================================================ IF-PMS-10 송신 기록 (구현에서 더한 표)


class IfPmsLaborSent(Base, CompanyMixin, AuditMixin):
    """IF-PMS-10 실적공수로 마지막에 보낸 값(연동 키 한 건마다 한 줄). 설계서 6절에 없는 구현 표다.

    "전에 보낸 키가 이번에 없으면 공수 0으로 보낸다"를 하려면 전에 무엇을 보냈는지 알아야 하는데, 대기열 본문은 30일 뒤 정리되므로
    이 표에 남긴다. 이름이 `pj_`로 시작하지 않는 것은 02 6절의 43개 표(`pj_`·`sl_pjt_`)와 섞이지 않게 하려는 것이다.
    취소해서 0으로 보낸 키는 `mh = 0`으로 남겨 두고, 그 키가 다시 생기면 그때 다시 보낸다. `send_seq`는 프로젝트별로 늘어나는 송신 순번이다.
    """

    __tablename__ = "pj_pms_labor_sent"
    __table_args__ = (UniqueConstraint("pjt_seq", "work_date", "emp_no", "task_key", "src"), Index("ix_pj_pms_labor_sent_pjt", "pjt_seq", "ym"))
    sent_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    ym: Mapped[str] = mapped_column(YearMonth)
    work_date: Mapped[date] = mapped_column(D)
    emp_no: Mapped[str] = mapped_column(Str(20))
    task_key: Mapped[str] = mapped_column(Str(36), default="")  # 작업 키가 없으면 빈 글
    src: Mapped[str] = mapped_column(NStr(20))  # 인적자원실적 / MES 노무실적
    mh: Mapped[object] = mapped_column(Qty, default=0)
    unit_no: Mapped[str | None] = mapped_column(Str(40))
    dept_cd: Mapped[str | None] = mapped_column(Str(10))
    is_confirmed: Mapped[bool] = _flag()
    send_seq: Mapped[int] = mapped_column(Int, default=0)
