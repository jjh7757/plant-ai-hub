"""01 기본관리(md)가 02~06에 주는 처리 검사: 조업시간 계산(7.9절)과 9.5절의 작업자·작업반·기준정보 조회.

시험 데이터는 시연과 겹치지 않게 `TP1` 공장, `TC…` 작업반, `TW…` 작업자·워크센터, `TI…` 품목 같은 코드로 만든다(빈 마스터를 전제하지 않는다).
"""

from __future__ import annotations

from datetime import date, datetime, time

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes import core
from mes.modules.md import services as md
from mes.modules.md.models import (
    MdBom, MdCrew, MdCrewMember, MdCrewShift, MdCust, MdDefectCause, MdDefectType, MdInspItem, MdItem, MdItemProcWc,
    MdItemRouting, MdPlantCalendar, MdProc, MdProcInspItem, MdRouting, MdRoutingStep, MdShift, MdWh, MdWorkcenter,
)
from mes.modules.sy.models import SyUser

SEED = {"erp_changed_at": datetime(2026, 1, 1), "if_request_id": "TEST", "erp_deleted": False}


# ---------------------------------------------------------------- 도우미


def _wc(s, plant_seq: int, cd: str = "TWC1") -> int:
    w = MdWorkcenter(wc_cd=cd, wc_name=f"시험 {cd}", wc_kind=code("6010", "사내생산", session=s), plant_seq=plant_seq,
                     prod_dept_cd="T900", day_capa_min=0, use_yn=True, **SEED)
    s.add(w)
    s.flush()
    return w.wc_seq


def _crew(s, plant_seq: int, cd: str = "TC1", *, wc_seq: int | None = None, use: bool = True, order: int = 0,
          leader: int | None = None) -> int:
    c = MdCrew(plant_seq=plant_seq, wc_seq=wc_seq or _wc(s, plant_seq, f"W{cd}"), crew_cd=cd, crew_name=f"시험반 {cd}",
               leader_worker_seq=leader, input_kind=code("1533", "작업지시", session=s),
               output_kind=code("1534", "단품", session=s), sort_order=order, use_yn=use)
    s.add(c)
    s.flush()
    return c.crew_seq


def _shifts(s, plant_seq: int, *, valid_from: date = date(2020, 1, 1), day=(time(8), time(17)), night=(time(20), time(5))):
    """주간 08~17(휴게 12~13), 야간 20~05(휴게 00~01)."""
    for kind, (a, b), (bf, bt) in (("주간", day, (time(12), time(13))), ("야간", night, (time(0), time(1)))):
        s.add(MdShift(plant_seq=plant_seq, shift_kind=code("1506", kind, session=s), start_time=a, end_time=b,
                      break1_from=bf, break1_to=bt, crosses_midnight=b <= a, valid_from=valid_from, use_yn=True))
    s.flush()


def _pattern(s, crew_seq: int, pattern: str, from_date: date, to_date: date | None = None):
    s.add(MdCrewShift(crew_seq=crew_seq, from_date=from_date, to_date=to_date, pattern=code("1507", pattern, session=s),
                      reason="시험"))
    s.flush()


def _cal(s, plant_seq: int, d: date, kind: str, target: str | None = None):
    s.add(MdPlantCalendar(plant_seq=plant_seq, cal_date=d, cal_kind=code("1508", kind, session=s),
                          target_shift=code("1506", target, session=s) if target else None))
    s.flush()


@pytest.fixture()
def crew1(db, make_plant):
    """TP1 공장 + 주간·야간 조업구분 + 작업반 TC1(패턴 없음 = 1교대). 2교대 편성은 테스트가 더한다."""
    plant = make_plant("TP1")
    with db() as s:
        _shifts(s, plant)
        return _crew(s, plant, "TC1")


def _at(db, crew_seq, *args):
    with db() as s:
        return md.shift_of(crew_seq, datetime(*args), session=s)


# ---------------------------------------------------------------- 7.9 조업시간 계산


