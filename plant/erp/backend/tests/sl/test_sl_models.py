"""ERP 05 6.1~6.4절 영업 테이블 4개: 칸 구성, SQLite 생성, SQL Server DDL."""

import pytest
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from erp.db import Base, load_models

load_models()

COMMON = {"company_seq", "biz_unit_seq", "created_by", "created_at", "updated_by", "updated_at"}
SL = {
    "sl_estimate": "estimate_seq estimate_no rev is_current est_date est_name cust_seq local_kind emp_seq dept_seq currency exch_rate "
                   "valid_to deliv_date pjt_type_seq unit_cnt ref_pjt_seqs est_amt cost_amt profit_rate status is_confirmed "
                   "confirmed_at confirmed_by lost_reason pjt_seq sec_grade data_origin remark",
    "sl_estimate_row": "estimate_seq serl row_kind item_kind item_seq item_desc unit_label qty price amt vat_amt deliv_date "
                       "budget_acct_seq ref_cost_amt ref_unit_cnt adj_rate est_cost_amt remark",
    "sl_service": "service_seq service_no rcpt_date cust_seq pjt_seq unit_seq serial_no rcpt_type symptom cust_contact rcpt_emp_seq "
                  "proc_dept_seq proc_emp_seq wish_date deliv_date warranty_end charge_kind charge_change_reason status done_date "
                  "cost_amt sales_amt sales_vat slip_seq slip_no",
    "sl_service_hist": "service_seq serl hist_kind proc_date proc_type emp_seq content work_hours item_seq qty wh_seq price amt "
                       "charge_kind out_no out_seq out_serl remark",
}
EXTRA = {"sl_estimate": {"attach_group_seq"}, "sl_service": {"attach_group_seq"}}  # 개요 4.6절: 첨부 묶음 키(설계서 6절 표에 없음)


def test_table_counts_per_section():  # 6.1~6.4 = 4. 프로젝트 매출·청구·입금의 sl_pjt_* 는 02(pj/) 것이라 세지 않는다
    assert len(SL) == 4
    for name in SL:
        assert name in Base.metadata.tables, name
    assert {n for n in Base.metadata.tables if n.startswith("sl_") and not n.startswith("sl_pjt_")} == set(SL)


@pytest.mark.parametrize("table,cols", SL.items())
def test_columns_match_design(table, cols):  # 6절 칸 이름은 설계서 글자 그대로
    have = {c.name for c in Base.metadata.tables[table].columns}
    want = set(cols.split())
    assert want <= have, f"{table}에 없는 칸: {sorted(want - have)}"
    assert have - want <= COMMON | EXTRA.get(table, set()), f"{table}의 설계서에 없는 칸: {sorted(have - want - COMMON)}"


def test_keys_and_uniques():
    t = Base.metadata.tables
    pk = lambda n: [c.name for c in t[n].primary_key.columns]  # noqa: E731
    assert pk("sl_estimate") == ["estimate_seq"] and pk("sl_service") == ["service_seq"]
    assert pk("sl_estimate_row") == ["estimate_seq", "serl"] and pk("sl_service_hist") == ["service_seq", "serl"]
    uniques = lambda n: {tuple(c.name for c in u.columns) for u in t[n].constraints if u.__class__.__name__ == "UniqueConstraint"}  # noqa: E731
    assert ("company_seq", "estimate_no", "rev") in uniques("sl_estimate")  # 6.1
    assert ("company_seq", "service_no") in uniques("sl_service")  # 6.3


def test_no_foreign_key_to_other_modules():  # 02~06·회계 테이블은 정수 칸만(slip_seq 포함). 01 테이블과 자기 모듈만 외래 키
    for name in SL:
        for fk in Base.metadata.tables[name].foreign_keys:
            assert fk.column.table.name.startswith(("da_", "hr_", "sl_")), f"{name} → {fk.column.table.name}"


def test_mssql_ddl_compiles():
    d = mssql.dialect()
    ddl = {n: str(CreateTable(Base.metadata.tables[n]).compile(dialect=d)) for n in SL}
    assert "profit_rate NUMERIC(9, 4)" in ddl["sl_estimate"] and "est_name NVARCHAR(200)" in ddl["sl_estimate"]
    assert "qty NUMERIC(19, 5)" in ddl["sl_estimate_row"] and "price NUMERIC(19, 4)" in ddl["sl_estimate_row"]
    assert "ref_unit_cnt NUMERIC(9, 2)" in ddl["sl_estimate_row"] and "adj_rate NUMERIC(9, 4)" in ddl["sl_estimate_row"]
    assert "content NVARCHAR(2000)" in ddl["sl_service_hist"] and "work_hours NUMERIC(9, 2)" in ddl["sl_service_hist"]
    assert "rev CHAR(2)" in ddl["sl_estimate"] and "slip_no NVARCHAR(20)" in ddl["sl_service"]


def test_estimate_and_service_roundtrip(db):  # SQLite에서 만들어지고 읽힌다(2차 화면이 쓸 테이블)
    from datetime import date

    from sqlalchemy import select

    from plant_common import context as ctxmod
    from plant_common.codes import code

    from erp.modules.sl.models import SlEstimate, SlEstimateRow, SlService, SlServiceHist

    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        e = SlEstimate(estimate_no="202612090001", rev="00", is_current=True, est_date=date(2026, 12, 9), est_name="시험 견적",
                       status=code("4003", "작성", session=s), est_amt=6_000_000_000, cost_amt=5_100_000_000, profit_rate=15)
        s.add(e)
        s.flush()
        s.add(SlEstimateRow(estimate_seq=e.estimate_seq, serl=1, row_kind=code("4007", "품목", session=s),
                            item_kind=code("4008", "설명", session=s), item_desc="1호기", unit_label="1호기"))
        v = SlService(service_no="202612090001", rcpt_date=date(2026, 12, 9), status=code("4010", "접수", session=s),
                      charge_kind=code("4006", "무상", session=s))
        s.add(v)
        s.flush()
        s.add(SlServiceHist(service_seq=v.service_seq, serl=1, hist_kind=code("4009", "처리", session=s), content="점검"))
        s.flush()
        assert s.scalars(select(SlEstimate)).one().est_name == "시험 견적" and len(s.scalars(select(SlServiceHist)).all()) == 1
