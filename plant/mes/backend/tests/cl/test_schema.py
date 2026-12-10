"""05 6절(데이터 모델) 뼈대 시험 — cl 테이블 5개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

# 6.8절 목록 그대로
TABLES = ["cl_gauge", "cl_calib", "cl_calib_point", "cl_oot", "cl_oot_item"]
AUDITED = ["cl_gauge"]  # 6.0절
PKS = {
    "cl_gauge": ["gauge_seq"], "cl_calib": ["calib_seq"], "cl_calib_point": ["calib_seq", "serl"],
    "cl_oot": ["oot_seq"], "cl_oot_item": ["oot_seq", "serl"],
}
UNIQUES = {"cl_gauge": ["gauge_no"]}


def _t(name: str) -> sa.Table:
    load_models()
    return Base.metadata.tables[name]


def _pk(name: str) -> list[str]:
    return [c.name for c in _t(name).primary_key.columns]


def _uniques(name: str) -> list[set[str]]:
    t = _t(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if isinstance(con, sa.UniqueConstraint)]
    sets += [{c.name} for c in t.columns if c.unique]
    sets += [{c.name for c in ix.columns} for ix in t.indexes if ix.unique]
    return sets


def test_tables_registered():  # 05 6.8
    load_models()
    assert len(TABLES) == len(set(TABLES)) == 5
    assert set(TABLES) <= set(Base.metadata.tables)


def test_create_all_on_memory_sqlite():
    load_models()
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    assert set(TABLES) <= set(sa.inspect(engine).get_table_names())
    engine.dispose()


def test_common_columns():  # 05 6.0
    for name in TABLES:
        cols = set(_t(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name


def test_audited_tables():  # 05 6.0 @audited
    load_models()
    for name in TABLES:
        flag = bool(getattr(_cls(name), "__change_log__", False))
        assert flag == (name in AUDITED), name


def _cls(name: str):
    load_models()
    for m in Base.registry.mappers:
        if m.local_table.name == name:
            return m.class_
    raise KeyError(name)


def test_keys():
    for name, key in PKS.items():
        assert _pk(name) == key, name


def test_uniques():
    for name, cols in UNIQUES.items():
        assert set(cols) in _uniques(name), name