def test_79_day_shift_elapsed_and_breaks(db, crew1):  # 01 7.9 3·4: 주간, 진행시간 = 경과 − 지난 휴게
    r = _at(db, crew1, 2027, 3, 2, 10, 30)
    assert r["shift_kind"] == "주간" and r["work_date"] == date(2027, 3, 2)
    assert r["start_at"] == datetime(2027, 3, 2, 8) and r["end_at"] == datetime(2027, 3, 2, 17)
    assert r["elapsed_min"] == 150 and r["pattern"] == "1교대(주간)"
    assert r["breaks"] == [{"start_at": datetime(2027, 3, 2, 12), "end_at": datetime(2027, 3, 2, 13)}]
    assert _at(db, crew1, 2027, 3, 2, 14, 0)["elapsed_min"] == 300  # 6시간 − 휴게 1시간
    assert _at(db, crew1, 2027, 3, 2, 12, 30)["elapsed_min"] == 240  # 휴게 중이면 휴게 시작까지
    assert _at(db, crew1, 2027, 3, 2, 8, 0)["elapsed_min"] == 0  # 시작 시각은 조업 안


def test_79_outside_shift_is_off(db, crew1):  # 01 7.9 3·5: 조업 밖은 조업외, 종료 시각은 조업 밖
    for hm in ((7, 59), (17, 0), (18, 30), (23, 0)):
        r = _at(db, crew1, 2027, 3, 2, *hm)
        assert r["shift_kind"] == "조업외" and r["start_at"] is None and r["end_at"] is None
        assert r["elapsed_min"] == 0 and r["breaks"] == [] and r["work_date"] == date(2027, 3, 2)


def test_79_one_shift_pattern_has_no_night(db, crew1):  # 01 7.9 3: 패턴이 1교대이면 야간 시각도 조업외
    assert _at(db, crew1, 2027, 3, 2, 20, 5)["shift_kind"] == "조업외"


def test_79_two_shift_night_and_midnight(db, crew1):  # 01 7.9 1·3·4: 자정을 넘는 야간의 근무일은 시작한 날
    with db() as s:
        _pattern(s, crew1, "2교대(주간·야간)", date(2027, 3, 1), date(2027, 3, 31))
    r = _at(db, crew1, 2027, 3, 2, 20, 5)
    assert (r["shift_kind"], r["work_date"], r["elapsed_min"]) == ("야간", date(2027, 3, 2), 5)
    assert r["start_at"] == datetime(2027, 3, 2, 20) and r["end_at"] == datetime(2027, 3, 3, 5)
    assert r["breaks"] == [{"start_at": datetime(2027, 3, 3, 0), "end_at": datetime(2027, 3, 3, 1)}]  # 휴게는 다음 날 새벽
    r = _at(db, crew1, 2027, 3, 3, 3, 0)  # 새벽 03:00은 전날(3/2) 야간
    assert (r["shift_kind"], r["work_date"], r["elapsed_min"]) == ("야간", date(2027, 3, 2), 360)  # 7시간 − 휴게 1시간
    assert _at(db, crew1, 2027, 3, 3, 0, 30)["elapsed_min"] == 240  # 휴게 중
    assert _at(db, crew1, 2027, 3, 3, 4, 59)["shift_kind"] == "야간"
    assert _at(db, crew1, 2027, 3, 3, 5, 0)["shift_kind"] == "조업외"  # 종료 시각은 조업 밖
    r = _at(db, crew1, 2027, 3, 3, 9, 0)  # 같은 날 주간도 그대로
    assert (r["shift_kind"], r["work_date"]) == ("주간", date(2027, 3, 3))


def test_79_pattern_period_edges(db, crew1):  # 01 7.9 2: 패턴은 적용 기간 안에서만. 기간 밖은 1교대
    with db() as s:
        _pattern(s, crew1, "2교대(주간·야간)", date(2027, 3, 1), date(2027, 3, 31))
    assert _at(db, crew1, 2027, 2, 28, 20, 5)["shift_kind"] == "조업외"  # 시작 전날
    assert _at(db, crew1, 2027, 3, 1, 20, 5)["shift_kind"] == "야간"  # 시작일
    assert _at(db, crew1, 2027, 3, 31, 20, 5)["shift_kind"] == "야간"  # 종료일
    assert _at(db, crew1, 2027, 4, 1, 3, 0)["work_date"] == date(2027, 3, 31)  # 종료일 야간의 새벽은 여전히 3/31 근무
    assert _at(db, crew1, 2027, 4, 1, 3, 0)["shift_kind"] == "야간"
    assert _at(db, crew1, 2027, 4, 1, 20, 5)["shift_kind"] == "조업외"  # 종료 다음 날 야간은 없다


