"""04-09 용접재료건조기록 화면(04 5.17절, 7.7절, 8.2절 `WD.CONS.DRY`)."""

from __future__ import annotations

from datetime import timedelta

from plant_common import clock

from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD

from .cons_helpers import build, screen_post, user_as

P = "04-09"


def _fmt(d):
    return d.replace(microsecond=0).isoformat()


def _cond(b, **kw):
    t = clock.today().isoformat()
    return {"plant_seq": b.plant_seq, "day_from": t, "day_to": t, **kw}


def _rows(c, b, **cond):
    r = screen_post(c, P, "query", {"cond": _cond(b, **cond)})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["dry"]["rows"]


def _dry(c, b, temp=310, hours=2, **kw):
    end = clock.now()
    return screen_post(c, P, "actions/dry", {"params": {"tag_no": b.tag_no, "oven_no": "OV-151", "temp_c": temp, "start_at": _fmt(end - timedelta(hours=hours)),
                                                       "end_at": _fmt(end), **kw}})


def _put(c, b, name="put", **kw):
    return screen_post(c, P, f"actions/{name}", {"params": {"tag_no": b.tag_no, "oven_no": "OV-151", "temp_c": 150, **kw}})


def test_def_buttons_and_columns(db, pop_worker, make_user, login_as):  # 5.17 버튼 [건조][보관 투입][꺼냄], 시트 열
    c = user_as(make_user, login_as, "t_c09_a", ["WELDENG"])
    d = c.get(f"/api/v1/mes/wd/{P}/def").json()["def"]
    assert d["name"] == "용접재료건조기록" and [a["label"] for a in d["actions"]] == ["건조", "보관 투입", "꺼냄"]
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels == ["일시", "동작", "식별표 번호", "재료", "LotNo", "수량", "오븐 번호", "오븐 온도계", "온도(°C)", "시작", "끝", "재건조 횟수",
                      "교정 경고", "한 사람", "단말", "비고"]
    assert [f["name"] for f in d["cond"]][:2] == ["plant_seq", "day_from"]


def test_dry_put_take_and_query(db, pop_worker, make_user, login_as):  # 5.17 [건조]→[보관 투입]→[꺼냄], 조회·조회조건
    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c09_b", ["WELDENG"])
    r = _dry(c, b)
    assert r.status_code == 200, r.text
    assert "건조 기록을 남겼습니다" in r.json()["message"] and "재건조 0회" in r.json()["message"] and r.json()["warnings"] == []
    assert _put(c, b).status_code == 200
    assert _put(c, b, "take").status_code == 200
    rows = _rows(c, b)
    assert [x["act_kind_nm"] for x in rows[::-1]] == ["건조", "보관투입", "꺼냄"]
    first = next(x for x in rows if x["act_kind_nm"] == "건조")
    assert first["tag_no"] == b.tag_no and first["oven_no"] == "OV-151" and first["temp_c"] == 310 and first["qty"] == "5"
    assert first["lot_no"] == "T-LOT-W1" and first["end_at"] and first["redry_count"] == 0 and first["gauge_warn"] is False and first["by_worker_nm"]
    assert len(_rows(c, b, oven_no="OV-151")) == 3 and _rows(c, b, oven_no="OV-999") == []
    assert len(_rows(c, b, aws_class="70S")) == 3 and _rows(c, b, aws_class="ZZ") == []
    assert len(_rows(c, b, tag_no=b.tag_no)) == 3
    old = _rows(c, b, day_from=(clock.today() - timedelta(days=9)).isoformat(), day_to=(clock.today() - timedelta(days=8)).isoformat())
    assert old == []


def test_rules_block(db, pop_worker, make_user, login_as):  # 5.17 규칙 ①②③
    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c09_c", ["WELDENG"])
    low = _dry(c, b, temp=250)
    assert low.status_code == 422 and low.json()["code"] == "dry_condition"  # ② 온도가 낮다
    short = _dry(c, b, hours=0.5)
    assert short.status_code == 422 and "짧습니다" in short.json()["message"]  # ② 시간이 짧다
    assert _put(c, b).status_code == 409  # 건조 전에는 보관 투입 못 함
    assert _dry(c, b).status_code == 200 and _dry(c, b).status_code == 200  # 첫 건조와 재건조 1회(한도 1)
    third = _dry(c, b)
    assert third.status_code == 409 and third.json()["code"] == "redry_limit" and "폐기" in third.json()["message"]  # ③
    assert screen_post(c, P, "actions/dry", {"params": {"tag_no": "NOPE", "oven_no": "OV", "temp_c": 300,
                                                         "start_at": "2027-01-01T00:00:00", "end_at": "2027-01-01T02:00:00"}}).status_code == 422
    nd = build(db, pop_worker, emp_no="TW6102", stamp="T-W2", dry=False, plan_no="T-PLAN-W11", wo_no="TW00000011", item_no="CM-ER90SB3-24")
    r = _dry(c, nd)
    assert r.status_code == 422 and r.json()["code"] == "dry_not_required"  # ① 건조가 필요한 재료만


def test_gauge_warning_saved_with_flag(db, pop_worker, make_user, login_as, monkeypatch):  # 5.17 ④: 교정 만료면 막지 않고 경고, 기록의 교정 경고
    import mes.modules.cl.services as cl

    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c09_d", ["WELDENG"])
    monkeypatch.setattr(cl, "gauge_valid", lambda no, d, **kw: {"valid": False, "message": "교정 만료"})
    r = _dry(c, b, oven_gauge_no="TM-OV-151")
    assert r.status_code == 200 and r.json()["warnings"] == ["오븐 온도계 교정 만료 — 05-15"] and "경고: 오븐 온도계 교정 만료" in r.json()["message"]
    row = _rows(c, b)[0]
    assert row["gauge_warn"] is True and row["oven_gauge_no"] == "TM-OV-151"
    monkeypatch.setattr(cl, "gauge_valid", lambda no, d, **kw: {"valid": True})
    ok = _put(c, b, oven_gauge_no="TM-OV-151")
    assert ok.status_code == 200 and ok.json()["warnings"] == []


def test_permissions(db, pop_worker, make_user, login_as, make_plant):  # 8.1·8.2: WELDENG·FOREMAN RW, VIEWER 읽기만(버튼 못 씀), WORKER 화면 없음, 다른 공장 403
    b = build(db, pop_worker)
    fm = login_as("190027", DEMO_PASSWORD)
    assert _dry(fm, b).status_code == 200
    viewer = login_as("170031", DEMO_PASSWORD)
    assert screen_post(viewer, P, "query", {"cond": _cond(b)}).status_code == 200
    assert _put(viewer, b).status_code == 403
    wk = user_as(make_user, login_as, "t_c09_e", ["WORKER"])
    assert screen_post(wk, P, "query", {"cond": _cond(b)}).status_code == 403
    adm = user_as(make_user, login_as, "t_c09_f", ["WELDENG"])
    other = make_plant("TP9")
    assert screen_post(adm, P, "query", {"cond": {**_cond(b), "plant_seq": other}}).status_code == 403
