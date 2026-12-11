"""05-05 입회기록 화면 (5.13절): 저장(대리 기록, 서명본★)·목록·한 건 조회·[확정](자체 기록 확정 뒤)·삭제(작성만)·권한(QI.WITNESS.PROXY)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock
from plant_common.codes import code

from mes.modules.qi import request_services as rs

from ..attach_help import own_attach
from ..md.helpers import grant_plants
from .helpers import act_of, make_attach, make_flow_itp, make_flow_plan, make_insp, make_witness

P = "/api/v1/mes/qi/05-05"


@pytest.fixture(autouse=True)
def _clock(app, monkeypatch):
    monkeypatch.setattr(rs, "WITNESS_HOOK", {})
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _setup(db, no, self_status="확정"):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        itp = make_flow_itp(s, plan)
        a30 = act_of(s, itp, 30)
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "want_at": "2027-01-17T08:30"}, session=s)
        me = make_insp(s, wos["P70"], a30, no=f"QI-T-{no[-4:]}", status=self_status, items=("RT",), req_seq=r["req_seq"])
        return plan.plant_seq, me.insp_no, make_witness(s, "T화면입회", "공인검사원"), make_attach(s, "qi_notice")


def test_save_list_open(admin, db):  # 5.13 머리·시트, 저장 = 대리 기록(입회 기록), 목록
    plant, link, wit, g = _setup(db, "T-QS5-0001")
    own_attach(admin, g)
    head = {"link_insp_no": link, "insp_party": code("6032", "공인검사원"), "witness_seq": wit, "witness_way": code("5508", "입회"),
            "witness_at": "2027-01-18 10:30", "attach_group_seq": g, "_state": "A"}
    r = admin.post(f"{P}/save", json={"head": head, "sheets": {"items": []}})
    assert r.status_code == 200, r.text
    assert "검사 기록 처리" in r.json()["message"]  # 훅이 없으면 입회 기록만
    key = r.json()["key"]
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).json()["sheets"]["recs"]["rows"]
    assert any(x["notice_seq"] == key["notice_seq"] and x["status_name"] == "입회 기록" for x in rows)
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert d["head"]["link_insp_no"] == link and d["head"]["witness_at"] == "2027-01-18 10:30"
    assert d["sheets"]["items"]["rows"][0]["insp_item_cd"] == "RT"
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 200 and "입회 기록" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200


def test_rules_and_permission(admin, db, make_user, login_as):  # 5.13 = 5.8 규칙: 서명본★ 422, 확정은 자체 기록 확정 뒤 409, 기능 QI.WITNESS.PROXY
    plant, link, wit, g = _setup(db, "T-QS5-0002", self_status="작성")
    own_attach(admin, g)
    head = {"link_insp_no": link, "insp_party": code("6032", "공인검사원"), "witness_seq": wit, "witness_way": code("5508", "입회"),
            "witness_at": "2027-01-18 10:30", "_state": "A"}
    assert admin.post(f"{P}/save", json={"head": head, "sheets": {}}).status_code == 422
    r = admin.post(f"{P}/save", json={"head": {**head, "attach_group_seq": g}, "sheets": {}})
    assert r.status_code == 200
    assert admin.post(f"{P}/actions/confirm", json={"key": r.json()["key"]}).status_code == 409
    fm = make_user("tqs5fm", ["FOREMAN"])
    grant_plants(db, fm.worker_seq, rw=[plant])
    assert login_as("tqs5fm").post(f"{P}/save", json={"head": {**head, "attach_group_seq": g}, "sheets": {}}).status_code == 403