def test_79_open_ended_pattern_and_latest_from(db, crew1):  # 01 7.9 2: 종료 없는 패턴, 겹치지 않는 두 기간
    with db() as s:
        _pattern(s, crew1, "휴무", date(2027, 5, 1), date(2027, 5, 31))
        _pattern(s, crew1, "2교대(주간·야간)", date(2027, 6, 1))
    assert _at(db, crew1, 2027, 5, 10, 10, 0)["shift_kind"] == "조업외"  # 휴무 패턴
    assert _at(db, crew1, 2030, 1, 10, 22, 0)["shift_kind"] == "야간"
    assert _at(db, crew1, 2027, 5, 10, 10, 0)["pattern"] == "휴무"


def test_79_calendar_rest_day(db, crew1):  # 01 7.9 2: 공장 달력의 휴무일은 그 조업을 없앤다
    with db() as s:
        plant = s.get(MdCrew, crew1).plant_seq
        _pattern(s, crew1, "2교대(주간·야간)", date(2027, 3, 1))
        _cal(s, plant, date(2027, 3, 10), "휴무일")  # 모두
        _cal(s, plant, date(2027, 3, 11), "휴무일", "야간")  # 야간만
    assert _at(db, crew1, 2027, 3, 10, 10, 0)["shift_kind"] == "조업외"
    assert _at(db, crew1, 2027, 3, 10, 21, 0)["shift_kind"] == "조업외"
    assert _at(db, crew1, 2027, 3, 11, 10, 0)["shift_kind"] == "주간"
    assert _at(db, crew1, 2027, 3, 11, 21, 0)["shift_kind"] == "조업외"
    # 근무일 기준이다: 3/9 야간의 새벽(3/10 02:00)은 3/9 근무일이라 휴무일(3/10)과 상관없이 야간
    r = _at(db, crew1, 2027, 3, 10, 2, 0)
    assert (r["shift_kind"], r["work_date"]) == ("야간", date(2027, 3, 9))
    assert _at(db, crew1, 2027, 3, 11, 2, 0)["shift_kind"] == "조업외"  # 전날(3/10)의 야간이 휴무일이라 없다
    assert _at(db, crew1, 2027, 3, 12, 2, 0)["shift_kind"] == "조업외"  # 3/11 야간도 휴무


def test_79_calendar_extra_day(db, crew1):  # 01 7.9 2: 특근일이면 휴무 패턴이라도 그 조업이 있다
    with db() as s:
        plant = s.get(MdCrew, crew1).plant_seq
        _pattern(s, crew1, "휴무", date(2027, 3, 1), date(2027, 3, 31))
        _cal(s, plant, date(2027, 3, 6), "특근일")  # 모두 → 휴무 패턴이면 주간
        _cal(s, plant, date(2027, 3, 7), "특근일", "야간")
    assert _at(db, crew1, 2027, 3, 5, 10, 0)["shift_kind"] == "조업외"
    assert _at(db, crew1, 2027, 3, 6, 10, 0)["shift_kind"] == "주간"
    assert _at(db, crew1, 2027, 3, 6, 21, 0)["shift_kind"] == "조업외"
    assert _at(db, crew1, 2027, 3, 7, 10, 0)["shift_kind"] == "조업외"
    r = _at(db, crew1, 2027, 3, 7, 21, 0)
    assert (r["shift_kind"], r["work_date"]) == ("야간", date(2027, 3, 7))


def test_79_extra_day_on_one_shift_pattern_adds_night(db, crew1):  # 01 7.9 2: 1교대 작업반의 특근일(야간 대상)
    with db() as s:
        _cal(s, s.get(MdCrew, crew1).plant_seq, date(2027, 3, 9), "특근일", "야간")
    assert _at(db, crew1, 2027, 3, 9, 10, 0)["shift_kind"] == "주간"
    assert _at(db, crew1, 2027, 3, 9, 22, 0)["shift_kind"] == "야간"


def test_79_shift_definition_by_valid_from(db, make_plant):  # 6.7 md_shift: 적용시작일이 가장 늦은 정의를 쓴다
    plant = make_plant("TP1")
    with db() as s:
        _shifts(s, plant, valid_from=date(2020, 1, 1))
        _shifts(s, plant, valid_from=date(2027, 4, 1), day=(time(9), time(18)))
        c = _crew(s, plant, "TC1")
    assert _at(db, c, 2027, 3, 31, 8, 30)["shift_kind"] == "주간"
    assert _at(db, c, 2027, 4, 1, 8, 30)["shift_kind"] == "조업외"  # 새 정의는 09시 시작
    assert _at(db, c, 2027, 4, 1, 9, 30)["start_at"] == datetime(2027, 4, 1, 9)


