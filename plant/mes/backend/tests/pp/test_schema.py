"""MES 03 6절(데이터 모델) 시험: 테이블 목록, 만들기, 키·고유·색인."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect

from mes.db import Base, load_models

TABLES = [  # 6.8절 목록 그대로
    "pp_result", "pp_result_worker", "pp_result_hist",
    "pp_stop", "pp_call", "pp_event",
    "pp_panel_map", "pp_term_wo",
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
    assert _pk("pp_result") == ["result_seq"]
    assert _pk("pp_result_worker") == ["result_seq", "serl"]
    assert _pk("pp_result_hist") == ["hist_seq"]
    assert _pk("pp_stop") == ["stop_seq"]
    assert _pk("pp_call") == ["call_seq"]
    assert _pk("pp_event") == ["event_seq"]
    assert _pk("pp_panel_map") == ["map_seq"]
    assert _pk("pp_term_wo") == ["term_seq"]


def test_고유():
    assert {"result_no"} in _unique_sets("pp_result")
    assert {"plant_seq", "proc_seq", "slot"} in _unique_sets("pp_panel_map")


def test_패널_고유는_사용중인_행에만_걸린다():
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    load_models()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["pp_panel_map"]])
    row = "INSERT INTO pp_panel_map (plant_seq, proc_seq, slot, panel_cd, owner_doc, sort_no, use_yn, created_by, created_at, updated_by, updated_at) VALUES (1, 1, :s, :p, :o, 0, :u, 0, 0, 0, 0)"
    with Session(engine) as s:
        s.execute(text("PRAGMA foreign_keys=OFF"))
        s.execute(text(row), {"s": "3508001", "p": "PP_CUT", "o": "03", "u": 0})
        s.execute(text(row), {"s": "3508001", "p": "WD_WELD", "o": "04", "u": 0})  # 둘 다 미사용: 허용
        s.execute(text(row), {"s": "3508001", "p": "HT_PWHT", "o": "04", "u": 1})
        try:
            s.execute(text(row), {"s": "3508001", "p": "QI_NDE", "o": "05", "u": 1})
        except Exception as e:  # IntegrityError
            assert "UNIQUE" in str(e).upper()
        else:
            raise AssertionError("사용 중인 같은 자리가 둘 들어갔다")


def test_실적_복사_칸():
    cols = _table("pp_result").columns.keys()
    for c in ("pjt_no", "unit_no", "wbs_key", "sec_grade", "data_origin", "term_seq", "plant_seq"):
        assert c in cols

def test_변경이력_표시():
    assert getattr(Base.metadata.tables["pp_panel_map"], "name") == "pp_panel_map"
    from mes.modules.pp.models import PpPanelMap

    assert PpPanelMap.__change_log__ is True
