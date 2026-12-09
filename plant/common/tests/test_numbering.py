"""ERP 01 7.5절 채번 계산."""

from datetime import date

import pytest

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.numbering import next_no, preview, validate_pattern

from . import toy


def _rule(db, rule_cd, pattern, date_kind, serial_len, **units):
    r = toy.Rule(rule_cd=rule_cd, rule_name=rule_cd, auto_yn=True, pattern=pattern,
                 date_kind=code("1017", date_kind), serial_len=serial_len, **units)
    db.add(r)
    db.flush()
    return r


def test_default_rule_counts_per_day(db):
    # 01 7.5 기본 규칙 (A)(B), YYYYMMDD, 4자리
    _rule(db, "HR_ORDER", "(A)(B)", "YYYYMMDD", 4)
    assert next_no("HR_ORDER", date(2026, 12, 4)) == "202612040001"
    assert next_no("HR_ORDER", date(2026, 12, 4)) == "202612040002"
    # 날짜가 바뀌면 줄기가 달라 1부터
    assert next_no("HR_ORDER", date(2026, 12, 5)) == "202612050001"


def test_fixed_prefix_and_initial(db):
    # 01 7.5 예: 프로젝트번호 (D)-(A)-(B), YYMMDD, 3, (D) 프로젝트유형 이니셜 HRS
    kind = code("1016", "프로젝트유형")
    _rule(db, "PJT_NO", "(D)-(A)-(B)", "YYMMDD", 3, init_d=kind)
    db.add(toy.Initial(initial_kind=kind, ref_seq=7, initial="HRS"))
    db.flush()
    assert next_no("PJT_NO", date(2026, 12, 4), d=7) == "HRS-261204-001"
    assert next_no("PJT_NO", date(2026, 12, 4), d=7) == "HRS-261204-002"
    assert preview("PJT_NO", date(2026, 12, 4), {"D": 7}) == "HRS-261204-001"


def test_missing_initial_is_error(db):
    kind = code("1016", "프로젝트유형")
    _rule(db, "PJT_NO", "(D)-(A)-(B)", "YYMMDD", 3, init_d=kind)
    with pytest.raises(Invalid):
        next_no("PJT_NO", date(2026, 12, 4), d=99)


def test_defined_but_unused_unit_splits_serial(db):
    # 01 3.5: 정의한 단위는 구성에 쓰지 않아도 일련번호를 나눈다(전표 규칙)
    _rule(db, "AC_SLIP", "(A)-(B)", "YYYYMMDD", 4, init_c=code("1016", "사업단위"))
    assert next_no("AC_SLIP", date(2026, 12, 4), c=1) == "20261204-0001"
    assert next_no("AC_SLIP", date(2026, 12, 4), c=2) == "20261204-0001"
    assert next_no("AC_SLIP", date(2026, 12, 4), c=1) == "20261204-0002"


def test_serial_overflow(db):
    _rule(db, "TINY", "T(B)", "없음", 1)
    for i in range(1, 10):
        assert next_no("TINY") == f"T{i}"
    with pytest.raises(Conflict):
        next_no("TINY")


def test_manual_rule_returns_none(db):
    r = _rule(db, "MANUAL", "(A)(B)", "YYYYMMDD", 4)
    r.auto_yn = False
    db.flush()
    assert next_no("MANUAL", date(2026, 12, 4)) is None


def test_validate_pattern():
    assert validate_pattern("(A)(B)", defined_units={}) == []
    assert validate_pattern("(A)", defined_units={})  # (B) 없음
    assert validate_pattern("(D)-(B)", defined_units={"D": None})  # 단위 안 정함
    assert validate_pattern("가(B)", defined_units={})  # 고정 문자 제한