def test_79_no_shift_rows_or_unknown_crew(db, make_plant):  # 01 7.9 5: 조업구분이 없는 공장·없는 작업반은 조업외
    plant = make_plant("TP2", pop=False)
    with db() as s:
        c = _crew(s, plant, "TC9")
    assert _at(db, c, 2027, 3, 2, 10, 0)["shift_kind"] == "조업외"
    assert _at(db, 999999, 2027, 3, 2, 10, 0)["shift_kind"] == "조업외"


def test_79_non_crossing_night(db, make_plant):  # 01 7.9: 야간이 자정을 넘지 않는 공장(18~23)도 그날 안에서 계산한다
    plant = make_plant("TP3")
    with db() as s:
        _shifts(s, plant, night=(time(18), time(23)))
        c = _crew(s, plant, "TC8")
        _pattern(s, c, "2교대(주간·야간)", date(2027, 1, 1))
    r = _at(db, c, 2027, 3, 2, 19, 0)
    assert (r["shift_kind"], r["elapsed_min"], r["work_date"]) == ("야간", 60, date(2027, 3, 2))
    assert _at(db, c, 2027, 3, 3, 1, 0)["shift_kind"] == "조업외"


def test_79_seed_demo_example(db):  # 01 7.9 예(7.16절 견본): WC150-A 2026-12-18 20:05 → 야간 5분, 12-19 03:00 → 근무일 12-18, 360분, 12-17 20:05 → 조업외
    with db() as s:
        crew = core.crew_get("WC150-A", session=s)
        r = core.shift_of(crew.crew_seq, datetime(2026, 12, 18, 20, 5), session=s)
        assert (r["shift_kind"], r["work_date"], r["elapsed_min"]) == ("야간", date(2026, 12, 18), 5)
        assert r["start_at"] == datetime(2026, 12, 18, 20)
        r = core.shift_of(crew.crew_seq, datetime(2026, 12, 19, 3, 0), session=s)
        assert (r["shift_kind"], r["work_date"], r["elapsed_min"]) == ("야간", date(2026, 12, 18), 360)
        assert core.shift_of(crew.crew_seq, datetime(2026, 12, 17, 20, 5), session=s)["shift_kind"] == "조업외"
        assert core.shift_of(crew.crew_seq, datetime(2027, 1, 31, 21, 0), session=s)["shift_kind"] == "야간"
        assert core.shift_of(crew.crew_seq, datetime(2027, 2, 1, 21, 0), session=s)["shift_kind"] == "조업외"
        other = core.crew_get("WC151-A", session=s)  # 패턴 없는 작업반은 1교대
        assert core.shift_of(other.crew_seq, datetime(2026, 12, 18, 20, 5), session=s)["shift_kind"] == "조업외"
        assert core.shift_of(other.crew_seq, datetime(2027, 1, 18, 9, 0), session=s)["shift_kind"] == "주간"


# ---------------------------------------------------------------- 9.5 작업자·작업반


def test_95_worker_get_by_key_and_emp_no(db, make_worker):  # 01 9.5 worker_get
    w = make_worker("TW001", plant="TP1", name="시험작업자")
    with db() as s:
        assert md.worker_get(w, session=s).emp_no == "TW001"
        assert md.worker_get("TW001", session=s).worker_seq == w
        assert md.worker_get("TW-없음", session=s) is None and md.worker_get(987654, session=s) is None


def test_95_worker_active(db, make_worker):  # 01 9.5 worker_active: 재직 + 계약기간 안
    reg = make_worker("TW010")
    ext = make_worker("TW011", ext=True, contract_from=date(2027, 1, 1), contract_to=date(2027, 12, 31))
    leave = make_worker("TW012", work_status="휴직")
    gone = make_worker("TW013", work_status="퇴직")
    with db() as s:
        assert md.worker_active(reg, date(2027, 1, 18), session=s)  # 계약 칸이 비면 제한 없음
        assert md.worker_active(ext, date(2027, 1, 1), session=s) and md.worker_active(ext, date(2027, 12, 31), session=s)
        assert not md.worker_active(ext, date(2026, 12, 31), session=s)
        assert not md.worker_active(ext, date(2028, 1, 1), session=s)
        assert md.worker_active(ext, datetime(2027, 6, 1, 3, 0), session=s)  # 일시도 받는다
        assert not md.worker_active(leave, date(2027, 1, 18), session=s)
        assert not md.worker_active(gone, date(2027, 1, 18), session=s)
        assert not md.worker_active(424242, date(2027, 1, 18), session=s)


