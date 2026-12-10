"""프로젝트(pj)·프로젝트 매출(sl_pjt) 테이블 (ERP 02 6절 43개 + 연동 송신 기록 1개). SQLite에서 만들어지고 SQL Server 방언 DDL로 컴파일된다."""

import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.dialects import mssql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from erp.db import Base, load_models
from erp.modules.pj import models as m

# 6절 소절별 테이블 (설계서의 순서)
SECTIONS = {
    "6.2 기준정보": ["pj_type", "pj_type_tab", "pj_item_default", "pj_mh_unit", "pj_position", "pj_grade", "pj_res_rate",
                  "pj_resource", "pj_report_period", "pj_cost_item", "pj_budget_acct", "pj_budget_struct", "pj_auth",
                  "pj_super_auth", "pj_close"],
    "6.3 프로젝트와 호기": ["pj_project", "pj_contract_item", "pj_bill_cond", "pj_deliv_item", "pj_unit"],
    "6.4 WBS와 진척": ["pj_wbs", "pj_progress_report", "pj_progress_report_row"],
    "6.5 인적자원": ["pj_org", "pj_res_assign", "pj_res_actual"],
    "6.6 실행예산": ["pj_budget", "pj_budget_row"],
    "6.7 비용": ["pj_cost", "pj_cost_row"],
    "6.8 재료자원": ["pj_bom"],
    "6.9 자재출고": ["pj_mat_out_req", "pj_mat_out_req_row", "pj_mat_out", "pj_mat_out_row"],
    "6.10 매출·청구·입금": ["sl_pjt_progress_sales", "sl_pjt_invoice", "sl_pjt_invoice_row", "sl_pjt_tax_bill",
                        "sl_pjt_tax_bill_row", "sl_pjt_receipt", "sl_pjt_receipt_row", "sl_pjt_receipt_alloc"],
    "6.11 연동 송신 기록": ["pj_pms_labor_sent"],  # IF-PMS-10이 키마다 마지막으로 보낸 값(취소를 공수 0으로 보내려고 기억한다)
}
ALL = [t for ts in SECTIONS.values() for t in ts]
COMMON = {"company_seq", "created_by", "created_at", "updated_by", "updated_at"}


def _mine():
    load_models()
    return {n: t for n, t in Base.metadata.tables.items() if n.startswith(("pj_", "sl_pjt_"))}


def test_table_counts_per_section():  # 02 6절: 43개 + 연동 송신 기록 1개
    mine = _mine()
    assert {k: len(v) for k, v in SECTIONS.items()} == {
        "6.2 기준정보": 15, "6.3 프로젝트와 호기": 5, "6.4 WBS와 진척": 3, "6.5 인적자원": 3, "6.6 실행예산": 2,
        "6.7 비용": 2, "6.8 재료자원": 1, "6.9 자재출고": 4, "6.10 매출·청구·입금": 8, "6.11 연동 송신 기록": 1}
    assert len(ALL) == 44 and sorted(mine) == sorted(ALL)


def test_every_table_has_common_columns():  # 개요 4.3: 모든 테이블에 법인과 작성·수정
    for name, t in _mine().items():
        assert COMMON <= {c.name for c in t.columns}, name


def test_business_headers_have_biz_unit():  # 개요 4.3: 업무 테이블에는 사업단위도 있다
    mine = _mine()
    for n in ["pj_project", "pj_budget", "pj_cost", "pj_mat_out_req", "pj_mat_out", "sl_pjt_progress_sales", "sl_pjt_invoice",
              "sl_pjt_tax_bill", "sl_pjt_receipt", "pj_item_default", "pj_report_period", "pj_close"]:
        assert "biz_unit_seq" in mine[n].columns, n
    assert "biz_unit_seq" not in mine["pj_type"].columns


def test_composite_keys():  # 6.3: 프로젝트는 (pjt_seq, rev), 하위는 (pjt_seq, rev, serl), 6.8: BOM은 (pjt_seq, serl)
    mine = _mine()
    pk = lambda n: [c.name for c in mine[n].primary_key.columns]  # noqa: E731
    assert pk("pj_project") == ["pjt_seq", "rev"]
    for n in ("pj_contract_item", "pj_bill_cond", "pj_deliv_item"):
        assert pk(n) == ["pjt_seq", "rev", "serl"], n
    assert pk("pj_bom") == ["pjt_seq", "serl"] and pk("pj_org") == ["pjt_seq", "serl"]
    assert pk("sl_pjt_receipt_alloc") == ["rcpt_seq", "serl"] and pk("pj_type_tab") == ["type_seq", "tab_cd"]
    assert pk("pj_super_auth") == ["emp_seq"]


