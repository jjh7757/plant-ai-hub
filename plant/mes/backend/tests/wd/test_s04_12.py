"""04-12 용접기록조회 (04 5.20절, 7.15절): 탭 넷, 조회조건, [정정]·[패스 취소](기능 `WD.WELD.EDIT`), Jump 03-01, 04-11 Jump의 조건 이름."""

from __future__ import annotations

import pytest

from mes.modules.wd import weld_services as ws

from .helpers import actor, fake_inputs, fitup_body, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401

BASE = "/api/v1/mes/wd/04-12"


@pytest.fixture()
def sc(db, pop_worker, weld_env, monkeypatch, make_user):
    s = weld_scene(db, pop_worker, "V1", n_joints=2)
    s.result = start_weld_result(db, s)
    fake_inputs(monkeypatch)
    a = actor(s)
    with db() as x:
        ws.fitup_save(s.wo, s.joints[0], fitup_body(s), a, session=x)
        p = ws.pass_start(s.wo, s.joints[0], pass_body(s), a, session=x)
        ws.pass_end(p["pass_seq"], a, session=x)
        q = ws.pass_start(s.wo, s.joints[0], pass_body(s, layer="캡"), a, session=x)
        ws.pass_end(q["pass_seq"], a, session=x)
        ws.weld_complete(q["weld_seq"], s.wo, {"vt_judge": "합격"}, a, session=x)
        s.p1, s.p2, s.weld = p["pass_seq"], q["pass_seq"], q["weld_seq"]
    make_user("s12_eng", groups=["WELDENG"], plant="P1")
    make_user("s12_fm", groups=["FOREMAN"], plant="P1")
    return s


def q(c, sc, **cond):
    r = c.post(f"{BASE}/query", json={"cond": {"plant_seq": sc.plant_seq, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def test_definition(login_as, sc):  # 5.20 버튼·조회조건·탭
    d = login_as("s12_eng").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "용접기록조회" and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"]
    assert [f["label"] for f in d["cond"]] == ["공장", "용접일(부터)", "용접일(까지)", "작업지시번호", "이음번호", "용접사", "프로세스", "실적번호", "재료 LotNo"]
    assert [t["label"] for t in d["tabs"]] == ["패스", "취부", "용접 완료", "정정 이력"]
    assert [a["label"] for a in d["actions"]] == ["정정", "패스 취소"] and d["jumps"][0]["target"] == "03-01"


def test_query_and_filters(login_as, sc):  # 5.20 탭 [패스]·[취부]·[용접 완료], 조건(04-11 Jump의 erp_wo_no·joint_no 포함)
    c = login_as("s12_eng")
    sh = q(c, sc)
    ps = sh["passes"]["rows"]
    assert {(r["pass_no"], r["layer_kind_name"]) for r in ps} == {(1, "루트"), (2, "캡")}
    r = next(x for x in ps if x["pass_no"] == 1)
    assert r["stamp_no"] == "W-PV1" and r["process_name"] == "GTAW" and r["tag_no"] == sc.cons_tag_no and r["qual_state_name"] == "유효"
    assert r["result_no"] and r["wps_text"] == "WPS-TWP-V1 Rev.1"
    assert sh["fitups"]["rows"][0]["judge_name"] == "합격" and sh["welds"]["rows"][0]["vt_judge_name"] == "합격"
    assert len(q(c, sc, erp_wo_no="TWPV10001", joint_no=sc.joint_nos[0])["passes"]["rows"]) == 2
    assert q(c, sc, joint_no=sc.joint_nos[1])["passes"]["rows"] == []
    assert len(q(c, sc, result_no=r["result_no"], lot_no="T-LOT-W1")["passes"]["rows"]) == 2
    assert q(c, sc, weld_from="2027-01-20")["passes"]["rows"] == []


def test_foreman_sees_only_own_crew(login_as, sc, make_user, db):  # 8.1 04-12 `FOREMAN R`: 반장은 자기 작업반의 기록만(12절)
    from mes.modules.md.models import MdCrew

    lead = make_user("s12_lead", groups=["FOREMAN"], plant="P1")
    assert all(q(login_as("s12_fm"), sc)[k]["rows"] == [] for k in ("passes", "fitups", "welds", "edits"))  # 반장이지만 이 작업반의 반장이 아니다
    with db() as s:
        crew = s.get(MdCrew, sc.crew)
        before, crew.leader_worker_seq = crew.leader_worker_seq, lead.worker_seq
    sh = q(login_as("s12_lead"), sc)
    assert len(sh["passes"]["rows"]) == 2 and sh["fitups"]["rows"] and sh["welds"]["rows"]
    assert len(q(login_as("s12_eng"), sc)["passes"]["rows"]) == 2  # 용접관리는 제한 없음
    with db() as s:
        s.get(MdCrew, sc.crew).leader_worker_seq = before


def test_edit_and_cancel_actions(login_as, sc):  # 5.20 ①② [정정]·[패스 취소], 정정 이력 탭, 기능 권한
    fm = login_as("s12_fm")
    r = fm.post(f"{BASE}/actions/edit", json={"rows": [{"pass_seq": sc.p1}], "params": {"reason": "x", "preheat_c": 30}})
    assert r.status_code == 403
    c = login_as("s12_eng")
    r = c.post(f"{BASE}/actions/edit", json={"rows": [{"pass_seq": sc.p1}], "params": {"reason": "측정값 정정", "preheat_c": 30, "note": "다시 잼"}})
    assert r.status_code == 200, r.text
    r = c.post(f"{BASE}/actions/edit", json={"rows": [{"weld_seq": sc.weld}], "params": {"reason": "메모", "vt_note": "스패터 손질"}})
    assert r.status_code == 200, r.text
    r = c.post(f"{BASE}/actions/edit", json={"rows": [{"pass_seq": sc.p1}], "params": {"reason": "x", "preheat_c": 3}})
    assert r.status_code == 409 and r.json()["code"] == "WD_PREHEAT_LOW"
    ed = q(c, sc)["edits"]["rows"]
    assert {e["table_text"] for e in ed} == {"패스", "용접 완료"} and any("preheat_c: 18 → 30" in e["changes_text"] for e in ed)
    r = c.post(f"{BASE}/actions/cancel_pass", json={"rows": [{"pass_seq": sc.p2}], "params": {"reason": "용접사 잘못 넣음"}})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["rows"][0]["joint_status_name"] == "취부"
    assert c.post(f"{BASE}/actions/cancel_pass", json={"rows": [{"fitup_seq": 1}], "params": {"reason": "x"}}).status_code == 422


def test_jump_to_result(login_as, sc):  # 5.20 Jump [공정실적조회](03-01) {plant_seq, result_no}
    c = login_as("s12_eng")
    r = c.post(f"{BASE}/jump/to_result", json={"rows": [{"pass_seq": sc.p1}]})
    assert r.status_code == 200, r.text
    cond = r.json()["cond"]
    assert cond["plant_seq"] == sc.plant_seq and cond["result_no"] and "erp_wo_no" not in cond