def test_95_crew_get_and_crews_of_wc(db, make_plant):  # 01 9.5 crew_get, crews_of_wc
    plant = make_plant("TP1")
    with db() as s:
        wc = _wc(s, plant, "TWC5")
        b = _crew(s, plant, "TCB", wc_seq=wc, order=2)
        a = _crew(s, plant, "TCA", wc_seq=wc, order=1)
        _crew(s, plant, "TCX", wc_seq=wc, use=False)  # 사용 안 함은 뺀다
        _crew(s, plant, "TCO")  # 다른 워크센터
        assert md.crew_get(a, session=s).crew_cd == "TCA"
        assert md.crew_get("TCB", session=s).crew_seq == b
        assert md.crew_get(999999, session=s) is None
        assert md.crews_of_wc(wc, session=s) == [a, b]  # 순서 → 키 순
        assert md.crews_of_wc(999999, session=s) == []
        assert md.crew_get(s.scalars(select(MdCrew.crew_seq).where(MdCrew.crew_cd == "TCX")).one(),
                           session=s).use_yn is False  # crew_get은 사용 안 함도 준다


def test_95_crew_members_by_date(db, make_plant, make_worker):  # 01 9.5 crew_members: 그날의 명단
    plant = make_plant("TP1")
    w1, w2, w3 = make_worker("TW021"), make_worker("TW022"), make_worker("TW023")
    with db() as s:
        c = _crew(s, plant, "TC1")
        s.add_all([
            MdCrewMember(crew_seq=c, worker_seq=w2, from_date=date(2027, 1, 1), is_primary=False),
            MdCrewMember(crew_seq=c, worker_seq=w1, from_date=date(2027, 1, 1), to_date=date(2027, 1, 31), is_primary=True),
            MdCrewMember(crew_seq=c, worker_seq=w3, from_date=date(2027, 2, 1), is_primary=True),
        ])
        s.flush()
        assert md.crew_members(c, date(2027, 1, 18), session=s) == [
            {"worker_seq": w1, "is_primary": True}, {"worker_seq": w2, "is_primary": False}]  # 주 작업반이 먼저
        assert md.crew_members(c, date(2027, 1, 31), session=s)[0]["worker_seq"] == w1  # 종료일 포함
        assert [m["worker_seq"] for m in md.crew_members(c, date(2027, 2, 1), session=s)] == [w3, w2]
        assert md.crew_members(c, date(2026, 12, 31), session=s) == []


def test_95_crew_leader(db, make_plant, make_user, make_worker):  # 01 9.5 crew_leader: worker_seq + user_seq
    plant = make_plant("TP1")
    u = make_user("TWL1", groups=["FOREMAN"])
    no_account = make_worker("TW031")
    with db() as s:
        c1 = _crew(s, plant, "TC1", leader=u.worker_seq)
        c2 = _crew(s, plant, "TC2", leader=no_account)
        c3 = _crew(s, plant, "TC3")
        assert md.crew_leader(c1, session=s) == {"worker_seq": u.worker_seq, "user_seq": u.user_seq}
        assert md.crew_leader(c2, session=s) == {"worker_seq": no_account, "user_seq": None}
        assert md.crew_leader(c3, session=s) is None and md.crew_leader(999999, session=s) is None
        assert s.get(SyUser, u.user_seq).worker_seq == u.worker_seq


# ---------------------------------------------------------------- 9.5 기준정보 조회


def _item(s, no: str, **kw) -> int:
    row = dict(item_no=no, item_name=f"시험품목 {no}", spec="", asset_name="반제품", item_class_name=None, base_unit_cd="EA",
               base_unit_name="EA", proc_type=code("1107", "사내제작", session=s), is_lot=False, material="",
               item_status=code("1105", "사용", session=s), sec_grade=code("1511", "대외비", session=s),
               data_origin=code("1512", "자사", session=s), item_abbr="TI")
    row.update(kw)
    it = MdItem(**row, **SEED)
    s.add(it)
    s.flush()
    return it.item_seq


def _proc(s, cd: str) -> int:
    p = MdProc(proc_cd=cd, proc_name=f"시험공정 {cd}", proc_abbr=cd, is_proc_insp=False, is_last_default=False, sort_no=1,
               remark="", use_yn=True, **SEED)
    s.add(p)
    s.flush()
    return p.proc_seq