def test_no_foreign_key_to_other_modules():  # 다른 모듈을 가리키는 칸은 정수 칸만, 외래 키는 이 폴더 안만
    for name, t in _mine().items():
        for fk in t.foreign_keys:
            assert fk.column.table.name.startswith(("pj_", "sl_pjt_")), (name, fk.target_fullname)


def test_other_module_columns_are_plain_int():
    mine = _mine()
    for n, c in [("pj_project", "cust_seq"), ("pj_project", "cc_seq"), ("pj_project", "item_seq"), ("pj_bom", "item_seq"),
                 ("pj_mat_out_row", "lot_seq"), ("pj_mat_out_row", "wh_seq"), ("pj_cost_row", "account_seq"),
                 ("sl_pjt_tax_bill", "slip_seq"), ("pj_type", "class_s_seq"), ("pj_item_default", "routing_seq")]:
        assert mine[n].c[c].type.__class__.__name__ == "Integer" and not mine[n].c[c].foreign_keys, (n, c)


def test_types():  # 개요 4.7: 수량 5자리, 단가 4자리, 원화 정수, 코드 char(7), 연월 char(6)
    mine = _mine()
    assert str(mine["pj_bom"].c.total_qty.type) == "NUMERIC(19, 5)" and str(mine["pj_bom"].c.unit_price.type) == "NUMERIC(19, 4)"
    assert str(mine["pj_bom"].c.amt.type) == "BIGINT" and str(mine["pj_project"].c.status_cd.type) == "CHAR(7)"
    assert str(mine["pj_close"].c.close_ym.type) == "CHAR(6)" and str(mine["pj_project"].c.rev.type) == "CHAR(2)"
    assert str(mine["pj_project"].c.exch_rate.type) == "NUMERIC(9, 4)" and str(mine["sl_pjt_progress_sales"].c.applied_rate.type) == "NUMERIC(7, 2)"


def test_change_log_flags():  # 설계서가 명시한 권한 변경(S12) + 주요 마스터·확정 문서
    for cls in (m.PjAuth, m.PjSuperAuth, m.PjType, m.PjProject, m.PjBudget, m.PjClose, m.PjBudgetAcct, m.PjBudgetStruct, m.PjItemDefault):
        assert getattr(cls, "__change_log__", False), cls.__name__
    assert not getattr(m.PjBom, "__change_log__", False)


def test_mssql_ddl_compiles():  # SQL Server 방언으로 DDL이 컴파일된다
    dialect = mssql.dialect()
    for name, t in _mine().items():
        ddl = str(CreateTable(t).compile(dialect=dialect))
        assert f"CREATE TABLE {name}" in ddl, name
    bom = str(CreateTable(Base.metadata.tables["pj_bom"]).compile(dialect=dialect))
    assert "NUMERIC(19, 5)" in bom and "NVARCHAR(100)" in str(CreateTable(Base.metadata.tables["pj_project"]).compile(dialect=dialect))


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk(conn, _rec):  # noqa: ANN001
        conn.execute("PRAGMA foreign_keys=ON")

    tables = [Base.metadata.tables[n] for n in ALL]
    Base.metadata.create_all(eng, tables=tables)
    yield eng
    eng.dispose()


def test_sqlite_create_all(engine):
    assert set(inspect(engine).get_table_names()) == set(ALL)


def test_revisions_share_pjt_seq_and_fk_inside_module(engine):  # 6.3: 차수가 바뀌어도 pjt_seq는 같다. 6.1: 하위는 상위를 가리킨다
    with Session(engine) as s:
        t = m.PjType(type_name="시험유형")
        s.add(t)
        s.flush()
        for rev, cur in (("00", False), ("01", True)):
            s.add(m.PjProject(pjt_seq=1, rev=rev, is_current=cur, pjt_no="X-1", pjt_name="시험", type_seq=t.type_seq))
            s.add(m.PjContractItem(pjt_seq=1, rev=rev, serl=1, qty=1))
        s.commit()
        assert s.query(m.PjProject).filter_by(pjt_seq=1).count() == 2
        s.add(m.PjProject(pjt_seq=1, rev="01", pjt_no="X-1", pjt_name="중복", type_seq=t.type_seq))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
        s.add(m.PjTypeTab(type_seq=9999, tab_cd="CONTRACT"))  # 없는 유형
        with pytest.raises(IntegrityError):
            s.flush()


def test_unique_rules(engine):  # 6.3 호기 순번, 6.4 WBS 키, 6.6 실행예산 차수
    with Session(engine) as s:
        s.add_all([m.PjUnit(pjt_seq=1, unit_order=1), m.PjBudget(pjt_seq=1, rev=0, budget_no="B1")])
        s.commit()
        s.add(m.PjUnit(pjt_seq=1, unit_order=1))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
        s.add(m.PjBudget(pjt_seq=1, rev=0, budget_no="B2"))
        with pytest.raises(IntegrityError):
            s.flush()
