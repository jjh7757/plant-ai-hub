"""P05-02 검사 요청·P05-08 입회 기록 POP 주소 (9.3절 `POST /api/v1/pop/qi/requests`, `…/requests/{요청}/accept`, `POST /api/v1/pop/qi/witness`):
기능 권한(8.2절 `QI.REQ`·`QI.REQ.ACCEPT`·`QI.WITNESS.PROXY`), 오류 본문 `{code, message, detail}`, 창 값."""

from __future__ import annotations

import base64
from datetime import datetime

import pytest

from plant_common import clock

from mes.modules.qi import request_services as rs

from .helpers import act_of, make_flow_itp, make_flow_plan, make_insp, make_witness

B = "/api/v1/pop/qi"


@pytest.fixture(autouse=True)
def _clock(app, monkeypatch):
    monkeypatch.setattr(rs, "WITNESS_HOOK", {})
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _setup(db, no):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        itp = make_flow_itp(s, plan)
        return wos["P50"].wo_seq, wos["P70"].wo_seq, act_of(s, itp, 30).act_seq


def test_form_and_create(db, pop_login):  # 5.2: 창 값(활동·희망 기본), [요청](QI.REQ) → QR 번호, 같은 대상 409 duplicate(detail.req_no)
    p50, p70, a30 = _setup(db, "T-QPR-001")
    c = pop_login("190027")
    f = c.get(f"{B}/requests/form", params={"wo": p50})
    assert f.status_code == 200, f.text
    assert [a["sort_no"] for a in f.json()["acts"]] == [10, 20, 30]
    body = {"wo_seq": p50, "act_seq": a30, "want_at": "2027-01-25T08:30", "note": "RT 001~030",
            "files": [{"name": "photo.jpg", "data_b64": base64.b64encode(b"\xff\xd8\xff test").decode()}]}
    r = c.post(f"{B}/requests", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["req_no"].startswith("QR20270118") and r.json()["wo_seq"] == p70
    dup = c.post(f"{B}/requests", json={**body, "files": []})
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate" and dup.json()["detail"]["req_no"] == r.json()["req_no"]
    rows = c.get(f"{B}/requests", params={"wo": p50}).json()["rows"]
    assert rows[0]["req_no"] == r.json()["req_no"] and rows[0]["status_name"] == "요청"
    acc = c.post(f"{B}/requests/{r.json()['req_seq']}/accept", json={})
    assert acc.status_code == 403 and acc.json()["code"] == "forbidden"  # 반장에게 QI.REQ.ACCEPT 없음
    bad = c.post(f"{B}/requests", json={"wo_seq": p50, "act_seq": a30})
    assert bad.status_code == 422


def test_accept_by_inspector(db, pop_worker, pop_login):  # 5.2·7.3: 검사원(QI.REQ.ACCEPT)이 POP에서 접수 → 외부 통지 행
    p50, p70, a30 = _setup(db, "T-QPR-002")
    pop_worker("T88021", groups=("INSPECTOR",))
    req = pop_login("190027").post(f"{B}/requests", json={"wo_seq": p70, "act_seq": a30, "want_at": "2027-01-25T08:30"}).json()
    ins = pop_login("T88021")
    r = ins.post(f"{B}/requests/{req['req_seq']}/accept", json={})
    assert r.status_code == 200, r.text
    assert r.json()["status_name"] == "접수" and len(r.json()["notices"]) == 1  # 30: 공인검사원 W(발주처 R은 통지 없음)
    again = ins.post(f"{B}/requests/{req['req_seq']}/accept", json={})
    assert again.status_code == 409 and again.json()["code"] == "bad_state"
    assert ins.post(f"{B}/requests/{req['req_seq']}/reject", json={"reason": "일정"}).status_code == 200


def test_witness_pop(db, pop_worker, pop_login):  # 5.8: [저장](QI.WITNESS.PROXY), 서명본 촬영, 훅이 없으면 입회 기록만(warnings)
    p50, p70, a30 = _setup(db, "T-QPR-003")
    with db() as s:
        req = rs.req_create({"wo_seq": p70, "act_seq": a30, "want_at": "2027-01-17T08:30"}, session=s)
        from mes.modules.qi.models import QiItpAct
        from mes.modules.wo.models import WoWorkorder

        me = make_insp(s, s.get(WoWorkorder, p70), s.get(QiItpAct, a30), no="QI-T-QPR03", items=("RT",), req_seq=req["req_seq"])
        wit = make_witness(s, "T팝입회", "공인검사원")
        link = me.insp_seq
    body = {"link_insp_seq": link, "insp_party": "공인검사원", "witness_seq": wit, "witness_way": "입회", "witness_at": "2027-01-18T10:30",
            "files": [{"name": "sign.jpg", "data_b64": base64.b64encode(b"\xff\xd8\xff sign").decode()}]}
    fm = pop_login("190027")
    assert fm.post(f"{B}/witness", json=body).status_code == 403
    pop_worker("T88031", groups=("INSPECTOR",))
    ins = pop_login("T88031")
    f = ins.get(f"{B}/witness/form", params={"wo": p70})
    assert f.status_code == 200 and f.json()["acts"][0]["self_records"][0]["insp_no"] == "QI-T-QPR03"
    r = ins.post(f"{B}/witness", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["run_status_name"] == "입회확정" and r.json()["warnings"]
    nofile = ins.post(f"{B}/witness", json={**body, "files": []})
    assert nofile.status_code == 422 and nofile.json()["code"] == "need_signed_copy" and "detail" in nofile.json()


def test_create_other_crew_rejected(db, pop_worker, pop_login):  # 8.2 QI.REQ 행 조건: POP 단말 작업반의 작업지시만(다른 작업반 403 other_crew)
    p50, p70, a30 = _setup(db, "T-QPR-009")
    pop_worker("T88091", crew="WC170-A", groups=("FOREMAN",))
    c = pop_login("T88091", crew="WC170-A")
    r = c.post(f"{B}/requests", json={"wo_seq": p50, "act_seq": a30, "want_at": "2027-01-25T08:30"})
    assert r.status_code == 403 and r.json()["code"] == "other_crew", r.text