def test_95_item_proc_wc_lookup(db):  # 01 9.5 md_item, md_proc, md_wc (int 키 / 코드)
    with db() as s:
        i = _item(s, "TI-001")
        assert md.md_item("TI-001", session=s).item_seq == i and md.md_item(i, session=s).item_no == "TI-001"
        assert md.md_item("TI-없음", session=s) is None and md.md_item(999999, session=s) is None
        p = _proc(s, "TP50")
        assert md.md_proc("TP50", session=s).proc_seq == p and md.md_proc(p, session=s).proc_cd == "TP50"
        assert md.md_proc("TP99", session=s) is None
        assert md.md_wc("WC150", session=s).wc_name == "용접 1작업장"  # 시연 견본
        w = md.md_wc("WC150", session=s)
        assert md.md_wc(w.wc_seq, session=s).wc_cd == "WC150" and md.md_wc("WC999", session=s) is None
        assert core.md_item is md.md_item  # mes.core가 다시 내보낸다


def test_95_item_returns_deleted_rows_as_is(db):  # 01 7.8 삭제: 마스터는 지우지 않고 그대로 돌려준다
    with db() as s:
        i = _item(s, "TI-DEL")
        s.get(MdItem, i).erp_deleted = True
        s.flush()
        assert md.md_item("TI-DEL", session=s).erp_deleted is True


def test_95_routing_default_explicit_and_deleted(db):  # 01 9.5 md_routing, md_routing_by_cd + 7.8 삭제
    with db() as s:
        item = _item(s, "TI-002")
        p10, p20, p30 = _proc(s, "TP10"), _proc(s, "TP20"), _proc(s, "TP30")
        r1 = MdRouting(routing_cd="TR", routing_name="시험흐름", routing_rev="01", rev_name="1차", use_yn=True, **SEED)
        r2 = MdRouting(routing_cd="TR", routing_name="시험흐름", routing_rev="02", rev_name="2차", use_yn=True, **SEED)
        r3 = MdRouting(routing_cd="TX", routing_name="다른 흐름", routing_rev="01", rev_name="1차", use_yn=True, **SEED)
        s.add_all([r1, r2, r3])
        s.flush()
        for r, steps in ((r1, [(10, p10, False), (20, p20, True)]), (r2, [(10, p10, False), (20, p30, False), (30, p20, True)]),
                         (r3, [(10, p30, True)])):
            for n, p, last in steps:
                s.add(MdRoutingStep(routing_seq=r.routing_seq, step_no=n, proc_seq=p, is_last=last, **SEED))
        s.add(MdRoutingStep(routing_seq=r2.routing_seq, step_no=40, proc_seq=p10, is_last=False, **{**SEED, "erp_deleted": True}))
        s.add(MdItemRouting(item_seq=item, routing_seq=r1.routing_seq, is_default=False, **SEED))
        s.add(MdItemRouting(item_seq=item, routing_seq=r2.routing_seq, is_default=True, **SEED))
        s.add(MdItemRouting(item_seq=item, routing_seq=r3.routing_seq, is_default=False, **{**SEED, "erp_deleted": True}))
        s.flush()

        d = md.md_routing(item, session=s)  # 기본
        assert (d["routing_cd"], d["routing_rev"], d["routing_seq"]) == ("TR", "02", r2.routing_seq)
        assert [(x["step_no"], x["proc_cd"], x["is_last"]) for x in d["steps"]] == [
            (10, "TP10", False), (20, "TP30", False), (30, "TP20", True)]  # erp_deleted 순서 40은 뺀다
        assert d["steps"][0]["proc_seq"] == p10
        assert md.md_routing(item, "TR", "01", session=s)["routing_seq"] == r1.routing_seq  # 차수 지정
        assert md.md_routing(item, "TR", session=s)["routing_rev"] == "02"  # 차수 없이 유형만: 기본 표시가 있는 차수
        assert md.md_routing(item, "TX", session=s) is None  # 걸린 행이 erp_deleted
        assert md.md_routing(item, "TZ", session=s) is None
        assert md.md_routing(_item(s, "TI-003"), session=s) is None  # 공정흐름이 걸리지 않은 품목
        by = md.md_routing_by_cd("TR", "01", session=s)
        assert by["routing_seq"] == r1.routing_seq and [x["proc_cd"] for x in by["steps"]] == ["TP10", "TP20"]
        assert md.md_routing_by_cd("TR", session=s)["routing_rev"] == "02"  # 차수 없으면 가장 높은 사용 차수
        assert md.md_routing_by_cd("TR", "09", session=s) is None and md.md_routing_by_cd("TQ", "01", session=s) is None


