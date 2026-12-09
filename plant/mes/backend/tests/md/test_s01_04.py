"""01-04 조업시간등록 (01 5.4절, 7.9절, 7.2절). 날짜는 오늘(`clock.today()`) 기준 상대값으로 잡는다."""

from __future__ import annotations

from datetime import date, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdCrewShift, MdPlantCalendar, MdShift

from .helpers import err_fields, grant_plants, make_crew, make_wc, prodctl

P = "/api/v1/mes/md/01-04"
DAY, NIGHT = "주간", "야간"


def _d(days: int) -> str:
    return (clock.today() + timedelta(days=days)).isoformat()


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _save(c, shift=(), pattern=(), calendar=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"shift": list(shift), "pattern": list(pattern),
                                                              "calendar": list(calendar)}})


def _shift(plant, kind=DAY, start="08:00", end="17:00", valid_from=None, **kw):
    return {"_state": "A", "plant_seq": plant, "shift_kind": code("1506", kind), "start_time": start, "end_time": end,
            "valid_from": valid_from or _d(30), **kw}


def _pat(crew, pattern="2교대(주간·야간)", frm=None, to=None, reason="시험 사유", **kw):
    return {"_state": "A", "crew_seq": crew, "from_date": frm or _d(30), "to_date": to, "pattern": code("1507", pattern),
            "reason": reason, **kw}


def _env(make_user, login_as, db, make_plant):
    c, u = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    crew = make_crew(db, tp1, make_wc(db, tp1, "TWC04"), "TC-04A")
    return c, u, tp1, crew


def _db_shift(db, plant, kind, valid_from, **kw):
    with db() as s:
        sh = MdShift(plant_seq=plant, shift_kind=code("1506", kind, session=s), start_time=time(8), end_time=time(17),
                     crosses_midnight=False, valid_from=valid_from, use_yn=True, **kw)
        s.add(sh)
        s.flush()
        return sh.shift_seq


def _db_pattern(db, crew, frm, to, pattern="2교대(주간·야간)"):
    with db() as s:
        p = MdCrewShift(crew_seq=crew, from_date=frm, to_date=to, pattern=code("1507", pattern, session=s), reason="기존")
        s.add(p)
        s.flush()
        return p.crew_shift_seq


