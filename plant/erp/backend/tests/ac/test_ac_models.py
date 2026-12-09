"""ERP 05 6.5~6.16절 회계 테이블 12개: 칸 구성, SQLite 생성, SQL Server DDL. (영업 4개는 tests/sl)"""

import pytest
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateIndex, CreateTable

from erp.db import Base, load_models

load_models()

COMMON = {"company_seq", "biz_unit_seq", "created_by", "created_at", "updated_by", "updated_at"}

# 설계서 6절의 표에 적힌 칸 (공통 칸 제외)
AC = {
    "ac_account": "acct_seq acct_code acct_name acct_class bal_side cost_type cost_acct_kind is_postable need_cust need_cc need_evidence "
                  "mgmt1_seq mgmt2_seq mgmt3_seq mgmt4_seq mgmt1_req mgmt2_req mgmt3_req mgmt4_req use_yn sort_no",
    "ac_mgmt_item": "mgmt_item_seq mgmt_name value_source use_yn",
    "ac_mgmt_item_value": "mgmt_item_seq value_seq value_code value_name parent_value_seq use_yn sort_no",
    "ac_evidence": "evidence_cd vat_kind is_electronic vat_acct_seq default_for_bill_kind",
    "ac_bank_account": "bank_acct_seq acc_unit_seq bank_name branch_name account_no deposit_kind acct_seq io_use is_default_in use_yn",
    "ac_slip_type": "slip_type_seq slip_type_name type_kind journal_method origin_program ctl_no_amt_change ctl_no_date_change "
                    "auto_approve ctl_no_edit ctl_no_delete need_appr is_close_slip is_system use_yn",
    "ac_auto_slip_cfg": "cfg_seq acc_unit_seq slip_type_seq cfg_kind acct_seq cfg_value remark",
    "ac_auto_slip_acct": "slip_type_seq serl dr_cr amt_source acct_rule acct_seq cfg_kind summary_fmt cust_source cc_source "
                         "cost_item_source evidence_source group_rule",
    "ac_slip": "slip_seq slip_no acc_unit_seq slip_unit_seq slip_type_seq acct_date dept_seq emp_seq remark dr_total cr_total "
               "is_approved approved_by approved_at acct_slip_no appr_status appr_doc_id appr_round origin_kind origin_seq close_run_seq",
    "ac_slip_row": "slip_seq serl acct_seq cost_type acct_sub_seq dr_amt cr_amt summary evidence_cd own_dept_seq cc_seq cost_item_kind "
                   "cost_item_seq pjt_seq unit_seq cust_seq currency exch_rate fc_amt due_date mgmt1_value mgmt2_value mgmt3_value "
                   "mgmt4_value origin_kind origin_seq origin_serl clear_slip_seq clear_serl",
    "ac_close": "acc_unit_seq yyyymm input_closed input_closed_at input_closed_by approve_closed approve_closed_at approve_closed_by "
                "super_closed super_closed_at super_closed_by",
    "ac_biz_close": "acc_unit_seq yyyymm biz_kind is_closed closed_at closed_by check_cnt checked_at",
}
def test_table_counts_per_section():  # 6.5~6.16 = 12
    assert len(AC) == 12
    for name in AC:
        assert name in Base.metadata.tables, name
    assert {n for n in Base.metadata.tables if n.startswith("ac_")} == set(AC)  # ac_ 접두 테이블은 이 12개뿐


@pytest.mark.parametrize("table,cols", AC.items())
def test_columns_match_design(table, cols):  # 6절 칸 이름은 설계서 글자 그대로
    have = {c.name for c in Base.metadata.tables[table].columns}
    want = set(cols.split())
    assert want <= have, f"{table}에 없는 칸: {sorted(want - have)}"
    assert have - want <= COMMON, f"{table}의 설계서에 없는 칸: {sorted(have - want - COMMON)}"


