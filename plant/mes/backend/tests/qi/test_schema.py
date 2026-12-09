"""05 6절(데이터 모델) 뼈대 시험 — qi 테이블 21개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import sqlalchemy as sa

from mes.db import Base, load_models

# 6.8절 목록 그대로
TABLES = [
    "qi_itp_tpl", "qi_itp_tpl_act", "qi_itp", "qi_itp_act", "qi_itp_point_run", "qi_itp_rev",
    "qi_trv", "qi_trv_sign", "qi_req", "qi_req_target", "qi_notice", "qi_witness",
    "qi_insp", "qi_insp_item", "qi_insp_gauge", "qi_nde", "qi_nde_joint", "qi_hydro", "qi_hydro_step",
    "qi_insp_log", "qi_inspector_cert",
]
AUDITED = ["qi_itp_tpl", "qi_itp_tpl_act", "qi_witness", "qi_inspector_cert"]  # 6.0절
PKS = {
    "qi_itp_tpl": ["tpl_seq"], "qi_itp_rev": ["itp_seq", "rev_no"], "qi_trv": ["itp_seq"],
    "qi_req_target": ["req_seq", "joint_seq"], "qi_insp_item": ["insp_seq", "insp_item_seq"],
    "qi_insp_gauge": ["insp_seq", "gauge_seq"], "qi_nde": ["insp_seq"],
    "qi_nde_joint": ["insp_seq", "joint_seq", "repair_rev"], "qi_hydro": ["insp_seq"],
    "qi_hydro_step": ["insp_seq", "step_no"], "qi_insp_log": ["log_seq"], "qi_insp": ["insp_seq"],
}
UNIQUES = {
    "qi_itp_tpl": ["tpl_cd", "rev_no"], "qi_itp_tpl_act": ["tpl_seq", "sort_no"],
    "qi_itp": ["itp_no"], "qi_itp_act": ["itp_seq", "sort_no"],
    "qi_itp_point_run": ["act_seq", "insp_party", "wo_seq"], "qi_req": ["req_no"], "qi_insp": ["insp_no"],
}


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
    assert len(TABLES) == len(set(TABLES)) == 21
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


def test_itp_plan_unique():  # qi_itp 고유 plan_seq
    assert {"plan_seq"} in _uniques("qi_itp")