def test_def(make_user, login_as, db, make_plant):  # 01 5.4: 버튼·조회조건·탭·시트 열 (항목명 글자 그대로)
    c, *_ = _env(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"] and "head" in d and d["head"] is None
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일"] and d["cond"][0]["required"] is True
    assert [t["label"] for t in d["tabs"]] == ["조업구분", "작업반 조업 패턴", "공장 달력"]
    sh = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert sh["shift"][:11] == ["조업구분", "시작시각", "종료시각", "휴게1 시작", "휴게1 종료", "휴게2 시작", "휴게2 종료",
                               "자정 넘김", "적용시작일", "사용여부", "최종작업자"]
    assert sh["pattern"] == ["작업반", "적용시작일", "적용종료일", "조업패턴", "사유", "근거", "등록자", "등록일시"]
    assert sh["calendar"][:4] == ["일자", "달력구분", "대상 조업", "비고"]
    cols = {f["name"]: f for f in d["sheets"][0]["columns"]}
    assert cols["crosses_midnight"]["readonly"] is True  # 자정 넘김(회색, 자동)


def test_query_seed_p1(admin, db):  # 시연 자료 3.6절: P1 조업구분(주간 08~17 휴게 12~13, 야간 20~05 자정 넘김), WC150-A 2교대
    from mes.modules.md.models import MdPlant

    with db() as s:
        p1 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq
    r = _q(admin, p1, base_date="2027-01-18")
    shifts = {code_name(x["shift_kind"]): x for x in r["shift"]["rows"]}
    assert shifts["주간"]["start_time"] == "08:00" and shifts["주간"]["break1_from"] == "12:00" and not shifts["주간"]["crosses_midnight"]
    assert shifts["야간"]["end_time"] == "05:00" and shifts["야간"]["crosses_midnight"] is True
    pats = r["pattern"]["rows"]
    assert [p["crew_cd"] for p in pats] == ["WC150-A"] and pats[0]["pattern_nm"] == "2교대(주간·야간)"
    assert pats[0]["from_date"] == "2027-01-18" and pats[0]["to_date"] == "2027-02-28"
    # 기준일이 패턴 끝 뒤면 패턴이 보이지 않는다
    assert _q(admin, p1, base_date="2027-03-01")["pattern"]["rows"] == []


def test_72_scope(make_user, login_as, db, make_plant):  # 01 7.2: 읽기 공장만 조회, 쓰기 공장만 저장
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    u = make_user("tq04", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tq04")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 200
    assert _save(c, shift=[_shift(tp1)]).status_code == 403  # 읽기만 있는 공장
    crew = make_crew(db, tp1, make_wc(db, tp1, "TWC04R"), "TC-04R")
    assert _save(c, pattern=[_pat(crew)]).status_code == 403  # 패턴은 작업반의 공장으로 본다
    assert _save(c, calendar=[{"_state": "A", "plant_seq": tp1, "cal_date": _d(5), "cal_kind": code("1508", "휴무일")}]).status_code == 403
    assert _save(c, shift=[_shift(tp2)]).status_code == 403  # 읽지도 못하는 공장


# ---------------------------------------------------------------- 조업구분


def test_shift_create_cross_midnight_and_breaks(make_user, login_as, db, make_plant):  # 01 5.4 조업구분 / 6.7 자정 넘김(자동)
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    resp = _save(c, shift=[_shift(tp1, DAY, "08:00", "17:00", break1_from="12:00", break1_to="13:00"),
                           _shift(tp1, NIGHT, "20:00", "05:00", break1_from="00:00", break1_to="01:00",
                                  crosses_midnight=False)])  # 요청의 자정 넘김은 믿지 않는다
    assert resp.status_code == 200, resp.text
    rows = {code_name(r["shift_kind"]): r for r in _q(c, tp1, base_date=_d(0))["shift"]["rows"]}
    assert rows["주간"]["crosses_midnight"] is False and rows["주간"]["break1_to"] == "13:00" and rows["주간"]["break2_from"] is None
    assert rows["야간"]["crosses_midnight"] is True and rows["야간"]["end_time"] == "05:00"
    assert rows["야간"]["updated_by_nm"] is None or rows["야간"]["valid_from"] == _d(30)


def test_shift_time_and_break_validation(make_user, login_as, db, make_plant):  # 01 5.4 시각 형식·휴게는 시작·종료 짝
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    for bad in ("25:00", "8", "08:60", "abc"):
        resp = _save(c, shift=[_shift(tp1, start=bad)])
        assert resp.status_code == 422 and ("shift", 0, "start_time") in err_fields(resp), bad
    resp = _save(c, shift=[_shift(tp1, break1_from="12:00")])
    assert resp.status_code == 422 and ("shift", 0, "break1_to") in err_fields(resp)
    resp = _save(c, shift=[_shift(tp1, break2_to="13:00")])
    assert resp.status_code == 422 and ("shift", 0, "break2_from") in err_fields(resp)


def test_shift_history_by_valid_from(make_user, login_as, db, make_plant):  # 01 5.4: 정의는 적용시작일로 이력을 남긴다
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    assert _save(c, shift=[_shift(tp1, DAY, valid_from=_d(10))]).status_code == 200
    resp = _save(c, shift=[_shift(tp1, DAY, valid_from=_d(10))])  # (공장, 조업구분, 적용시작일) 유일
    assert resp.status_code == 422 and ("shift", 0, "valid_from") in err_fields(resp)
    assert _save(c, shift=[_shift(tp1, DAY, "07:00", "16:00", valid_from=_d(40))]).status_code == 200  # 새 정의는 다른 적용시작일로
    resp = _save(c, shift=[_shift(tp1, DAY, valid_from=_d(-3))])  # 정의가 이미 있는데 과거 날짜로 새 정의
    assert resp.status_code == 422 and ("shift", 0, "valid_from") in err_fields(resp)
    # 그 조업구분의 첫 정의는 지난 날짜도 된다
    assert _save(c, shift=[_shift(tp1, NIGHT, "20:00", "05:00", valid_from=_d(-100))]).status_code == 200


def test_shift_in_effect_locked(make_user, login_as, db, make_plant):  # 01 5.4: 이미 시행된 정의는 고칠 수 없다(사용여부만)
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    seq = _db_shift(db, tp1, DAY, clock.today() - timedelta(days=5))
    row = [r for r in _q(c, tp1)["shift"]["rows"] if r["shift_seq"] == seq][0]
    resp = _save(c, shift=[{**row, "_state": "U", "start_time": "07:00"}])
    assert resp.status_code == 409
    resp = _save(c, shift=[{**row, "_state": "U", "valid_from": _d(3)}])
    assert resp.status_code == 409
    assert _save(c, shift=[{**row, "_state": "D"}]).status_code == 409
    assert _save(c, shift=[{**row, "_state": "U", "use_yn": False}]).status_code == 200  # 사용여부는 바꿀 수 있다
    with db() as s:
        sh = s.get(MdShift, seq)
        assert sh.use_yn is False and sh.start_time == time(8)


def test_shift_future_editable_and_deletable(make_user, login_as, db, make_plant):  # 01 5.4: 시행 전 정의는 고치고 지운다
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    assert _save(c, shift=[_shift(tp1, DAY, valid_from=_d(20))]).status_code == 200
    row = [r for r in _q(c, tp1)["shift"]["rows"] if r["valid_from"] == _d(20)][0]
    resp = _save(c, shift=[{**row, "_state": "U", "start_time": "06:30", "end_time": "05:00"}])
    assert resp.status_code == 200, resp.text
    row = [r for r in _q(c, tp1)["shift"]["rows"] if r["valid_from"] == _d(20)][0]
    assert row["start_time"] == "06:30" and row["crosses_midnight"] is True
    assert _save(c, shift=[{**row, "_state": "D"}]).status_code == 200
    assert not [r for r in _q(c, tp1)["shift"]["rows"] if r["valid_from"] == _d(20)]


def test_shift_base_date_filter(make_user, login_as, db, make_plant):  # 기준일: 시행 중인 정의와 그 뒤 정의만 보인다(12절)
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    _db_shift(db, tp1, DAY, clock.today() - timedelta(days=100))
    _db_shift(db, tp1, DAY, clock.today() - timedelta(days=10))
    _db_shift(db, tp1, DAY, clock.today() + timedelta(days=10))
    rows = _q(c, tp1)["shift"]["rows"]
    assert [r["valid_from"] for r in rows] == [_d(-10), _d(10)]
    assert [r["valid_from"] for r in _q(c, tp1, base_date=_d(-50))["shift"]["rows"]] == [_d(-100), _d(-10), _d(10)]


# ---------------------------------------------------------------- 작업반 조업 패턴


def test_pattern_create_and_fields(make_user, login_as, db, make_plant):  # 01 5.4 탭 [작업반 조업 패턴]
    c, u, tp1, crew = _env(make_user, login_as, db, make_plant)
    resp = _save(c, pattern=[_pat(crew, frm=_d(10), to=_d(40), ref_text="CU-001")])
    assert resp.status_code == 200, resp.text
    r = _q(c, tp1)["pattern"]["rows"][0]
    assert r["crew_cd"] == "TC-04A" and r["pattern_nm"] == "2교대(주간·야간)" and r["ref_text"] == "CU-001"
    assert r["reason"] == "시험 사유" and r["created_by_nm"] and r["created_at"] and r["from_date"] == _d(10)
    resp = _save(c, pattern=[_pat(crew, frm=_d(50), reason="  ")])  # 사유★
    assert resp.status_code == 422 and ("pattern", 0, "reason") in err_fields(resp)
    resp = _save(c, pattern=[_pat(crew, frm=_d(50), to=_d(49))])
    assert resp.status_code == 422 and ("pattern", 0, "to_date") in err_fields(resp)


def test_pattern_periods_cannot_overlap(make_user, login_as, db, make_plant):  # 01 5.4: 한 작업반의 패턴 기간은 겹칠 수 없다
    c, _, tp1, crew = _env(make_user, login_as, db, make_plant)
    other = make_crew(db, tp1, make_wc(db, tp1, "TWC04B"), "TC-04B")
    assert _save(c, pattern=[_pat(crew, frm=_d(10), to=_d(20))]).status_code == 200
    for frm, to in ((_d(15), _d(25)), (_d(5), _d(10)), (_d(12), _d(14)), (_d(20), None), (_d(5), None)):
        resp = _save(c, pattern=[_pat(crew, frm=frm, to=to)])
        assert resp.status_code == 422 and ("pattern", 0, "from_date") in err_fields(resp), (frm, to)
    assert _save(c, pattern=[_pat(crew, frm=_d(21), to=_d(30))]).status_code == 200  # 이어 붙는 기간은 된다
    assert _save(c, pattern=[_pat(other, frm=_d(10), to=_d(20))]).status_code == 200  # 다른 작업반은 상관없다
    # 같은 저장 안의 두 행
    resp = _save(c, pattern=[_pat(other, frm=_d(100), to=_d(110)), _pat(other, frm=_d(105), to=_d(120))])
    assert resp.status_code == 422
    # 고쳐서 겹치게 하는 것도 막는다
    row = [r for r in _q(c, tp1, base_date=_d(21))["pattern"]["rows"] if r["crew_cd"] == "TC-04A"][0]
    resp = _save(c, pattern=[{**row, "_state": "U", "from_date": _d(15)}])
    assert resp.status_code == 422 and ("pattern", 0, "from_date") in err_fields(resp)


def test_pattern_past_locked(make_user, login_as, db, make_plant):  # 01 5.4: 지난 날짜의 패턴은 고칠 수 없다
    c, _, tp1, crew = _env(make_user, login_as, db, make_plant)
    resp = _save(c, pattern=[_pat(crew, frm=_d(-3), to=_d(5))])  # 새 패턴이 과거에서 시작
    assert resp.status_code == 422 and ("pattern", 0, "from_date") in err_fields(resp)
    seq = _db_pattern(db, crew, clock.today() - timedelta(days=10), None)  # 시행 중(끝 없음)
    row = _q(c, tp1)["pattern"]["rows"][0]
    assert row["crew_shift_seq"] == seq
    assert _save(c, pattern=[{**row, "_state": "U", "pattern": code("1507", "휴무")}]).status_code == 409  # 패턴 값
    assert _save(c, pattern=[{**row, "_state": "U", "from_date": _d(-5)}]).status_code == 409  # 시작일
    assert _save(c, pattern=[{**row, "_state": "D"}]).status_code == 409  # 지우기
    assert _save(c, pattern=[{**row, "_state": "U", "to_date": _d(-4)}]).status_code == 409  # 지난 날을 빼는 종료일
    resp = _save(c, pattern=[{**row, "_state": "U", "to_date": _d(20), "reason": "종료 예정", "ref_text": "CU-002"}])
    assert resp.status_code == 200, resp.text  # 오늘 이후로 끝을 정하는 것은 된다
    with db() as s:
        p = s.get(MdCrewShift, seq)
        assert p.to_date == clock.today() + timedelta(days=20) and p.reason == "종료 예정"
    # 끝이 이미 지난 패턴은 종료일도 못 바꾼다
    done = _db_pattern(db, crew, clock.today() - timedelta(days=50), clock.today() - timedelta(days=20))
    row2 = [r for r in _q(c, tp1, base_date=_d(-60))["pattern"]["rows"] if r["crew_shift_seq"] == done][0]
    assert _save(c, pattern=[{**row2, "_state": "U", "to_date": _d(-10)}]).status_code == 409


def test_pattern_future_free(make_user, login_as, db, make_plant):  # 시작 전인 패턴은 고치고 지운다
    c, _, tp1, crew = _env(make_user, login_as, db, make_plant)
    assert _save(c, pattern=[_pat(crew, frm=_d(10), to=_d(20))]).status_code == 200
    row = _q(c, tp1)["pattern"]["rows"][0]
    resp = _save(c, pattern=[{**row, "_state": "U", "pattern": code("1507", "휴무"), "from_date": _d(12)}])
    assert resp.status_code == 200, resp.text
    row = _q(c, tp1)["pattern"]["rows"][0]
    assert row["pattern_nm"] == "휴무" and row["from_date"] == _d(12)
    resp = _save(c, pattern=[{**row, "_state": "U", "from_date": _d(-2)}])  # 과거로 당기는 것은 안 된다
    assert resp.status_code == 422 and ("pattern", 0, "from_date") in err_fields(resp)
    other = make_crew(db, tp1, make_wc(db, tp1, "TWC04C"), "TC-04C")
    resp = _save(c, pattern=[{**row, "_state": "U", "crew_seq": other}])  # 작업반은 바꿀 수 없다
    assert resp.status_code == 422 and ("pattern", 0, "crew_seq") in err_fields(resp)
    assert _save(c, pattern=[{**row, "_state": "D"}]).status_code == 200
    assert _q(c, tp1)["pattern"]["rows"] == []


# ---------------------------------------------------------------- 공장 달력


def _cal(plant, d, kind="휴무일", target=None, **kw):
    return {"_state": "A", "plant_seq": plant, "cal_date": d, "cal_kind": code("1508", kind),
            "target_shift": code("1506", target) if target else None, **kw}


def test_calendar_add_update_delete(make_user, login_as, db, make_plant):  # 01 5.4 탭 [공장 달력]
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    resp = _save(c, calendar=[_cal(tp1, _d(5), "휴무일", remark="창립기념일"), _cal(tp1, _d(6), "특근일", "야간")])
    assert resp.status_code == 200, resp.text
    rows = {r["cal_date"]: r for r in _q(c, tp1)["calendar"]["rows"]}
    assert rows[_d(5)]["cal_kind_nm"] == "휴무일" and rows[_d(5)]["target_shift"] is None and rows[_d(5)]["remark"] == "창립기념일"
    assert rows[_d(6)]["target_shift_nm"] == "야간"
    resp = _save(c, calendar=[{**rows[_d(5)], "_state": "U", "cal_kind": code("1508", "특근일"), "target_shift": code("1506", "주간")}])
    assert resp.status_code == 200, resp.text
    assert {r["cal_date"]: r for r in _q(c, tp1)["calendar"]["rows"]}[_d(5)]["cal_kind_nm"] == "특근일"
    assert _save(c, calendar=[{**rows[_d(6)], "_state": "D"}]).status_code == 200
    assert _d(6) not in {r["cal_date"] for r in _q(c, tp1)["calendar"]["rows"]}


def test_calendar_rules(make_user, login_as, db, make_plant):  # 01 5.4: 일자 유일, 지난 날짜는 고칠 수 없다
    c, _, tp1, _ = _env(make_user, login_as, db, make_plant)
    assert _save(c, calendar=[_cal(tp1, _d(8))]).status_code == 200
    resp = _save(c, calendar=[_cal(tp1, _d(8))])
    assert resp.status_code == 422 and ("calendar", 0, "cal_date") in err_fields(resp)
    resp = _save(c, calendar=[_cal(tp1, _d(-1))])
    assert resp.status_code == 422 and ("calendar", 0, "cal_date") in err_fields(resp)
    resp = _save(c, calendar=[_cal(tp1, _d(9)), _cal(tp1, _d(9))])
    assert resp.status_code == 422
    with db() as s:  # 지난 날짜의 달력 행(이미 있던 것)은 고치지도 지우지도 못한다
        past = clock.today() - timedelta(days=3)
        s.add(MdPlantCalendar(plant_seq=tp1, cal_date=past, cal_kind=code("1508", "휴무일", session=s)))
    row = {"plant_seq": tp1, "cal_date": _d(-3), "cal_kind": code("1508", "특근일")}
    assert _save(c, calendar=[{**row, "_state": "U"}]).status_code == 409
    assert _save(c, calendar=[{**row, "_state": "D"}]).status_code == 409
    assert _q(c, tp1, base_date=_d(-3))["calendar"]["rows"][0]["cal_date"] == _d(-3)


def test_all_saved_together_is_atomic(make_user, login_as, db, make_plant):  # 저장 한 번은 트랜잭션 하나
    c, _, tp1, crew = _env(make_user, login_as, db, make_plant)
    resp = _save(c, shift=[_shift(tp1, DAY, valid_from=_d(77))], pattern=[_pat(crew, frm=_d(-9))])  # 뒤 시트가 틀리다
    assert resp.status_code == 422
    assert not [r for r in _q(c, tp1)["shift"]["rows"] if r["valid_from"] == _d(77)]


def test_71_permissions(make_user, login_as, db, make_plant):  # 01 7.1
    tp1 = make_plant("TP1")
    make_user("tw04", ["WORKER"])
    assert login_as("tw04").post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 403
    u = make_user("tv04", ["VIEWER"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[tp1])
    c = login_as("tv04")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 200
    assert _save(c, shift=[_shift(tp1)]).status_code == 403  # 읽기만


def test_cond_requires_plant(admin):  # 조회조건 공장★
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and ("cond", None, "plant_seq") in err_fields(r)
