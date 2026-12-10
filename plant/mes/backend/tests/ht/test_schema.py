"""04 6.7절(PWHT) 뼈대 시험 — ht 테이블 4개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

HT_TABLES = ["ht_charge", "ht_charge_item", "ht_tc", "ht_charge_log"]  # 6.8절


def _t(name: str) -> sa.Table:
    load_models()
    return Base.metadata.tables[name]


def test_ht_tables_registered():  # 04 6.8
    load_models()
    assert set(HT_TABLES) <= set(Base.metadata.tables)
    assert {n for n in Base.metadata.tables if n.startswith("ht_")} == set(HT_TABLES)


def test_create_all_on_memory_sqlite():  # 04 6.7
    load_models()
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    assert set(HT_TABLES) <= set(sa.inspect(engine).get_table_names())
    engine.dispose()


def test_common_columns():  # 04 6.0
    for name in HT_TABLES:
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= set(_t(name).columns.keys()), name


def test_keys_and_unique():  # 04 6.7
    assert [c.name for c in _t("ht_charge").primary_key.columns] == ["charge_seq"]
    assert [c.name for c in _t("ht_charge_item").primary_key.columns] == ["ci_seq"]
    assert [c.name for c in _t("ht_tc").primary_key.columns] == ["tc_seq"]
    assert [c.name for c in _t("ht_charge_log").primary_key.columns] == ["log_seq"]
    assert _t("ht_charge").c.charge_no.unique


def test_nullability_and_types():  # 04 6.7
    c = _t("ht_charge").c
    assert c.auto_ok.nullable and c.judge.nullable and not c.status.nullable
    assert c.status.type.length == 7
    assert not c.tgt_temp_min_c.nullable and c.tgt_rate_from_c.nullable
    assert c.furnace_gauge_no.type.length == 30
