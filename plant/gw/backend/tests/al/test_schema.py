"""02 6.5~6.9절(al 9개)(그룹웨어 02) 테이블 시험: 목록·이름, 키, 유일, 형식, 공통 칸, 변경 기록 표시."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from plant_common.db import Database

from gw.db import Base, load_models

TABLES = ["al_line_rule", "al_line_rule_step", "al_final_reg", "al_final_reg_row", "al_duty_rank", "al_fav_line", "al_fav_line_item", "al_absence", "al_check_item"]
PREFIX = 'al_'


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


def test_table_list():  # 02 6.10
    load_models()
    ours = {n for n in Base.metadata.tables if n.startswith(PREFIX)}
    assert ours == set(TABLES) and len(TABLES) == 9


def test_create_all_on_memory_sqlite():
    db = Database("sqlite://")
    Base.metadata.create_all(db.engine)
    assert set(inspect(db.engine).get_table_names()) >= set(TABLES)
    db.dispose()


def test_common_columns():  # 6.0
    only_created = set()
    for n in TABLES:
        cols = set(_t(n).columns.keys())
        assert {"created_by", "created_at"} <= cols, n
        if n in only_created:  # 기록 테이블은 created_*만
            assert not {"updated_by", "updated_at"} & cols, n
        else:
            assert {"updated_by", "updated_at"} <= cols, n


def test_primary_keys():  # 02 6.5~6.9
    assert _pk("al_line_rule") == ["rule_seq"]
    assert _pk("al_line_rule_step") == ["rule_seq", "step_no"]
    assert _pk("al_final_reg") == ["reg_seq"]
    assert _pk("al_final_reg_row") == ["reg_seq", "row_no"]
    assert _pk("al_duty_rank") == ["reg_seq", "duty_cd"]
    assert _pk("al_fav_line") == ["fav_seq"]
    assert _pk("al_fav_line_item") == ["fav_seq", "item_no"]
    assert _pk("al_absence") == ["absence_seq"]
    assert _pk("al_check_item") == ["check_seq"]


def test_unique_and_indexes():  # 02 6.5~6.9
    assert {"reg_rev"} in _uniques("al_final_reg")
    assert {"form_seq", "rule_cd"} in _uniques("al_line_rule")  # 규칙 코드는 양식 안에서 유일
    assert {"owner_emp_no", "fav_name"} in _uniques("al_fav_line")  # 이름은 주인 안에서 유일
    assert ("reg_seq", "form_seq", "amount_from") in _indexes("al_final_reg_row")
    assert ("emp_no", "from_date", "to_date") in _indexes("al_absence")
    assert ("delegate_emp_no", "status") in _indexes("al_absence")
    assert {"check_kind", "ref_table", "ref_key"} in _uniques("al_check_item")


def test_column_types_and_nullability():  # 02 6.5~6.9 형식
    assert _col("al_line_rule", "rule_cd").type.length == 10
    for c in ("cond_amount_from", "cond_amount_to"):
        assert _col("al_line_rule", c).nullable
        assert (_col("al_line_rule", c).type.precision, _col("al_line_rule", c).type.scale) == (19, 5)
    for c in ("cond_dept_cd", "cond_dept_sub", "cond_pjt", "check_reason", "remark"):
        assert c in _t("al_line_rule").columns
    assert _col("al_line_rule", "cond_pjt").nullable and not _col("al_line_rule", "cond_dept_sub").nullable
    assert _col("al_line_rule_step", "who_duty_cd").type.length == 7 and _col("al_line_rule_step", "who_duty_cd").nullable
    assert not _col("al_line_rule_step", "if_missing").nullable
    assert _col("al_final_reg", "basis_doc_id").nullable and _col("al_final_reg", "basis_doc_id").type.length == 50
    assert not _col("al_final_reg", "effective_from").nullable and _col("al_final_reg", "superseded_on").nullable
    assert _col("al_final_reg_row", "amount_to").nullable and not _col("al_final_reg_row", "min_duty_cd").nullable
    assert not _col("al_duty_rank", "rank_no").nullable
    assert _col("al_fav_line", "form_seq").nullable and not _col("al_fav_line", "use_count").nullable
    assert not _col("al_fav_line_item", "saved_label").nullable
    assert _col("al_absence", "delegate_emp_no").nullable and not _col("al_absence", "set_by").nullable
    assert {"canceled_by", "canceled_at", "cancel_reason", "declined_at", "decline_reason"} <= set(_t("al_absence").columns.keys())
    assert not _col("al_check_item", "first_found_at").nullable and _col("al_check_item", "ref_key").type.length == 50


def test_final_reg_effective_from_unique_among_confirmed(mem):  # 02 6.6: 적용 시작일은 확정 판끼리 유일
    from gw.modules.al.models import AlFinalReg

    def make(rev, status):
        return AlFinalReg(reg_rev=rev, reg_name="규정", status=status, effective_from=date(2027, 1, 1), change_reason="x")

    with mem() as s:
        s.add_all([make(1, "2512001"), make(2, "2512001"), make(3, "2512002")])  # 작성중끼리는 같아도 된다
    with pytest.raises(IntegrityError):
        with mem() as s:
            s.add(make(4, "2512002"))


def test_open_check_item_unique(mem):  # 02 6.9: 열린 항목 중 (종류, 대상, 대상 키) 유일
    from gw.modules.al.models import AlCheckItem

    def make(status):
        return AlCheckItem(found_at=datetime(2027, 1, 1), first_found_at=datetime(2027, 1, 1), check_kind="2513001",
                           ref_table="al_absence", ref_key="12", summary="s", status=status, source="매일점검")

    with mem() as s:
        s.add_all([make("2514001"), make("2514002"), make("2514002")])  # 처리된 것은 여럿이어도 된다
    with pytest.raises(IntegrityError):
        with mem() as s:
            s.add(make("2514001"))


def test_change_log_marked_tables():  # 02 6.0 @audited
    load_models()
    from gw.modules.al import models as m

    for cls in (m.AlLineRule, m.AlLineRuleStep, m.AlFinalReg, m.AlFinalRegRow, m.AlDutyRank, m.AlAbsence):
        assert getattr(cls, "__change_log__", False), cls.__name__
    for cls in (m.AlFavLine, m.AlFavLineItem, m.AlCheckItem):  # 개인 설정과 점검은 남기지 않는다
        assert not getattr(cls, "__change_log__", False), cls.__name__
