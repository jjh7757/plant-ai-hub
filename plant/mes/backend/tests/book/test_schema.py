"""06 6절(데이터 모델) 뼈대 시험 — db 테이블 11개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

# 6.8절 목록 그대로
TABLES = ["db_tmpl", "db_tmpl_sec", "db_book", "db_book_sec", "db_book_item", "db_check_run", "db_check_item", "db_issue", "db_issue_file", "db_submit", "db_book_hist"]
AUDITED = ["db_tmpl", "db_tmpl_sec", "db_book"]  # 6.0절
PKS = {
    "db_tmpl": ["tmpl_seq"], "db_tmpl_sec": ["tmpl_seq", "sec_no"], "db_book": ["book_seq"], "db_book_sec": ["book_seq", "sec_no"],
    "db_book_item": ["bitem_seq"], "db_check_run": ["check_seq"], "db_check_item": ["check_seq", "line_no"],
    "db_issue": ["issue_seq"], "db_issue_file": ["issue_seq", "line_no"], "db_submit": ["submit_seq"], "db_book_hist": ["hist_seq"],
}
UNIQUES = {
    "db_tmpl": ["tmpl_cd", "rev_no"], "db_book": ["book_no"], "db_book_item": ["book_seq", "collect_key"],
    "db_issue": ["book_seq", "rev_no"],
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
    assert len(TABLES) == len(set(TABLES)) == 11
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