def test_95_item_proc_wc_candidates(db, make_plant):  # 01 9.5 md_item_proc_wc: 기본이 먼저, erp_deleted는 뺀다
    plant = make_plant("TP1")
    with db() as s:
        item = _item(s, "TI-004")
        a, b, c = _wc(s, plant, "TWA"), _wc(s, plant, "TWB"), _wc(s, plant, "TWC")
        for wc, default, deleted in ((b, False, False), (a, True, False), (c, False, True)):
            s.add(MdItemProcWc(item_seq=item, routing_seq=7, step_no=10, wc_seq=wc, is_default=default, proc_item_name="공정품",
                               proc_item_no="TI-004-P", std_time_min=30, **{**SEED, "erp_deleted": deleted}))
        s.flush()
        rows = md.md_item_proc_wc(item, 7, 10, session=s)
        assert [(r["wc_cd"], r["is_default"]) for r in rows] == [("TWA", True), ("TWB", False)]
        assert rows[0]["wc_seq"] == a and rows[0]["proc_item_name"] == "공정품" and rows[0]["std_time_min"] == 30
        assert md.md_item_proc_wc(item, 7, 20, session=s) == []


def test_95_bom_latest_rev_and_deleted(db):  # 01 9.5 md_bom: 차수를 안 주면 가장 높은 차수, erp_deleted는 뺀다
    from decimal import Decimal

    with db() as s:
        parent, c1, c2 = _item(s, "TI-P"), _item(s, "TI-C1"), _item(s, "TI-C2")
        common = dict(parent_item_seq=parent, unit_cd="EA", valid_from=date(2026, 1, 1), valid_to=date(2099, 12, 31))
        s.add_all([
            MdBom(bom_rev="01", serl=1, child_item_seq=c1, qty_numer=Decimal(2), qty_denom=Decimal(1), **common, **SEED),
            MdBom(bom_rev="02", serl=2, child_item_seq=c2, qty_numer=Decimal(3), qty_denom=Decimal(2), **common, **SEED),
            MdBom(bom_rev="02", serl=1, child_item_seq=c1, qty_numer=Decimal(1), qty_denom=Decimal(1), **common, **SEED),
            MdBom(bom_rev="02", serl=3, child_item_seq=c1, qty_numer=Decimal(9), qty_denom=Decimal(1), **common,
                  **{**SEED, "erp_deleted": True}),
        ])
        s.flush()
        rows = md.md_bom(parent, session=s)
        assert [(r["bom_rev"], r["serl"], r["child_item_seq"]) for r in rows] == [("02", 1, c1), ("02", 2, c2)]
        assert rows[1]["qty"] == Decimal("1.5") and rows[1]["qty_numer"] == Decimal(3) and rows[1]["unit_cd"] == "EA"
        assert [r["bom_rev"] for r in md.md_bom(parent, "01", session=s)] == ["01"]
        assert md.md_bom(c1, session=s) == []


def test_95_proc_insp_items_per_party(db):  # 01 9.5 md_proc_insp_items: 키가 (공정, 검사항목, 검사주체) — 같은 검사항목이 주체마다 한 줄
    with db() as s:
        p = _proc(s, "TP70")
        rt = MdInspItem(insp_item_cd="TRT", insp_item_name="시험 RT", is_incoming=False, is_process=True, is_final=False,
                        method="RT", judge_kind="P", std_value="", unit_name="", use_yn=True, **SEED)
        vt = MdInspItem(insp_item_cd="TVT", insp_item_name="시험 VT", is_incoming=False, is_process=True, is_final=False,
                        method="VT", judge_kind="P", std_value="", unit_name="", use_yn=True, **SEED)
        s.add_all([rt, vt])
        s.flush()
        self_ = code("6032", "자체", session=s)
        orderer = code("6032", "발주처", session=s)
        cert = code("6032", "공인검사원", session=s)
        h, w = code("6033", "H", session=s), code("6033", "W", session=s)
        s.add_all([
            MdProcInspItem(proc_seq=p, insp_item_seq=rt.insp_item_seq, insp_party=cert, sort_no=10, witness_kind=h,
                           is_required=True, **SEED),
            MdProcInspItem(proc_seq=p, insp_item_seq=rt.insp_item_seq, insp_party=self_, sort_no=10, is_required=True, **SEED),
            MdProcInspItem(proc_seq=p, insp_item_seq=rt.insp_item_seq, insp_party=orderer, sort_no=10, witness_kind=w,
                           is_required=False, **SEED),
            MdProcInspItem(proc_seq=p, insp_item_seq=vt.insp_item_seq, insp_party=self_, sort_no=20, is_required=True, **SEED),
            MdProcInspItem(proc_seq=p, insp_item_seq=vt.insp_item_seq, insp_party=cert, sort_no=20, is_required=True,
                           **{**SEED, "erp_deleted": True}),
        ])
        s.flush()
        rows = md.md_proc_insp_items(p, session=s)
        assert len(rows) == 4  # erp_deleted 한 줄은 뺀다
        rt_rows = [r for r in rows if r["insp_item_cd"] == "TRT"]
        assert sorted(r["insp_party_name"] for r in rt_rows) == ["공인검사원", "발주처", "자체"]  # 같은 검사항목이 주체마다 한 줄
        by_party = {r["insp_party_name"]: r for r in rt_rows}
        assert by_party["공인검사원"]["witness_name"] == "H" and by_party["공인검사원"]["is_required"] is True
        assert by_party["발주처"]["witness_name"] == "W" and by_party["발주처"]["is_required"] is False
        assert by_party["자체"]["witness_kind"] is None and by_party["자체"]["insp_item"].insp_item_cd == "TRT"
        assert [r["insp_item_cd"] for r in rows][-1] == "TVT"  # 순서(sort_no) 순
        assert md.md_proc_insp_items(999999, session=s) == []


