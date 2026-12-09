"""MES 02 6절(데이터 모델) 시험: 테이블 목록, 만들기, 키·고유·색인."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect

from mes.db import Base, load_models

TABLES = [  # 6.8절 목록 그대로
    "wo_plan", "wo_workorder", "wo_status_hist", "wo_recv_log", "wo_dispatch_log", "wo_proc_wc", "wo_assign",
    "wo_assign_check",
]


def _table(name: str):
    load_models()
    return Base.metadata.tables[name]


def _pk(name: str) -> list[str]:
    return [c.name for c in _table(name).primary_key.columns]


def _unique_sets(name: str) -> list[set[str]]:
    t = _table(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if con.__class__.__name__ == "UniqueConstraint"]
    sets += [{c.name for c in ix.columns} for ix in t.indexes if ix.unique]
    sets += [{c.name} for c in t.columns if c.unique]
    return sets


def test_테이블_목록이_설계서와_같다():
    load_models()
    assert len(TABLES) == 8
    missing = [t for t in TABLES if t not in Base.metadata.tables]
    assert not missing, missing


def test_메모리_SQLite에_create_all이_된다():
    load_models()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])
    assert set(TABLES) <= set(inspect(engine).get_table_names())


def test_공통_컬럼과_company_seq_없음():
    for name in TABLES:
        cols = set(_table(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name

def test_키():
    assert _pk("wo_plan") == ["plan_seq"]
    assert _pk("wo_workorder") == ["wo_seq"]
    assert _pk("wo_status_hist") == ["hist_seq"]
    assert _pk("wo_recv_log") == ["recv_seq"]
    assert _pk("wo_proc_wc") == ["proc_wc_seq"]
    assert _pk("wo_dispatch_log") == ["log_seq"]
    assert _pk("wo_assign") == ["assign_seq"]
    assert _pk("wo_assign_check") == ["check_seq"]


def test_고유():
    assert {"plant_seq", "erp_plan_no"} in _unique_sets("wo_plan")
    assert {"erp_wo_no"} in _unique_sets("wo_workorder")
    assert {"plant_seq", "proc_seq", "wc_seq"} in _unique_sets("wo_proc_wc")


def test_작업지시_색인():
    cols = [[c.name for c in ix.columns] for ix in _table("wo_workorder").indexes]
    assert ["crew_seq", "status", "sort_no"] in cols
    assert ["plan_seq", "step_no"] in cols
    assert ["ncr_no"] in cols


def test_공통_키_칸이_작업지시에_있다():
    cols = _table("wo_workorder").columns.keys()
    for c in ("pjt_no", "unit_no", "wbs_key", "sec_grade", "data_origin", "if_request_id", "erp_wo_no"):
        assert c in cols
