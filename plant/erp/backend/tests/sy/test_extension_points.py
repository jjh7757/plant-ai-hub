"""다른 모듈이 부르는 ERP 01 등록 자리: `register_env_choices`(3.6절 환경설정 선택지), `set_code_initial`(5.30절 코드별이니셜)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound

from erp.modules.da.models import DaBizUnit
from erp.modules.sy import config_services
from erp.modules.sy.config_services import ENV_CHOICES, normalize_env_value, register_env_choices
from erp.modules.sy.models import SyCodeInitial, SyDataChangeLog, SyEnv
from erp.modules.sy.services import set_code_initial


@pytest.fixture()
def env_choices():
    """등록 목록을 시험 뒤 원래대로 되돌린다."""
    saved = dict(ENV_CHOICES)
    yield ENV_CHOICES
    ENV_CHOICES.clear()
    ENV_CHOICES.update(saved)


# 01 3.6 환경설정 선택지: 다른 모듈이 자기 항목의 선택지를 등록한다
def test_register_env_choices(env_choices):
    register_env_choices("TT_X_CHOICE", ["프로젝트명", "프로젝트번호"])
    assert ENV_CHOICES["TT_X_CHOICE"] == ("프로젝트명", "프로젝트번호")
    # 같은 키를 같은 값으로 다시 등록해도 오류가 없고 그대로다
    register_env_choices("TT_X_CHOICE", ("프로젝트명", "프로젝트번호"))
    assert ENV_CHOICES["TT_X_CHOICE"] == ("프로젝트명", "프로젝트번호")
    # 기존 ERP 01 선택지는 그대로 동작한다
    assert ENV_CHOICES["DA_ITEM_DUP_CHECK"] == ("품번만", "품번+품명+규격")
    with pytest.raises(ValueError):
        register_env_choices("TT_Y", [])


def test_registered_choices_are_enforced(db, env_choices):
    with db() as s:
        e = next(x for x in s.scalars(select(SyEnv)) if x.value_type == "text" and x.env_key not in ENV_CHOICES)
        register_env_choices(e.env_key, ["가", "나"])
        kind, options = config_services.env_cell(s, e)
        assert kind == "select" and [o["value"] for o in options] == ["가", "나"]
        assert normalize_env_value(e, "가") == "가"
        with pytest.raises(ValueError, match="선택지"):
            normalize_env_value(e, "다")


# ---------------------------------------------------------------- set_code_initial


def _bu(db, cd="P1") -> int:
    with db() as s:
        return s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.biz_unit_cd == cd)).one()


def _initial(db, kind_name, ref):
    with db() as s:
        r = s.get(SyCodeInitial, (code("1016", kind_name), ref))
        return r.initial if r else None


# 01 5.30 이니셜은 영문 대문자·숫자 1~5자
def test_set_code_initial_rejects_bad_format(db):
    p1 = _bu(db)
    with db() as s:
        with pytest.raises(Invalid) as ex:
            set_code_initial(s, "사업단위", p1, "ab1")
        assert ex.value.errors[0].field == "initial"
        for bad in ("ABCDEF", "A-B", "한글"):
            with pytest.raises(Invalid):
                set_code_initial(s, code("1016", "사업단위"), p1, bad)


def test_set_code_initial_flow(db):
    p1 = _bu(db)
    kind = code("1016", "사업단위")
    log_q = select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_code_initial")
    with db() as s:
        before = len(s.scalars(log_q).all())  # 다른 모듈의 seed가 이 처리로 넣은 이니셜의 변경내역은 뺀다
        assert set_code_initial(s, "사업단위", p1, "AB1") == "추가"
    assert _initial(db, "사업단위", p1) == "AB1"
    with db() as s:
        assert set_code_initial(s, kind, p1, "AB1") is None  # 같은 값: 바뀐 것 없음
        assert set_code_initial(s, kind, p1, " ZZ ") == "수정"  # 7자리 코드로도 부른다. 앞뒤 공백은 뗀다
    assert _initial(db, "사업단위", p1) == "ZZ"
    with db() as s:
        assert set_code_initial(s, kind, p1, "") == "삭제"
        assert set_code_initial(s, kind, p1, None) is None  # 없는 것을 또 지워도 오류 없음
    assert _initial(db, "사업단위", p1) is None
    with db() as s:
        assert len(s.scalars(log_q).all()) - before == 3  # 추가·수정·삭제가 변경내역에 남는다


# 01 5.30 같은 단위 안에서 같은 이니셜을 두 값에 줄 수 없다
def test_set_code_initial_duplicate_and_unknown(db):
    p1, s1 = _bu(db, "P1"), _bu(db, "S1")
    with db() as s:
        set_code_initial(s, "사업단위", p1, "DUP")
        with pytest.raises(Invalid, match="이미 씁니다"):
            set_code_initial(s, "사업단위", s1, "DUP")
        s.rollback()
    with db() as s:
        set_code_initial(s, "사업단위", p1, "DUP")
        # 이 단위의 코드값이 아닌 번호, 없는 단위
        with pytest.raises(Invalid, match="없는 코드값"):
            set_code_initial(s, "사업단위", 987654, "XX")
        with pytest.raises(NotFound):
            set_code_initial(s, "1016999", p1, "XX")