def test_95_code_lookups(db, make_plant):  # 01 9.5 md_insp_item, md_defect_type, md_defect_cause, md_wh, md_cust, md_plant_of
    plant = make_plant("TP1")
    with db() as s:
        it = MdInspItem(insp_item_cd="TIN1", insp_item_name="시험 검사항목", is_incoming=True, is_process=False, is_final=False,
                        method="치수", judge_kind="N", std_value="", unit_name="mm", use_yn=False, **SEED)
        s.add(it)
        s.flush()
        s.add(MdDefectType(defect_type_cd="TDT1", defect_type_name="시험 불량", insp_item_seq=it.insp_item_seq, use_yn=True, **SEED))
        s.add(MdDefectCause(defect_cause_cd="TDC1", defect_cause_name="시험 원인", use_yn=True, **SEED))
        s.add(MdWh(wh_cd="TWH1", wh_name="시험창고", plant_seq=plant, wh_type=code("1111", "자재창고", session=s), use_yn=True, **SEED))
        s.add(MdCust(cust_cd="TCU1", cust_name="시험거래처(주)", biz_reg_no="9999900000", cust_kinds="1101003",
                     trade_status=code("1104", "거래중", session=s), **SEED))
        s.flush()
        assert md.md_insp_item("TIN1", session=s).use_yn is False  # 사용여부 포함
        assert md.md_defect_type("TDT1", session=s).insp_item_seq == it.insp_item_seq
        assert md.md_defect_cause("TDC1", session=s).defect_cause_name == "시험 원인"
        assert md.md_wh("TWH1", session=s).plant_seq == plant
        assert md.md_cust("TCU1", session=s).cust_name == "시험거래처(주)"
        assert md.md_plant_of("TP1", session=s).plant_seq == plant
        for fn in (md.md_insp_item, md.md_defect_type, md.md_defect_cause, md.md_wh, md.md_cust, md.md_plant_of):
            assert fn("없는-코드", session=s) is None
        assert md.md_plant_of("S1", session=s) is None  # 생산 사업단위가 아닌 서울사무소는 공장이 아니다
        assert md.md_insp_item("RT", session=s).method == "RT"  # 시연 견본
        assert md.md_cust("C00004", session=s).cust_name == "한결비파괴검사(주)"
        assert md.md_wh("P1-OS01", session=s).wh_name == "대성정밀 외주창고"


def test_95_core_reexports():  # 01 9.5: 02~06은 mes.core에서 가져온다
    for name in ("worker_get", "worker_active", "crew_get", "crews_of_wc", "crew_members", "crew_leader", "shift_of", "md_item",
                 "md_routing", "md_routing_by_cd", "md_proc", "md_wc", "md_item_proc_wc", "md_bom", "md_proc_insp_items",
                 "md_insp_item", "md_defect_type", "md_defect_cause", "md_wh", "md_cust", "md_plant_of"):
        assert name in core.__all__ and getattr(core, name) is getattr(md, name)


def test_95_default_session_is_used(db, make_worker):  # core.py 머리말: session=을 주지 않으면 열린 세션을 쓴다
    w = make_worker("TW041")
    with db():
        assert md.worker_get("TW041").worker_seq == w
