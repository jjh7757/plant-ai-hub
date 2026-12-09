"""05-04 검사요청현황 화면 (5.12절): 위 시트(요청)·아래 시트(통지)·머리(통지), [신규 요청]·[접수]·[통지 기록]·[입회 확정]·[입회 없이 진행]·[면제 기록]·[취소], 권한."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock
from plant_common.codes import code

from ..md.helpers import grant_plants
from .helpers import flow_acts, make_flow_itp, make_flow_plan, make_witness

P = "/api/v1/mes/qi/05-04"


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _setup(db, no):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        make_flow_itp(s, plan, flow_acts(s, a30=("다음 공정 시작", "H", "H", "W")), tpl_cd=f"TT-{no[-3:]}")
        return plan.plant_seq, wos["P70"].erp_wo_no


def test_new_accept_notice_flow(admin, db):  # 5.12: [신규 요청] → 목록 → [접수] → 아래 시트 통지 → [통지 기록]·[입회 확정] → H [입회 없이 진행] 409 → [면제 기록]
    plant, wo_no = _setup(db, "T-QS4-001")
    r = admin.post(f"{P}/actions/new_req", json={"params": {"wo_no": wo_no, "act_no": 30, "want_at": "2027-01-25 08:30", "note": "RT"}})
    assert r.status_code == 200, r.text
    req = r.json()["result"]
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant, "req_no": req["req_no"]}}).json()["sheets"]["reqs"]["rows"]
    assert len(rows) == 1 and rows[0]["status_nm"] == "요청" and rows[0]["act_text"].startswith("30")
    assert admin.post(f"{P}/actions/accept", json={"rows": [{"req_seq": req["req_seq"]}]}).status_code == 200
    q = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"req_seq": req["req_seq"]}, "from": "reqs"}).json()
    ns = q["sheets"]["notices"]["rows"]
    assert {n["insp_party_nm"] for n in ns} == {"공인검사원", "발주처"}
    ai = next(n for n in ns if n["insp_party_nm"] == "공인검사원")
    head = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"notice_seq": ai["notice_seq"], "run_seq": ai["run_seq"]},
                                          "from": "notices"}).json()["head"]
    assert head["due_at"].startswith("2027-01-23T08:30")
    with db() as s:
        wit = make_witness(s, "T화면통지", "공인검사원")
    key = {"notice_seq": ai["notice_seq"], "run_seq": ai["run_seq"]}
    r = admin.post(f"{P}/actions/notice", json={"key": key, "params": {"method": code("5507", "메일"), "witness_seq": wit,
                                                                        "notice_at": "2027-01-20 14:00"}})
    assert r.status_code == 200, r.text
    assert admin.post(f"{P}/actions/appoint", json={"key": key, "params": {"appoint_at": "2027-01-25 10:30"}}).status_code == 200
    r = admin.post(f"{P}/actions/waive", json={"key": key, "params": {"reason": "x"}})
    assert r.status_code == 409 and r.json()["code"] == "hold_no_waive"
    assert admin.post(f"{P}/actions/exempt", json={"key": key, "params": {"reason": "서면 면제"}}).status_code == 422  # 서면 없음
    assert admin.post(f"{P}/actions/cancel", json={"rows": [{"req_seq": req["req_seq"]}]}).status_code == 409  # 접수 뒤 취소 불가


def test_permissions(db, make_user, login_as):  # 8.2: 접수는 QI.REQ.ACCEPT(검사원), 반장은 요청만(8.1 FOREMAN RW)
    plant, wo_no = _setup(db, "T-QS4-002")
    fm = make_user("tqs4fm", ["FOREMAN"])
    grant_plants(db, fm.worker_seq, rw=[plant])
    c = login_as("tqs4fm")
    r = c.post(f"{P}/actions/new_req", json={"params": {"wo_no": wo_no, "act_no": 30, "want_at": "2027-01-25 08:30"}})
    assert r.status_code == 403 and r.json()["code"] == "other_crew"  # 8.2 QI.REQ 행 조건: 자기가 반장인 작업반의 작업지시만
    from mes.modules.md.models import MdCrew

    with db() as s:
        s.query(MdCrew).filter(MdCrew.crew_cd == "WC150-A").update({"leader_worker_seq": fm.worker_seq})
    r = c.post(f"{P}/actions/new_req", json={"params": {"wo_no": wo_no, "act_no": 30, "want_at": "2027-01-25 08:30"}})
    assert r.status_code == 200, r.text
    assert c.post(f"{P}/actions/accept", json={"rows": [{"req_seq": r.json()["result"]["req_seq"]}]}).status_code == 403
    bad = c.post(f"{P}/actions/new_req", json={"params": {"wo_no": wo_no, "act_no": 99, "want_at": "2027-01-25 08:30"}})
    assert bad.status_code == 422
