"""04 6.2~6.4절(ex 8개)(그룹웨어 04) 테이블 시험: 목록·이름, 키, 유일, 형식, 공통 칸, 변경 기록 표시."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from plant_common.db import Database

from gw.db import Base, load_models

TABLES = ["ex_doc_map", "ex_map_field", "ex_draft", "ex_open_log", "ex_draft_reject", "ex_link", "ex_event", "ex_reply"]
PREFIX = 'ex_'


@pytest.fixture()
def mem():
    """seed 없이 스키마만 만든 메모리 DB. 세션 블록 공장을 돌려준다."""
    database = Database("sqlite://")
    Base.metadata.create_all(database.engine)
    yield database.session
    database.dispose()


def _t(name):
    load_models()
    return Base.metadata.tables[name]


def _pk(name):
    return [c.name for c in _t(name).primary_key.columns]


def _uniques(name):
    t = _t(name)
    s = [{c.name for c in con.columns} for con in t.constraints if con.__class__.__name__ == "UniqueConstraint"]
    s += [{c.name} for c in t.columns if c.unique]
    s += [{c.name for c in ix.columns} for ix in t.indexes if ix.unique]
    return s


def _indexes(name):
    return {tuple(c.name for c in ix.columns) for ix in _t(name).indexes}


def _col(name, col):
    return _t(name).columns[col]


def test_table_list():  # 04 6.5
    load_models()
    ours = {n for n in Base.metadata.tables if n.startswith(PREFIX)}
    assert ours == set(TABLES) and len(TABLES) == 8


def test_create_all_on_memory_sqlite():
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert set(inspect(db.engine).get_table_names()) >= set(TABLES)
    db.dispose()


def test_common_columns():  # 6.0
    only_created = {"ex_open_log", "ex_draft_reject"}
    for n in TABLES:
        cols = set(_t(n).columns.keys())
        assert {"created_by", "created_at"} <= cols, n
        if n in only_created:  # 기록 테이블은 created_*만
            assert not {"updated_by", "updated_at"} & cols, n
        else:
            assert {"updated_by", "updated_at"} <= cols, n


def test_primary_keys():  # 04 6.2~6.4
    assert _pk("ex_doc_map") == ["map_seq"]
    assert _pk("ex_map_field") == ["map_seq", "part_kind", "field_no"]
    assert _pk("ex_draft") == ["draft_seq"]
    assert _pk("ex_open_log") == ["open_seq"]
    assert _pk("ex_draft_reject") == ["rej_seq"]
    assert _pk("ex_link") == ["link_seq"]
    assert _pk("ex_event") == ["link_seq", "event_serl"]
    assert _pk("ex_reply") == ["link_seq", "reply_serl", "recv_no"]


def test_unique_and_indexes():  # 04 6.2~6.4
    assert {"doc_kind_cd"} in _uniques("ex_doc_map") and {"form_seq"} in _uniques("ex_doc_map")
    assert {"map_seq", "part_kind", "field_key"} in _uniques("ex_map_field")
    assert {"draft_no"} in _uniques("ex_draft") and {"if_request_id"} in _uniques("ex_draft")
    assert {"doc_kind_cd", "erp_doc_no", "appr_round"} in _uniques("ex_draft")  # 작성중·상신됨만(필터)
    ix = _indexes("ex_draft")
    assert ("status", "expires_at") in ix and ("drafter_emp_no", "status") in ix
    assert {"doc_seq"} in _uniques("ex_link") and {"doc_id"} in _uniques("ex_link")
    assert {"doc_kind_cd", "erp_doc_no", "appr_round"} in _uniques("ex_link")
    ix = _indexes("ex_link")
    assert ("link_state", "last_reply_kind") in ix and ("notify_state",) in ix and ("doc_kind_cd", "erp_doc_no") in ix


def test_column_types_and_nullability():  # 04 6.2~6.4 형식(ERP 값은 ERP 형식 그대로, 6.0)
    for t, c in (("ex_doc_map", "doc_kind_cd"), ("ex_draft", "doc_kind_cd"), ("ex_link", "doc_kind_cd"), ("ex_draft_reject", "doc_kind_cd")):
        assert _col(t, c).type.length == 30, (t, c)
    assert _col("ex_draft", "erp_doc_no").type.length == 30 and _col("ex_link", "erp_doc_no").type.length == 30
    assert _col("ex_draft", "if_request_id").type.length == 36 and _col("ex_reply", "if_request_id").type.length == 36
    assert _col("ex_draft", "token_hash").type.length == 64 and _col("ex_draft", "token_hash").nullable
    assert _col("ex_draft", "body_json").nullable and not _col("ex_draft", "body_hash").nullable
    assert _col("ex_draft", "amount").nullable and (_col("ex_draft", "amount").type.precision, _col("ex_draft", "amount").type.scale) == (19, 5)
    assert not _col("ex_draft", "expires_at").nullable and _col("ex_draft", "purged_at").nullable
    assert _col("ex_draft_reject", "erp_doc_no").nullable and _col("ex_draft_reject", "appr_round").nullable
    assert not _col("ex_draft_reject", "http_status").nullable and _col("ex_draft_reject", "message").type.length == 500
    assert _col("ex_open_log", "session_hash").type.length == 12 and _col("ex_open_log", "ua_family").nullable
    assert "token_hash" not in _t("ex_open_log").columns  # 토큰은 기록하지 않는다(6.3)
    assert not _col("ex_doc_map", "amount_key").nullable and _col("ex_doc_map", "erp_seen_at").nullable
    assert _col("ex_map_field", "width").nullable and not _col("ex_map_field", "ever_received_yn").nullable
    assert _col("ex_link", "doc_no").nullable and _col("ex_link", "last_reply_kind").nullable
    assert _col("ex_link", "confirmed_at").nullable and _col("ex_link", "reject_reason").type.length == 500
    assert not _col("ex_event", "outbox_seq").nullable and _col("ex_event", "acked_at").nullable
    assert _col("ex_reply", "result_json").type.length == 4000 and _col("ex_reply", "confirmer_emp_no").nullable


def test_active_draft_unique_only_among_open_states(mem):  # 04 6.3: 작성중·상신됨인 행만 하나(필터 유일 색인)
    from gw.modules.ex.models import ExDraft

    def make(n, status):
        return ExDraft(draft_no=f"EX20270101-{n:04d}", map_seq=1, doc_kind_cd="Slip", erp_doc_no="S-1", appr_round=1,
                       if_request_id=f"{n:036d}", status=status, drafter_emp_no="E1", drafter_user_seq=1, draft_dept_cd="D1",
                       form_seq=1, title="t", body_hash="a" * 64, erp_body_hash="b" * 64, erp_sec_grade="1508001",
                       sec_grade="1508001", data_origin="1509001", received_at=datetime(2027, 1, 1), expires_at=datetime(2027, 1, 1))

    with mem() as s:
        s.add_all([make(1, "4501003"), make(2, "4501004"), make(3, "4501001")])  # 만료·취소는 여럿, 작성중 하나
    with pytest.raises(IntegrityError):
        with mem() as s:
            s.add(make(4, "4501002"))  # 상신됨도 작성중과 같은 줄에 든다


def test_change_log_marked_tables():  # 04 6.2 @audited
    load_models()
    from gw.modules.ex import models as m

    assert m.ExDocMap.__change_log__ is True and m.ExMapField.__change_log__ is True
    for cls in (m.ExDraft, m.ExOpenLog, m.ExDraftReject, m.ExLink, m.ExEvent, m.ExReply):
        assert not getattr(cls, "__change_log__", False), cls.__name__
