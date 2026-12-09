"""MES 03 6절(데이터 모델) 시험: 테이블 목록, 만들기, 키·고유·색인."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect

from mes.db import Base, load_models

TABLES = [  # 6.8절 목록 그대로
    "mt_issue", "mt_issue_log",
    "mt_idtag", "mt_cut", "mt_piece",
    "mt_input", "mt_prod_lot",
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
    assert len(TABLES) == 7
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
    assert _pk("mt_issue") == ["issue_seq"]
    assert _pk("mt_issue_log") == ["log_seq"]
    assert _pk("mt_idtag") == ["tag_seq"]
    assert _pk("mt_cut") == ["cut_seq"]
    assert _pk("mt_piece") == ["piece_seq"]
    assert _pk("mt_input") == ["input_seq"]
    assert _pk("mt_prod_lot") == ["prod_lot_seq"]


def test_고유():
    assert {"erp_out_no", "erp_out_serl"} in _unique_sets("mt_issue")
    assert {"tag_no"} in _unique_sets("mt_idtag")
    assert {"piece_no"} in _unique_sets("mt_piece")
    assert {"lot_no"} in _unique_sets("mt_prod_lot")


def test_투입_색인():
    cols = [[c.name for c in ix.columns] for ix in _table("mt_input").indexes]
    for want in (["wo_seq", "status"], ["result_seq"], ["piece_seq"], ["prod_lot_seq"], ["lot_no"]):
        assert want in cols
