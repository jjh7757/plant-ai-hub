"""P05-03 자주·순회검사 입력 POP(5.3절, 9.3절 `POST /api/v1/pop/qi/inspections`·`…/{검사}/confirm`), 8.4절: 열린 실적 없는 자주검사 막음,
그 실적에 든 사람, 기능(QI.SELF·QI.INSPECT), 만료 계측기 막음, 불합격이면 P05-07 맥락."""

from __future__ import annotations

from .helpers import item_seq, make_pgauge, pop_env, pop_start, rec_scene

U = "/api/v1/pop/qi/inspections"


def _scene(db, tag):
    with db() as s:
        sc = rec_scene(s, tag, n_joints=0)
        return sc.wos["P50"].wo_seq, sc.wos["P50"].plant_seq, item_seq(s, "VT")


def test_self_check_flow(db, monkeypatch, pop_worker, pop_login):  # 5.3 ①·7.6: 자주 = QI.SELF + 열린 실적, 저장 → 확정 → IF-MES-07
    pop_env(monkeypatch, db)
    wo, _pl, vt = _scene(db, "P1")
    w = pop_worker("TQPI01", groups=("WORKER",))
    c = pop_login("TQPI01")
    body = {"wo_seq": wo, "mode": "자주", "stage": "종물", "items": [{"insp_item_seq": vt, "item_judge": "합격"}]}
    r = c.post(U, json=body)
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"  # 8.4: 열린 실적 없음
    f = c.get(f"{U}/form", params={"wo": wo, "mode": "자주", "stage": "종물"}).json()
    assert f["can_save"] is False and f["block_code"] == "no_open_result" and f["items"][0]["insp_item_cd"] == "VT"
    rs = pop_start(db, wo, w, c)
    r = c.post(U, json=body)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status_name"] == "작성" and b["result_seq"] == rs and b["mode_name"] == "자주"
    r = c.post(f"{U}/{b['insp_seq']}/confirm", json={})
    assert r.status_code == 200, r.text
    assert r.json()["status_name"] == "확정" and r.json()["seq_no"] == 1 and r.json()["open_ncr"] is None
    g = c.get(f"{U}/{b['insp_seq']}").json()
    assert g["insp_no"] == b["insp_no"] and [x["event_name"] for x in g["logs"]] == ["작성", "확정"]


def test_not_in_result(db, monkeypatch, pop_worker, pop_login):  # 8.2 QI.SELF 행 조건: 그 실적에 든 사람
    pop_env(monkeypatch, db)
    wo, _pl, vt = _scene(db, "P2")
    a = pop_worker("TQPI02", groups=("WORKER",))
    pop_worker("TQPI03", groups=("WORKER",))
    ca = pop_login("TQPI02")
    pop_start(db, wo, a, ca)
    cb = pop_login("TQPI03")
    r = cb.post(U, json={"wo_seq": wo, "mode": "자주", "stage": "초물", "items": [{"insp_item_seq": vt, "item_judge": "합격"}]})
    assert r.status_code in (403, 409) and r.json()["code"] in ("not_in_result", "no_open_result")


def test_round_needs_inspect(db, monkeypatch, pop_worker, pop_login):  # 5.3 ①: 순회 = QI.INSPECT(검사원), 실적 없이도 저장
    pop_env(monkeypatch, db)
    wo, _pl, vt = _scene(db, "P3")
    pop_worker("TQPI04", groups=("WORKER",))
    pop_worker("TQPI05", groups=("INSPECTOR",))
    body = {"wo_seq": wo, "mode": "순회", "stage": "중물", "items": [{"insp_item_seq": vt, "item_judge": "합격"}]}
    r = pop_login("TQPI04").post(U, json=body)
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    c = pop_login("TQPI05")
    r = c.post(U, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["result_seq"] is None


def test_gauge_blocked_and_reject_ctx(db, monkeypatch, pop_worker, pop_login):  # 5.3 계측기: 만료면 저장 막음 / 규칙 ②: 불합격이면 P05-07 맥락
    pop_env(monkeypatch, db)
    wo, pl, vt = _scene(db, "P4")
    with db() as s:
        bad = make_pgauge(s, pl, "TG-PG-P4X", valid=False)
    pop_worker("TQPI06", groups=("INSPECTOR",))
    c = pop_login("TQPI06")
    body = {"wo_seq": wo, "mode": "순회", "stage": "종물", "items": [{"insp_item_seq": vt, "item_judge": "불합격"}]}
    r = c.post(U, json={**body, "gauges": [{"gauge_no": bad}]})
    assert r.status_code == 409 and r.json()["code"] == "QI_GAUGE_INVALID"
    b = c.post(U, json=body).json()
    r = c.post(f"{U}/{b['insp_seq']}/confirm", json={})
    assert r.status_code == 200, r.text
    o = r.json()["open_ncr"]
    assert r.json()["judge_name"] == "불합격" and o["found_insp_seq"] == b["insp_seq"] and o["channel"] == "POP"
