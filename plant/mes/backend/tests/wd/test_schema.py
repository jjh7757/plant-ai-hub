"""04 6절(데이터 모델) 뼈대 시험 — wd 테이블 26개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

# 6.8절 목록 그대로
WD_TABLES = [
    "wd_pno_map", "wd_pqr", "wd_wps", "wd_wps_rev", "wd_wps_combo", "wd_wps_layer", "wd_wps_change",  # WPS·PQR 7
    "wd_welder", "wd_wpq", "wd_qual_state", "wd_welder_log", "wd_qual_hist",  # 용접사 5
    "wd_consumable", "wd_cons_issue", "wd_cons_dry",  # 용접재료 3
    "wd_joint_type", "wd_joint_type_nde", "wd_weldmap", "wd_joint", "wd_joint_nde", "wd_joint_hist",  # 이음 6
    "wd_fitup", "wd_weld", "wd_weld_pass", "wd_weld_edit", "wd_repair",  # 용접 기록·보수 5
]
AUDITED = ["wd_pno_map", "wd_joint_type", "wd_joint_type_nde", "wd_consumable", "wd_welder"]  # 6.0절


def _t(name: str) -> sa.Table:
    load_models()
    return Base.metadata.tables[name]


def _pk(name: str) -> list[str]:
    return [c.name for c in _t(name).primary_key.columns]


def _uniques(name: str) -> list[set[str]]:
    t = _t(name)
    sets = [{c.name for c in con.columns} for con in t.constraints if isinstance(con, sa.UniqueConstraint)]
    sets += [{c.name} for c in t.columns if c.unique]
    return sets


def _indexes(name: str) -> list[list[str]]:
    return [[c.name for c in ix.columns] for ix in _t(name).indexes]


def test_wd_tables_registered():  # 04 6.8
    load_models()
    assert len(WD_TABLES) == len(set(WD_TABLES)) == 26
    assert set(WD_TABLES) <= set(Base.metadata.tables)


def test_create_all_on_memory_sqlite():  # 04 6
    load_models()
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    assert set(WD_TABLES) <= set(sa.inspect(engine).get_table_names())
    engine.dispose()


def test_common_columns():  # 04 6.0
    for name in WD_TABLES:
        cols = set(_t(name).columns.keys())
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= cols, name
        assert "company_seq" not in cols, name


def test_change_log_flags():  # 04 6.0 @audited
    load_models()
    flagged = sorted(
        t.name for t in Base.metadata.tables.values()
        if t.name.startswith("wd_") and getattr(_cls(t.name), "__change_log__", False)
    )
    assert flagged == sorted(AUDITED)


def _cls(table_name: str):
    for m in Base.registry.mappers:
        if m.local_table.name == table_name:
            return m.class_
    raise KeyError(table_name)


def test_primary_keys():  # 04 6.2~6.6
    assert _pk("wd_pno_map") == ["pno_seq"]
    assert _pk("wd_pqr") == ["pqr_seq"]
    assert _pk("wd_wps_rev") == ["wps_rev_seq"]
    assert _pk("wd_qual_state") == ["welder_seq", "process"]
    assert _pk("wd_welder_log") == ["log_seq"]
    assert _pk("wd_joint_type_nde") == ["jt_seq", "sort_no"]
    assert _pk("wd_joint") == ["joint_seq"]
    assert _pk("wd_weld_pass") == ["pass_seq"]
    assert _pk("wd_weld_edit") == ["edit_seq"]


def test_unique_constraints():  # 04 6.2~6.6
    assert {"material"} in _uniques("wd_pno_map")
    assert {"pqr_no"} in _uniques("wd_pqr")
    assert {"wps_no"} in _uniques("wd_wps")
    assert {"wps_seq", "rev_no"} in _uniques("wd_wps_rev")
    assert {"wps_rev_seq", "combo_no"} in _uniques("wd_wps_combo")
    assert {"wps_rev_seq", "layer_kind"} in _uniques("wd_wps_layer")
    assert {"worker_seq"} in _uniques("wd_welder")
    assert {"stamp_no"} in _uniques("wd_welder")
    assert {"wpq_no"} in _uniques("wd_wpq")
    assert {"item_seq"} in _uniques("wd_consumable")
    assert {"jt_abbr"} in _uniques("wd_joint_type")
    assert {"wo_seq"} in _uniques("wd_weldmap")
    assert {"joint_no"} in _uniques("wd_joint")
    assert {"joint_seq", "repair_rev"} in _uniques("wd_repair")


def test_indexes():  # 04 6.5 wd_joint, 6.6 wd_weld_pass
    ix = _indexes("wd_joint")
    for cols in (["wo_seq", "is_void", "status"], ["map_seq"], ["base_a_seq"], ["base_b_seq"], ["pwht_charge_seq"]):
        assert cols in ix
    ix = _indexes("wd_weld_pass")
    for cols in (["welder_seq", "start_at"], ["result_seq"], ["tag_seq"]):
        assert cols in ix


def test_types():  # 04 6.0 형식
    assert _t("wd_cons_issue").c.qty_issued.type.scale == 5  # 수량 소수 5자리
    assert _t("wd_pqr").c.thk_mm.type.precision == 9 and _t("wd_pqr").c.thk_mm.type.scale == 2
    assert _t("wd_joint").c.status.type.length == 7  # 코드 char(7)
    assert _t("wd_weldmap").c.wbs_key.type.length == 36
    assert _t("wd_pqr").c.od_mm.nullable and not _t("wd_pqr").c.thk_mm.nullable
