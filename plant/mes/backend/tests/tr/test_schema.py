"""06 6절(데이터 모델) 뼈대 시험 — tr 테이블 7개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

# 6.8절 목록 그대로
TABLES = ["tr_node", "tr_edge", "tr_sync_state", "tr_index_run", "tr_diff", "tr_case", "tr_case_item"]
AUDITED = []  # 6.0절
PKS = {
    "tr_node": ["node_seq"], "tr_edge": ["edge_seq"], "tr_sync_state": ["src_table"], "tr_index_run": ["run_seq"],
    "tr_diff": ["diff_seq"], "tr_case": ["case_seq"], "tr_case_item": ["case_seq", "line_no"],
}
UNIQUES = {
    "tr_node": ["node_kind", "node_key", "plant_seq"],
    "tr_edge": ["src_table", "src_seq", "edge_kind", "src_sub"],
    "tr_case": ["case_no"],
}


def _t(name: str) -> sa.Table:
    load_models()
    return Base.metadata.tables[name]


def _cls(table_name: str):
    for m in Base.registry.mappers:
        if m.local_table.name == table_name:
            return m.class_
    raise KeyError(table_name)


def _uniques(name: str) -> list[set[str]]:
    t = _t(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if isinstance(con, sa.UniqueConstraint)]
    sets += [{c.name} for c in t.columns if c.unique]
    return sets


def test_tables_registered():  # 06 6.8
    load_models()
    assert len(TABLES) == len(set(TABLES)) == 7
    assert set(TABLES) <= set(Base.metadata.tables)


def test_create_all_on_memory_sqlite():  # 06 6
    load_models()
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    assert set(TABLES) <= set(sa.inspect(engine).get_table_names())
    engine.dispose()


def test_common_columns():  # 06 6.0
    for name in TABLES:
        cols = set(_t(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name


def test_change_log_flags():  # 06 6.0 @audited
    load_models()
    flagged = sorted(n for n in TABLES if getattr(_cls(n), "__change_log__", False))
    assert flagged == sorted(AUDITED)


def test_primary_keys():
    for name, cols in PKS.items():
        assert [c.name for c in _t(name).primary_key.columns] == cols, name


def test_unique_constraints():
    for name, cols in UNIQUES.items():
        assert set(cols) in _uniques(name), name
