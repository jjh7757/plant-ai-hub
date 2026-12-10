"""05 6절(데이터 모델) 뼈대 시험 — nc 테이블 4개. conftest 픽스처에 기대지 않는다."""

from __future__ import annotations

import datetime

import sqlalchemy as sa

from mes.db import Base, load_models

NOW = datetime.datetime(2027, 1, 1, 9, 0)

# 6.8절 목록 그대로
TABLES = ["nc_ncr", "nc_ncr_target", "nc_consent", "nc_ncr_hist"]
AUDITED = []  # 6.0절
PKS = {
    "nc_ncr": ["ncr_seq"], "nc_ncr_target": ["ncr_seq", "serl"], "nc_consent": ["consent_seq"],
    "nc_ncr_hist": ["hist_seq"],
}
UNIQUES = {"nc_ncr": ["ncr_no"]}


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
    assert len(TABLES) == len(set(TABLES)) == 4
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


def test_draft_allows_null_ncr_no_many_times():  # 초안은 ncr_no NULL, 여러 건 가능
    engine = sa.create_engine("sqlite://")
    load_models()
    Base.metadata.create_all(engine)
    t = _t("nc_ncr")
    row = dict(
        plant_seq=1, detail_step="5515001", drafted_by=1, drafted_at=NOW, wo_seq=1, proc_seq=1,
        found_via="5517001", target_text="x", content="y", defect_type_seq=1, qty=1,
        sec_grade="1511001", data_origin="1512001", created_by=1, created_at=NOW,
        updated_by=1, updated_at=NOW,
    )
    with engine.begin() as c:
        c.execute(sa.insert(t), [row, row])
        c.execute(sa.insert(t), [{**row, "ncr_no": "NCR-2027-0001"}])
    with engine.begin() as c:
        try:
            c.execute(sa.insert(t), [{**row, "ncr_no": "NCR-2027-0001"}])
            raise AssertionError("ncr_no 고유가 걸려야 한다")
        except sa.exc.IntegrityError:
            pass
    engine.dispose()
