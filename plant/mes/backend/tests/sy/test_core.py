"""`mes.core`의 코드(7.6절)·채번(7.7절)·설정(3.4절)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.errors import Conflict, Invalid

from mes import core
from mes.modules.sy.models import SyExtKeyRule, SyExtKeySeq
from mes.modules.sy.seed.s130_numbering import add_rule


# ---------------------------------------------------------------- 7.6 코드


def test_code_and_name(db):  # 01 7.6 코드는 이름으로 찾는다
    with db():
        cd = core.code("1505", "정지")
        assert cd == "1505003" and core.code_name(cd) == "정지"
        with pytest.raises(LookupError):
            core.code("1505", "없는이름")


def test_code_list_with_extra_columns(db):  # 01 7.6 code_list: 사용 중인 소분류를 순서대로 + 추가 열
    with db() as s:
        rows = core.code_list("1511")
        assert [r["name"] for r in rows] == ["공개", "사내", "대외비", "통제기술"]
        assert [r["attr1"] for r in rows] == ["1", "2", "3", "4"]
        from mes.modules.sy.models import SyCode

        s.get(SyCode, "1511002").use_yn = False
        s.flush()
        assert [r["name"] for r in core.code_list("1511")] == ["공개", "대외비", "통제기술"]


def test_grade_level_and_max(db):  # 01 7.6 등급 비교는 `수준` 추가 열로
    with db():
        assert core.grade_level(core.code("1511", "통제기술")) == 4
        assert core.grade_level("사내") == 2 and core.grade_level(None) == 0
        assert core.grade_max("1511002", "1511003") == "1511003"
        assert core.grade_max("통제기술", "1511001") == "1511004"
        assert core.grade_max(None, "1511002") == "1511002"
        with pytest.raises(Invalid):
            core.grade_level("1501001")  # 등급이 아닌 코드


# ---------------------------------------------------------------- 3.4 설정


def test_env_helpers(db):  # 01 3.4
    with db():
        assert core.env("sy.company_name").startswith("(가칭)")
        assert core.env_int("pop.pin_len", 0) == 6
        assert core.env_bool("pop.allow_other_crew") is True and core.env_bool("pop.ip_check") is False
        assert core.env_code("doc.ext_max_grade") == core.code("1511", "사내")
        assert core.env("없는.키", "기본") == "기본"


# ---------------------------------------------------------------- 7.7 채번


def _set_last(s, rule_cd, stem, last, unit_key=""):
    r = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).one()
    s.add(SyExtKeySeq(rule_seq=r.rule_seq, stem=stem, unit_key=unit_key, last_serial=last, updated_at=date(2027, 1, 1)))
    s.flush()


def test_next_no_year_serial_qi(db):  # 01 7.7 예 1: QI-(A)-(B), (A) YYYY → QI-2027-00118
    with db() as s:
        _set_last(s, "QI_INSP", "QI-2027-", 117)
        assert core.next_no("QI_INSP", date(2027, 1, 11)) == "QI-2027-00118"
        assert core.next_no("QI_INSP", date(2027, 3, 2)) == "QI-2027-00119"


def test_next_no_restarts_each_year(db):  # 01 3.3 일련번호는 해마다 1부터
    with db():
        a = core.next_no("NC_NCR", date(2027, 12, 31))
        b = core.next_no("NC_NCR", date(2028, 1, 1))
        assert a.startswith("NCR-2027-") and b == "NCR-2028-0001"


def test_next_no_parent_joint(db):  # 01 7.7 예 2: (P)-(B), (P) HPEV-CW → HPEV-CW-017, (P)마다 따로 센다
    with db() as s:
        _set_last(s, "WD_JOINT", "HPEV-CW-", 16)
        assert core.next_no("WD_JOINT", None, parent="HPEV-CW") == "HPEV-CW-017"
        assert core.next_no("WD_JOINT", None, parent="TST9-BW") == "TST9-BW-001"


def test_next_no_parent_rules(db):  # 01 7.7 4단계: (P)는 영문·숫자·-만 40자 이내, 없으면 오류
    with db():
        with pytest.raises(Invalid):
            core.next_no("MT_PIECE", None)
        with pytest.raises(Invalid):
            core.next_no("MT_PIECE", None, parent="MI 2026")
        with pytest.raises(Invalid):
            core.next_no("MT_PIECE", None, parent="A" * 41)
        assert core.next_no("MT_PIECE", None, parent="MI202612180003") == "MI202612180003-01"


def test_next_no_plant_abbr_terminal(db, make_plant):  # 01 7.7 예 3: POP-(C)-(B), 공장 약호
    p = make_plant("TP1", abbr="TP1")
    q = make_plant("TP2", abbr="TP2")
    with db() as s:
        _set_last(s, "SY_TERM", "POP-TP1-", 4, unit_key="TP1")
        assert core.next_no("SY_TERM", None, plant_seq=p) == "POP-TP1-005"
        assert core.next_no("SY_TERM", None, plant_seq=q) == "POP-TP2-001"  # 단위 키(공장)마다 따로
        with pytest.raises(Invalid):
            core.next_no("SY_TERM", None)  # 3단계: 공장이 없으면 오류


def test_next_no_without_serial_duplicate_error(db):  # 01 3.3·7.7 6단계: (B) 없는 규칙은 줄기가 번호, 이미 있으면 오류
    with db():
        assert core.next_no("QI_ITP", None, parent="209912150002") == "ITP-209912150002"
        with pytest.raises(Conflict):
            core.next_no("QI_ITP", None, parent="209912150002")
        assert core.next_no("DB_BOOK", None, parent="TST-991231-001-01") == "DB-TST-991231-001-01"


def test_next_no_serial_overflow(db):  # 01 7.7 6단계: 자릿수를 넘으면 오류
    with db() as s:
        _set_last(s, "MT_PROD_LOT", "209912150009-", 99)
        with pytest.raises(Conflict):
            core.next_no("MT_PROD_LOT", None, parent="209912150009")


def test_next_no_auto_off_returns_none(db):  # 01 7.7 1단계: 자동생성여부 꺼짐 → None(부른 쪽이 중복 검사)
    with db() as s:
        add_rule(s, "TS_MANUAL", "시험수동", "TS-(B)", "없음", 3, auto_yn=False, owner_doc="01")
        assert core.next_no("TS_MANUAL", None) is None
        with pytest.raises(LookupError):
            core.next_no("NO_SUCH_RULE", None)


def test_next_no_daily_stem(db):  # 01 3.3 실적번호 WR(A)(B), (A) YYYYMMDD
    with db():
        assert core.next_no("PP_RESULT", date(2099, 1, 16)) == "WR209901160001"
        assert core.next_no("PP_RESULT", date(2099, 1, 16)) == "WR209901160002"
        assert core.next_no("PP_RESULT", date(2099, 1, 17)) == "WR209901170001"
