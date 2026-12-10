"""P05-06 수압시험 패널 `QI_HYDRO` POP(5.6절, 7.9·7.10절, 9.3절 `/api/v1/pop/qi/hydro`), 8.4절: 압력계 수 부족·만료면 단계 기록 막음,
유지 짧으면 확정 막음, 공인검사원 입회확인 없으면 P80 공정완료 막음, on_close(유지 끝 먼저)."""

from __future__ import annotations

from datetime import timedelta

from mes.modules.pp.services import PANELS
from mes.modules.qi import hydro_panel as pan

from ..pp.helpers import D0, freeze
from .helpers import make_pgauge, pop_env, pop_start, rec_scene

U = "/api/v1/pop/qi/hydro"


def test_panel_registered(app):  # 7.10: @pop_panel('QI_HYDRO', '작업조건', '05')
    p = PANELS["QI_HYDRO"]
    assert p.slot == "작업조건" and p.owner_doc == "05"


def test_pop_hydro_flow(db, monkeypatch, pop_worker, pop_login):
    pop_env(monkeypatch, db)
    with db() as s:
        sc = rec_scene(s, "PH", n_joints=0, hydro=True)
        wo, pl = sc.wos["P80"].wo_seq, sc.wos["P80"].plant_seq
        g1, g2 = make_pgauge(s, pl, "TG-PG-PH1"), make_pgauge(s, pl, "TG-PG-PH2")
        bad = make_pgauge(s, pl, "TG-PG-PHX", valid=False)
    w = pop_worker("TQPH01", groups=("FOREMAN", "WORKER", "INSPECTOR"))
    c = pop_login("TQPH01")
    v = c.get(U, params={"wo": wo}).json()
    assert v["head"]["act"]["act_name"] == "수압시험" and v["record"] is None and v["state"]["can_save"] is True
    assert "QI_HYDRO_OPEN" in v["state"]["block_codes"] and v["defaults"]["gauge_count"] == 2
    body = {"wo_seq": wo, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18, "gauges": [{"gauge_no": g1, "use_role": "압력계 1"}]}
    assert c.post(U, json=body).json()["code"] == "no_open_result"
    pop_start(db, wo, w, c)
    r = c.post(U, json={**body, "gauges": [{"gauge_no": g1}, {"gauge_no": bad}]})
    assert r.status_code == 409 and r.json()["code"] == "QI_GAUGE_INVALID"  # 8.4 만료 압력계
    r = c.post(U, json=body)
    assert r.status_code == 200, r.text
    k = r.json()["head"]["insp_seq"]
    assert c.post(f"{U}/{k}/steps", json={"pressure_mpa": "5"}).json()["code"] == "QI_GAUGE_COUNT"  # 8.4 압력계 수 부족
    assert c.post(U, json={"insp_seq": k, "gauges": [{"gauge_no": g1}, {"gauge_no": g2}]}).status_code == 200
    for p in ("5", "10", "19.8"):
        assert c.post(f"{U}/{k}/steps", json={"pressure_mpa": p}).status_code == 200
    assert c.post(f"{U}/{k}/hold", json={"action": "start", "at": "2027-01-19T08:00"}).status_code == 200
    with db() as s:  # 7.10 on_close: 유지 시작 뒤 끝이 없으면 막는다
        assert pan.panel_on_close({"wo": {"wo_seq": wo}}, session=s) == {"block": True, "messages": ["유지 끝 기록 먼저"]}
    freeze(D0 + timedelta(minutes=10))  # POP 시각은 서버 시각이다(9번 지적) — 시계를 움직여 유지 시간을 만든다
    c.post(f"{U}/{k}/hold", json={"action": "end", "at": "2020-01-01T00:00"})  # 받은 `at`은 쓰지 않는다
    c.post(f"{U}/{k}/leak", json={"leak_yn": False, "visual_ok": True})
    r = c.post(f"{U}/{k}/confirm", json={})
    assert r.status_code == 409 and r.json()["code"] == "QI_HOLD_SHORT"  # 8.4 유지 짧음
    freeze(D0 + timedelta(minutes=35))
    c.post(f"{U}/{k}/hold", json={"action": "end"})
    assert c.post(f"{U}/{k}/attach", json={"files": [{"name": "chart.png", "data_b64": "iVBORw0KGgo="}]}).json()["count"] == 1
    r = c.post(f"{U}/{k}/confirm", json={})
    assert r.status_code == 200, r.text
    assert r.json()["judge_name"] == "합격"
    v = c.get(U, params={"wo": wo}).json()
    assert v["record"]["head"]["status_name"] == "확정" and v["state"]["can_proc_done"] is False  # 공인검사원 H 입회확인 필요
    assert "QI_WITNESS_OPEN" in v["state"]["block_codes"] and v["state"]["selection"]["insp_seq"] == k
    assert v["state"]["progress"] == {"done": 35, "total": 30, "label": "유지"}
