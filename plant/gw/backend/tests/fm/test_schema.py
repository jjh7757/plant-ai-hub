"""02 6.2~6.4절(fm 10개) 테이블 시험: 목록·이름, 키, 유일, 형식, 공통 칸, 변경 기록 표시."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect

from plant_common.db import Database

from gw.db import Base, load_models

# 6.10절 목록 그대로
TABLES = [
    "fm_form", "fm_form_scope", "fm_no_head_hist", "fm_user_quick_form",  # 양식 4
    "fm_body_tpl", "fm_body_part", "fm_body_field",  # 본문 틀 3
    "fm_seal", "fm_seal_grant", "fm_seal_use_log",  # 직인 3
]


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


def _col(name, col):
    return _t(name).columns[col]


def test_table_list():  # 02 6.10
    load_models()
    ours = {n for n in Base.metadata.tables if n.startswith("fm_")}
    assert ours == set(TABLES) and len(TABLES) == 10


def test_create_all_on_memory_sqlite():  # 02 6
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert set(inspect(db.engine).get_table_names()) >= set(TABLES)
    db.dispose()


def test_common_columns():  # 02 6.0
    for n in TABLES:
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= set(_t(n).columns.keys()), n


def test_primary_keys():  # 02 6.2~6.4
    assert _pk("fm_form") == ["form_seq"]
    assert _pk("fm_form_scope") == ["form_seq", "dept_cd"]
    assert _pk("fm_no_head_hist") == ["hist_seq"]
    assert _pk("fm_user_quick_form") == ["user_seq", "form_seq"]
    assert _pk("fm_body_tpl") == ["tpl_seq"]
    assert _pk("fm_body_part") == ["tpl_seq", "part_no"]
    assert _pk("fm_body_field") == ["tpl_seq", "part_no", "field_no"]
    assert _pk("fm_seal") == ["seal_seq"]
    assert _pk("fm_seal_grant") == ["grant_seq"]
    assert _pk("fm_seal_use_log") == ["use_seq"]


def test_unique_constraints():  # 02 6.2~6.4
    assert {"form_cd"} in _uniques("fm_form") and {"no_head"} in _uniques("fm_form")
    assert {"tpl_cd", "tpl_rev"} in _uniques("fm_body_tpl")
    assert {"seal_cd"} in _uniques("fm_seal")
    assert {"use_no"} in _uniques("fm_seal_use_log")


def test_column_types_and_nullability():  # 02 6.2~6.4 형식
    assert _col("fm_form", "form_cd").type.length == 20
    assert _col("fm_form", "form_kind").type.length == 7  # 코드 char(7)
    assert _col("fm_form", "no_head").type.length == 10
    for c in ("retain_years", "amount_src", "quick_order", "guide_text", "seal_seq", "remark"):
        assert _col("fm_form", c).nullable, c
    for c in ("form_name", "tpl_seq", "title_tpl", "edit_scope", "default_grade", "sort_order", "allow_copy", "draft_all"):
        assert not _col("fm_form", c).nullable, c
    assert _col("fm_body_field", "code_major").type.length == 4
    assert _col("fm_body_part", "src").type.length == 4
    assert _col("fm_seal", "image_hash").type.length == 64 and not _col("fm_seal", "attach_group_seq").nullable
    assert _col("fm_seal", "width_mm").type.precision == 5 and _col("fm_seal", "width_mm").type.scale == 1
    assert _col("fm_seal", "valid_to").nullable
    assert {"revoked_by", "revoked_at", "revoke_reason"} <= set(_t("fm_seal_grant").columns.keys())
    assert _col("fm_seal_use_log", "use_no").nullable and _col("fm_seal_use_log", "output_hash").nullable
    assert _col("fm_seal_use_log", "client_ip").type.length == 45
    assert _col("fm_no_head_hist", "valid_to").nullable


def test_seal_use_log_indexes():  # 02 6.4
    names = {tuple(c.name for c in ix.columns) for ix in _t("fm_seal_use_log").indexes}
    assert ("seal_seq", "used_at") in names and ("doc_id",) in names


def test_form_index():  # 02 6.2
    names = {tuple(c.name for c in ix.columns) for ix in _t("fm_form").indexes}
    assert ("form_kind", "use_yn", "sort_order") in names


@pytest.fixture()
def mem():
    """seed 없이 스키마만 만든 메모리 DB. 세션 블록 공장을 돌려준다."""
    database = Database("sqlite://")
    Base.metadata.create_all(database.engine)
    yield database.session
    database.dispose()


def test_use_no_unique_allows_many_nulls_but_not_duplicates(mem):  # 02 6.4: 거부 건은 use_no NULL
    from datetime import datetime
    from sqlalchemy.exc import IntegrityError

    from gw.modules.fm.models import FmSealUseLog

    def make(no):
        return FmSealUseLog(use_no=no, used_at=datetime(2027, 1, 18), seal_seq=1, image_hash="a" * 64, doc_id="GW20270115-000003",
                            form_seq=1, user_seq=1, result="2518001", client_ip="127.0.0.1")

    with mem() as s:
        s.add_all([make(None), make(None), make("SEAL-2027-0001")])
    with pytest.raises(IntegrityError):
        with mem() as s:
            s.add(make("SEAL-2027-0001"))


def test_change_log_marked_tables():  # 02 6.0 @audited
    load_models()
    from gw.modules.fm import models as m

    for cls in (m.FmForm, m.FmFormScope, m.FmNoHeadHist, m.FmBodyTpl, m.FmBodyPart, m.FmBodyField, m.FmSeal, m.FmSealGrant):
        assert getattr(cls, "__change_log__", False), cls.__name__
    for cls in (m.FmUserQuickForm, m.FmSealUseLog):  # 개인 설정·기록은 남기지 않는다
        assert not getattr(cls, "__change_log__", False), cls.__name__