def test_keys_and_uniques():
    t = Base.metadata.tables
    pk = lambda n: [c.name for c in t[n].primary_key.columns]  # noqa: E731
    assert pk("ac_account") == ["acct_seq"] and pk("ac_slip") == ["slip_seq"] and pk("ac_slip_row") == ["slip_seq", "serl"]
    assert pk("ac_mgmt_item_value") == ["mgmt_item_seq", "value_seq"] and pk("ac_auto_slip_acct") == ["slip_type_seq", "serl"]
    assert pk("ac_evidence") == ["company_seq", "evidence_cd"]  # 6.8: 키가 (company_seq, evidence_cd)
    assert pk("ac_close") == ["acc_unit_seq", "yyyymm"] and pk("ac_biz_close") == ["acc_unit_seq", "yyyymm", "biz_kind"]

    def uniques(n):
        return {tuple(c.name for c in u.columns) for u in t[n].constraints if u.__class__.__name__ == "UniqueConstraint"}

    assert ("company_seq", "acc_unit_seq", "slip_no") in uniques("ac_slip")  # 6.13
    assert ("company_seq", "acct_code") in uniques("ac_account")  # 6.5


def test_no_foreign_key_to_other_modules():  # 02~06 테이블은 정수 칸만. 01 테이블과 자기 모듈만 외래 키
    for name in AC:
        for fk in Base.metadata.tables[name].foreign_keys:
            target = fk.column.table.name
            assert target.startswith(("da_", "hr_", "ac_")), f"{name} → {target}"


def test_change_log_flags():  # 6.16 마감과 취소 이력, 5.15 변경내역
    from erp.modules.ac import models as ac

    for cls in (ac.AcSlip, ac.AcSlipRow, ac.AcClose, ac.AcBizClose, ac.AcAccount, ac.AcSlipType):
        assert cls.__change_log__ is True, cls.__name__


def test_mssql_ddl_compiles():  # SQL Server 방언으로 DDL이 만들어진다
    d = mssql.dialect()
    ddl = {n: str(CreateTable(Base.metadata.tables[n]).compile(dialect=d)) for n in AC}
    assert "acct_name NVARCHAR(100)" in ddl["ac_account"] and "bal_side CHAR(1)" in ddl["ac_account"]
    assert "dr_amt BIGINT" in ddl["ac_slip_row"] and "acct_date DATE" in ddl["ac_slip"]
    assert "approved_at DATETIME2" in ddl["ac_slip"] and "yyyymm CHAR(6)" in ddl["ac_close"]
    assert "exch_rate NUMERIC(19, 4)" in ddl["ac_slip_row"] and "mgmt1_value NVARCHAR(100)" in ddl["ac_slip_row"]
    # 6.13: 회계전표번호도 고유. 승인 전 전표는 비어 있어 값이 있는 행만 유일(SQL Server는 NULL 하나만 허용)
    ix = next(i for i in Base.metadata.tables["ac_slip"].indexes if i.name == "uq_ac_slip_acct_slip_no")
    assert "WHERE acct_slip_no IS NOT NULL" in str(CreateIndex(ix).compile(dialect=d))


def test_created_in_sqlite(db):  # create_all이 SQLite에서 된다(conftest의 app이 이미 만들었다). 두 전표가 회계전표번호 NULL이어도 된다
    from sqlalchemy import select

    from erp.modules.ac.models import AcSlip

    from .slipkit import acct, make_slip, system_ctx
    from datetime import date

    with system_ctx(), db() as s:
        acct(s, "10100")
        a = make_slip(s, "20261201-0001", date(2026, 12, 1), [("10100", 100, 0, None, None), ("25300", 0, 100, "C00001", None)], approved=False)
        b = make_slip(s, "20261201-0002", date(2026, 12, 1), [("10100", 100, 0, None, None), ("25300", 0, 100, "C00001", None)], approved=False)
        assert a.acct_slip_no is None and b.acct_slip_no is None
        assert len(s.scalars(select(AcSlip)).all()) == 2
