"""05-08 수압시험기록 화면 (5.16절): 머리·압력계·승압 단계 저장, 유지·누설, [확정](유지 짧으면 409), [입회] 탭, [성적서]."""

from __future__ import annotations

from .helpers import make_pgauge, make_reader, rec_scene

P = "/api/v1/mes/qi/05-08"


def test_hydro_screen(d0118, admin, db):
    with db() as s:
        sc = rec_scene(s, "S8", n_joints=0, hydro=True)
        plant, wo_no = sc.wos["P80"].plant_seq, sc.wos["P80"].erp_wo_no
        g1, g2 = make_pgauge(s, plant, "TG-PG-S81"), make_pgauge(s, plant, "TG-PG-S82")
        w = make_reader(s, "TQS801")
    head = {"wo_no": wo_no, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18, "inspector_seq": w, "_state": "A"}
    r = admin.post(f"{P}/save", json={"head": head, "sheets": {"gauges": [{"_state": "A", "gauge_no": g1}, {"_state": "A", "gauge_no": g2}],
                                                              "steps": [{"_state": "A", "pressure_mpa": "19.8", "at": "2027-01-18 08:00"}]}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert d["head"]["test_mpa"] == "19.8" and len(d["sheets"]["gauges"]["rows"]) == 2 and len(d["sheets"]["steps"]["rows"]) == 1
    h = {**d["head"], "hold_from": "2027-01-18 08:00", "hold_to": "2027-01-18 08:20", "leak_yn": False, "visual_ok": True, "_state": "U"}
    assert admin.post(f"{P}/save", json={"head": h, "sheets": {}}).status_code == 200
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 409 and r.json()["code"] == "QI_HOLD_SHORT"
    assert admin.post(f"{P}/save", json={"head": {**h, "hold_to": "2027-01-18 08:31"}, "sheets": {}}).status_code == 200
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 200, r.text
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).json()["sheets"]["recs"]["rows"]
    assert rows[0]["insp_seq"] == key["insp_seq"]
    assert admin.post(f"{P}/actions/witness", json={"key": key}).json()["open"]["program_id"] == "05-05"
