"""03 6.2~6.5절(ap 12개)(그룹웨어 03) 테이블 시험: 목록·이름, 키, 유일, 형식, 공통 칸, 변경 기록 표시."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from plant_common.db import Database

from gw.db import Base, load_models

TABLES = ["ap_doc", "ap_doc_body", "ap_line", "ap_recv", "ap_recv_member", "ap_comment", "ap_doc_rel", "ap_folder", "ap_folder_doc", "ap_action_log", "ap_view_log", "ap_print_log"]
PREFIX = 'ap_'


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


def test_table_list():  # 03 6.6
    load_models()
    ours = {n for n in Base.metadata.tables if n.startswith(PREFIX)}
    assert ours == set(TABLES) and len(TABLES) == 12


def test_create_all_on_memory_sqlite():
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert set(inspect(db.engine).get_table_names()) >= set(TABLES)
    db.dispose()


def test_common_columns():  # 6.0
    only_created = {"ap_action_log", "ap_view_log", "ap_print_log"}
    for n in TABLES:
        cols = set(_t(n).columns.keys())
        assert {"created_by", "created_at"} <= cols, n
        if n in only_created:  # 기록 테이블은 created_*만
            assert not {"updated_by", "updated_at"} & cols, n
        else:
            assert {"updated_by", "updated_at"} <= cols, n


def test_primary_keys():  # 03 6.2~6.5
    assert _pk("ap_doc") == ["doc_seq"]
    assert _pk("ap_doc_body") == ["doc_seq"]
    assert _pk("ap_line") == ["doc_seq", "line_no"]
    assert _pk("ap_recv") == ["recv_seq"]
    assert _pk("ap_recv_member") == ["doc_seq", "emp_no"]
    assert _pk("ap_comment") == ["cmt_seq"]
    assert _pk("ap_doc_rel") == ["rel_seq"]
    assert _pk("ap_folder") == ["folder_seq"]
    assert _pk("ap_folder_doc") == ["folder_seq", "doc_seq"]
    assert _pk("ap_action_log") == ["act_seq"]
    assert _pk("ap_view_log") == ["view_seq"]
    assert _pk("ap_print_log") == ["print_seq"]


def test_unique_and_indexes():  # 03 6.2~6.4
    for c in ("doc_id", "doc_no", "draft_seq"):
        assert {c} in _uniques("ap_doc")
    assert {"from_doc_seq", "to_doc_seq", "rel_kind"} in _uniques("ap_doc_rel")
    assert {"owner_user_seq", "folder_name"} in _uniques("ap_folder")
    ix = _indexes("ap_doc")
    for cols in (("status", "drafter_emp_no", "submitted_at"), ("status", "current_line_no"), ("form_seq", "status"), ("pjt_no",)):
        assert cols in ix, cols
    assert ("emp_no", "status") in _indexes("ap_line") and ("actor_emp_no", "acted_at") in _indexes("ap_line")


def test_column_types_and_nullability():  # 03 6.2~6.5 형식
    d = _t("ap_doc").columns
    for c in ("doc_id", "doc_no", "badge", "draft_seq", "pjt_no", "pjt_pm_emp_no", "amount", "rule_seq", "reg_rev", "reg_row_no",
              "attach_group_seq", "current_line_no", "submitted_at", "ended_at", "retain_until", "copy_from_doc_seq"):
        assert d[c].nullable, c
    for c in ("status", "origin_kind", "form_seq", "form_name", "tpl_seq", "tpl_rev", "title", "drafter_emp_no", "sec_grade",
              "data_origin", "saved_at", "line_diff_cnt", "row_ver"):
        assert not d[c].nullable, c
    assert d["doc_id"].type.length == 20 and d["doc_no"].type.length == 30 and d["status"].type.length == 7
    assert (d["amount"].type.precision, d["amount"].type.scale) == (19, 5)
    assert _col("ap_doc_body", "body_hash").type.length == 64 and _col("ap_doc_body", "erp_body_hash").nullable
    assert not _col("ap_doc_body", "body_json").nullable
    assert _col("ap_line", "action").nullable and _col("ap_line", "coop_opinion").nullable and not _col("ap_line", "status").nullable
    assert {"replaced_from_emp_no", "blocked_reason", "rule_step_no", "absence_seq"} <= set(_t("ap_line").columns.keys())
    assert _col("ap_recv", "dept_cd").nullable and _col("ap_recv", "emp_no").nullable
    assert _col("ap_recv_member", "confirmed_at").nullable and not _col("ap_recv_member", "delivered_at").nullable
    assert not _col("ap_comment", "deleted_yn").nullable and _col("ap_comment", "deleted_at").nullable
    assert _col("ap_folder", "auto_form_seqs").nullable and _col("ap_folder", "auto_form_seqs").type.length == 200
    assert not _col("ap_folder_doc", "added_kind").nullable
    assert _col("ap_action_log", "session_hash").type.length == 12 and _col("ap_action_log", "line_no").nullable
    assert _col("ap_view_log", "doc_seq").nullable and _col("ap_view_log", "deny_reason").nullable
    assert _col("ap_view_log", "req_key").type.length == 30
    assert _col("ap_print_log", "pdf_hash").type.length == 64 and _col("ap_print_log", "pages").nullable


def test_doc_unique_ignores_nulls_but_not_duplicates(mem):  # 03 6.2: doc_id·doc_no·draft_seq는 NULL 빼고 유일
    from gw.modules.ap.models import ApDoc

    def make(doc_id):
        return ApDoc(doc_id=doc_id, status="3501001", origin_kind="3511001", form_seq=1, form_name="f", doc_type="2502001",
                     tpl_seq=1, tpl_rev=1, title="t", drafter_emp_no="E1", drafter_user_seq=1, draft_dept_cd="D1",
                     drafter_label="l", sec_grade="1508001", data_origin="1509001", saved_at=datetime(2027, 1, 1))

    with mem() as s:
        s.add_all([make(None), make(None), make("GW20270101-000001")])  # 임시저장은 번호가 없다
    with pytest.raises(IntegrityError):
        with mem() as s:
            s.add(make("GW20270101-000001"))


def test_change_log_marked_tables():  # 03 9.2: @audited는 ap_folder만
    load_models()
    from gw.modules.ap import models as m

    assert m.ApFolder.__change_log__ is True
    for cls in (m.ApDoc, m.ApDocBody, m.ApLine, m.ApRecv, m.ApRecvMember, m.ApComment, m.ApDocRel, m.ApFolderDoc,
                m.ApActionLog, m.ApViewLog, m.ApPrintLog):
        assert not getattr(cls, "__change_log__", False), cls.__name__
