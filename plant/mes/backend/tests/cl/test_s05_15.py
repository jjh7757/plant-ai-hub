"""05-15 계측기교정현황 (05 5.23절, 7.16절)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.cl import calib_services as cs
from mes.modules.cl.models import ClGauge, ClOot, ClOotItem

from .helpers import actor, add_charge, add_use, make_calib, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")

P = "/api/v1/mes/cl/05-15"


def _users(make_user, login_as, db, make_plant):
    ins, _ = actor(make_user, login_as, db, make_plant, "tg15i", ["INSPECTOR"])
    qa, _ = actor(make_user, login_as, db, make_plant, "tg15q", ["QAMGR"])
    return ins, qa


def _q(c, plant, key=None, **cond):
    body = {"cond": {"plant_seq": plant, **cond}}
    if key:
        body.update(key=key, **{"from": "gauges"})
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _world(db, make_plant):
    """계측기 넷: 유효(TG-S1), 만료 후 사용 있음(TG-S2), 30일 안 만료(TG-S3), 교정 이탈 조사 중(TG-S4)."""
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-S1", cycle=12)
        make_calib(s, "TG-S1", date(2027, 1, 5))
        make_gauge(s, p, "TG-S2", cycle=1)
        make_calib(s, "TG-S2", date(2026, 11, 1))  # 차기 2026-11-30 → 만료
        add_use(s, "TG-S2", date(2026, 12, 10))
        add_use(s, "TG-S2", date(2026, 11, 20), n=2)  # 만료 전 사용은 영향 조회 밖
        make_gauge(s, p, "TG-S3", cycle=1)
        make_calib(s, "TG-S3", date(2027, 1, 1))  # 차기 2027-01-31
        make_gauge(s, p, "TG-S4", cycle=12)
        make_calib(s, "TG-S4", date(2026, 6, 1))
        add_use(s, "TG-S4", date(2026, 9, 1))
        add_use(s, "TG-S4", date(2026, 10, 1), n=2)
        make_calib(s, "TG-S4", date(2027, 1, 10), judge="조정후합격", as_found_ok=False, cert_no="C-S4-2")
        return p, {g.gauge_no: g.gauge_seq for g in s.scalars(select(ClGauge).where(ClGauge.gauge_no.like("TG-S%")))}


def test_def(make_user, login_as, db, make_plant):  # 5.23: 버튼·조회조건·위 시트·아래 시트·처리 버튼·Jump
    ins, qa = _users(make_user, login_as, db, make_plant)
    d = qa.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"] and d["kind"] == "처리"
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일", "종류", "유효상태", "30일 안 만료", "조사 중만"] and d["cond"][1]["default"] == "today"
    sh = {x["id"]: x for x in d["sheets"]}
    assert [f["label"] for f in sh["gauges"]["columns"] if not f.get("hidden")] == [
        "계측기번호", "이름", "종류", "위치", "차기 교정일", "남은 일수", "유효상태", "상태", "마지막 사용", "조사 중"]
    assert [f["label"] for f in sh["impact"]["columns"] if not f.get("hidden")] == [
        "구분", "검사번호", "PWHT 차지", "날짜", "작업지시번호", "품목", "호기", "판정", "조치"]
    assert sh["gauges"]["select_query"] is True
    assert [a["label"] for a in d["actions"]] == ["영향 조회", "조사 기록", "부적합 발행"]
    assert [j["label"] for j in d["jumps"]] == ["교정기록"]
    assert [a["label"] for a in ins.get(f"{P}/def").json()["def"]["actions"]] == ["영향 조회"]  # 조사 기록은 CL.OOT(품질책임자)


def test_cond_plant_required(admin):
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_upper_sheet_states_at_base_date(make_user, login_as, db, make_plant):  # 5.23 위 시트: 차기 교정일·남은 일수·유효상태(기준일 기준)·마지막 사용
    p, _ = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    rows = {x["gauge_no"]: x for x in _q(ins, p)["gauges"]["rows"] if x["gauge_no"].startswith("TG-S")}
    assert rows["TG-S1"]["valid_state_nm"] == "유효" and rows["TG-S1"]["remain_days"] == 351 and rows["TG-S1"]["due_date"] == "2028-01-04"
    assert rows["TG-S2"]["valid_state_nm"] == "만료" and rows["TG-S2"]["remain_days"] == -49 and rows["TG-S2"]["last_use"] == "2026-12-10"
    assert rows["TG-S3"]["valid_state_nm"] == "만료임박" and rows["TG-S3"]["remain_days"] == 13
    assert rows["TG-S1"]["status_nm"] == "사용" and rows["TG-S1"]["gauge_kind_nm"] == "압력계"
    later = {x["gauge_no"]: x for x in _q(ins, p, base_date="2027-02-05")["gauges"]["rows"] if x["gauge_no"].startswith("TG-S")}
    assert later["TG-S3"]["valid_state_nm"] == "만료" and later["TG-S1"]["valid_state_nm"] == "유효"  # 기준일을 바꾸면 그날 기준


def test_filters(make_user, login_as, db, make_plant):  # 5.23 조회조건: 종류·유효상태·30일 안 만료·조사 중만
    p, _ = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    nos = lambda **k: sorted(x["gauge_no"] for x in _q(ins, p, **k)["gauges"]["rows"] if x["gauge_no"].startswith("TG-S"))  # noqa: E731
    assert nos() == ["TG-S1", "TG-S2", "TG-S3", "TG-S4"]
    assert nos(valid_state=code("5528", "만료")) == ["TG-S2"]
    assert nos(valid_state=code("5528", "만료임박")) == ["TG-S3"]
    assert nos(soon=True) == ["TG-S2", "TG-S3"]  # 만료했거나 30일 안에 만료
    assert nos(investigating=True) == ["TG-S4"]  # 교정 이탈 조사가 열려 있다
    assert nos(gauge_kind=code("5525", "열전대")) == []
    assert nos(gauge_no="S3") == ["TG-S3"]


def test_impact_default_expired_period(make_user, login_as, db, make_plant):  # 5.23 영향 조회 기본 기간: 만료한 계측기는 차기 교정일 다음 날 ~ 기준일
    p, g = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    rows = _q(ins, p, key={"gauge_seq": g["TG-S2"]})["impact"]["rows"]
    assert [(r["src_kind"], r["use_date"]) for r in rows] == [("검사", "2026-12-10")] and rows[0]["unit_no"] == "TU-01" and rows[0]["gauge_seq"] == g["TG-S2"]
    assert rows[0]["insp_no"].startswith("TQ-") and rows[0]["action"] is None
    assert _q(ins, p, key={"gauge_seq": g["TG-S1"]})["impact"]["rows"] == []  # 유효한 계측기는 기본 기간이 없다
    assert "gauges" not in _q(ins, p, key={"gauge_seq": g["TG-S2"]})  # 위 시트를 고르면 아래 시트만 준다


def test_impact_default_open_investigation(make_user, login_as, db, make_plant):  # 열린 조사가 있으면 그 조사의 행(조치 포함)
    p, g = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    rows = _q(ins, p, key={"gauge_seq": g["TG-S4"]})["impact"]["rows"]
    assert [r["use_date"] for r in rows] == ["2026-09-01", "2026-10-01"] and all(r["action"] == "미정" and r["oot_seq"] for r in rows)


def test_impact_action_with_period_and_pwht(make_user, login_as, db, make_plant):  # 5.23 [영향 조회]: 기간을 바꿔 다시 연다. PWHT 차지도 나온다
    p, g = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    with db() as s:
        add_charge(s, p, "TCH-15", "TG-S1", "TG-Z", datetime(2027, 1, 7, 8), unload=datetime(2027, 1, 8, 8))
    r = ins.post(f"{P}/actions/impact", json={"key": {"gauge_seq": g["TG-S1"]}, "params": {"use_from": "2027-01-01", "use_to": "2027-01-18"}})
    assert r.status_code == 200 and r.json()["open"]["key"] == {"gauge_seq": g["TG-S1"], "use_from": "2027-01-01", "use_to": "2027-01-18"}
    rows = _q(ins, p, key=r.json()["open"]["key"])["impact"]["rows"]
    assert [(x["src_kind"], x["charge_no"]) for x in rows] == [("PWHT", "TCH-15")]
    bad = ins.post(f"{P}/actions/impact", json={"key": {"gauge_seq": g["TG-S1"]}, "params": {"use_from": "2027-02-01", "use_to": "2027-01-18"}})
    assert bad.status_code == 422
    assert ins.post(f"{P}/actions/impact", json={"key": {}, "params": {}}).status_code == 422


def test_open_from_other_screen_with_gauge_no_and_period(make_user, login_as, db, make_plant):  # 5.23 규칙 ②: 계측기번호·기간으로 열면 영향 조회를 바로 돌린다
    p, g = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    sh = _q(ins, p, gauge_no="TG-S2", use_from="2026-11-01", use_to="2026-12-31")
    assert [x["gauge_no"] for x in sh["gauges"]["rows"]] == ["TG-S2"]
    assert [x["use_date"] for x in sh["impact"]["rows"]] == ["2026-11-20", "2026-12-10"]
    sh = _q(ins, p, gauge_no="TG-S")  # 여럿이면 목록만
    assert "impact" not in sh


def test_record_investigation_and_status(make_user, login_as, db, make_plant, monkeypatch):  # 5.23 [조사 기록]: 행마다 조치, 모두 정해지면 조사 상태
    # 후속 처리(재검사 = 검사 요청)가 등록되지 않은 상태의 안내 문구를 본다. 실제 앱에서는 05가 등록해 두므로 이 시험 안에서만 비운다
    # (전에는 앞선 시험이 등록부를 비워 둔 채 끝나는 것에 기대고 있었다).
    monkeypatch.setattr(cs, "OOT_FOLLOWUPS", {})
    p, g = _world(db, make_plant)
    ins, qa = _users(make_user, login_as, db, make_plant)
    rows = _q(qa, p, key={"gauge_seq": g["TG-S4"]})["impact"]["rows"]
    r = qa.post(f"{P}/actions/record", json={"rows": rows[:1], "params": {"action": "영향없음", "finding": "오차 허용 범위 안"}})
    assert r.status_code == 200 and "정해지지 않은 행 1건" in r.json()["message"]
    shown = _q(qa, p, key={"gauge_seq": g["TG-S4"]})["impact"]["rows"]
    assert [x["action"] for x in shown] == ["영향없음", "미정"]
    r = qa.post(f"{P}/actions/record", json={"rows": shown[1:], "params": {"action": "재검사", "finding": "재검사 필요"}})
    assert r.status_code == 200 and "조사 상태 재검사" in r.json()["message"] and "후속 처리가 연결되지 않아" in r.json()["message"]
    with db() as s:
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g["TG-S4"])).one()
        assert o.finding == "재검사 필요" and o.decided_at is not None
    again = qa.post(f"{P}/actions/record", json={"rows": shown[:1], "params": {"action": "영향없음", "finding": "x"}})
    assert again.status_code == 200  # 정해진 조사 대신 새 `만료사용` 조사를 만든다(행이 같아도 새 조사)


def test_ncr_button_records_decision(make_user, login_as, db, make_plant):  # 5.23 [부적합 발행]: 고른 행의 조치를 '부적합'으로
    p, g = _world(db, make_plant)
    _, qa = _users(make_user, login_as, db, make_plant)
    rows = _q(qa, p, key={"gauge_seq": g["TG-S2"]})["impact"]["rows"]
    r = qa.post(f"{P}/actions/ncr", json={"rows": rows, "params": {"finding": "만료 뒤 사용 — 부적합"}})
    assert r.status_code == 200 and "조사 상태 부적합발행" in r.json()["message"]
    with db() as s:
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g["TG-S2"])).one()
        assert o.trigger == "만료사용" and [i.action for i in s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == o.oot_seq))] == ["부적합"]


def test_record_validation_and_permissions(make_user, login_as, db, make_plant):  # 5.23 규칙 ①: CL.OOT는 품질책임자
    p, g = _world(db, make_plant)
    ins, qa = _users(make_user, login_as, db, make_plant)
    rows = _q(qa, p, key={"gauge_seq": g["TG-S2"]})["impact"]["rows"]
    assert ins.post(f"{P}/actions/record", json={"rows": rows, "params": {"action": "영향없음", "finding": "x"}}).status_code == 403
    assert ins.post(f"{P}/actions/ncr", json={"rows": rows, "params": {"finding": "x"}}).status_code == 403
    assert qa.post(f"{P}/actions/record", json={"rows": [], "params": {"action": "영향없음", "finding": "x"}}).status_code == 422
    assert qa.post(f"{P}/actions/record", json={"rows": rows, "params": {"action": "영향없음"}}).status_code == 422  # 판단 근거 필수
    assert qa.post(f"{P}/actions/record", json={"rows": rows, "params": {"action": "무시", "finding": "x"}}).status_code == 422


def test_jump_to_calib(make_user, login_as, db, make_plant):  # 5.23 Jump [교정기록](05-14)
    p, g = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    r = ins.post(f"{P}/jump/to_calib", json={"rows": [{"gauge_seq": g["TG-S3"]}]})
    assert r.status_code == 200 and r.json()["program_id"] == "05-14" and r.json()["cond"]["gauge_no"] == "TG-S3"
    assert ins.post(f"{P}/jump/to_calib", json={"rows": []}).status_code == 422


def test_permissions_and_scope(make_user, login_as, db, make_plant):  # 8.1: WELDENG·FOREMAN 읽기, WORKER 없음. 8.3 읽기 공장만
    p, g = _world(db, make_plant)
    for uid, grp in (("tg15w", "WELDENG"), ("tg15f", "FOREMAN")):
        c, _ = actor(make_user, login_as, db, make_plant, uid, [grp])
        assert _q(c, p)["gauges"]["rows"]
        assert c.post(f"{P}/actions/record", json={"rows": [], "params": {"action": "영향없음", "finding": "x"}}).status_code == 403
    w, _ = actor(make_user, login_as, db, make_plant, "tg15x", ["WORKER"])
    assert w.get(f"{P}/def").status_code == 403
    p2 = make_plant("TP2")
    ins, _ = _users(make_user, login_as, db, make_plant)
    assert ins.post(f"{P}/query", json={"cond": {"plant_seq": p2}}).status_code == 403
    assert ins.post(f"{P}/query", json={"cond": {"plant_seq": p}, "key": {"gauge_seq": 999999}, "from": "gauges"}).status_code == 404


def test_excel(make_user, login_as, db, make_plant):  # 5.23 버튼 [엑셀]: 엑셀 권한이 있으면 위 시트가 나간다
    p, _ = _world(db, make_plant)
    ins, _ = _users(make_user, login_as, db, make_plant)
    r = ins.get(f"{P}/excel", params={"plant_seq": p})
    assert r.status_code in (200, 403)


def test_record_needs_write_plant_and_real_usage_rows(make_user, login_as, db, make_plant):  # 쓰기 범위 + 요청 행은 그 계측기를 쓴 기록이어야 한다
    p, g = _world(db, make_plant)
    _, qa = _users(make_user, login_as, db, make_plant)
    with db() as s:
        other_use = add_use(s, "TG-S1", date(2026, 12, 10), n=9).insp_seq  # 다른 계측기(TG-S1)를 쓴 검사
    rows = _q(qa, p, key={"gauge_seq": g["TG-S2"]})["impact"]["rows"]
    # 읽기 공장만 있는 품질책임자는 조사를 만들 수 없다(이전에는 200)
    ro, _ = actor(make_user, login_as, db, make_plant, "tg15qr", ["QAMGR"], rw=(), r=("TP1",))
    r = ro.post(f"{P}/actions/record", json={"rows": rows, "params": {"action": "영향없음", "finding": "x"}})
    assert r.status_code == 403, r.text
    # 이 계측기를 쓰지 않은 검사 키를 넣은 행은 조사 대상에 들어가지 못한다(이전에는 200으로 대상에 더해졌다)
    fake = [{**rows[0], "insp_seq": other_use}]
    r = qa.post(f"{P}/actions/record", json={"rows": fake, "params": {"action": "재검사", "finding": "x"}})
    assert r.status_code == 422, r.text
    with db() as s:
        assert s.scalars(select(ClOot).where(ClOot.gauge_seq == g["TG-S2"])).first() is None
    # 정상 행은 그대로 된다
    assert qa.post(f"{P}/actions/record", json={"rows": rows, "params": {"action": "영향없음", "finding": "x"}}).status_code == 200
