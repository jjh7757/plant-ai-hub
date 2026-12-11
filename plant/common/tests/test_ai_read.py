"""AI 허브 조회 응답 도우미(`integration/ai_read.py`, AI 02 2절)와 수신 장식자의 자료 본문 응답."""

import json
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid, install_error_handlers
from plant_common.integration import accounts
from plant_common.integration import ai_read as ai
from plant_common.integration.inbound import InboundResult, build_if_router, if_endpoint
from plant_common.integration.signing import derive_sign_key, sign_headers

from . import toy

T0 = datetime(2026, 12, 12, 9, 0, 0)


# ---------------- 기간 ----------------

def test_window_defaults_to_last_24_hours():
    with clock.freeze(T0):
        w = ai.parse_window({})
    assert w.until == T0 and w.since == T0 - timedelta(hours=24)
    assert w.as_dict() == {"since": "2026-12-11T09:00:00", "until": "2026-12-12T09:00:00"}


def test_window_explicit_and_timezone_converted_to_kst():
    w = ai.parse_window({"since": "2026-12-11T00:00:00Z", "until": "2026-12-12T09:00:00+09:00"})
    assert w.since == datetime(2026, 12, 11, 9, 0, 0) and w.until == T0


@pytest.mark.parametrize("q", [
    {"since": "2026-12-10T08:59:59", "until": "2026-12-12T09:00:00"},  # 48시간 + 1초
    {"since": "2026-12-12T10:00:00", "until": "2026-12-12T09:00:00"},  # 역순
])
def test_window_over_48h_or_reversed_is_422(q):
    with pytest.raises(Invalid) as e:
        ai.parse_window(q)
    assert e.value.status == 422 and e.value.code == "기간초과"


def test_window_exactly_48h_ok_and_bad_format_invalid():
    w = ai.parse_window({"since": "2026-12-10T09:00:00", "until": "2026-12-12T09:00:00"})
    assert w.until - w.since == timedelta(hours=48)
    with pytest.raises(Invalid) as e:
        ai.parse_window({"since": "어제"})
    assert e.value.code == "invalid"


# ---------------- 구역과 등급 규칙 ----------------

F = ai.kinds(ident=["user_id"], free=["message"], ops=["no", "at"])


def test_grade4_items_are_counted_not_listed():
    s = ai.Section(F, grade4_keys=("grade4_denied", "grade4_downloaded"))
    assert s.add({"no": "D-1", "message": "통제", "at": T0}, grade=4, origin=1, at=T0) is False
    s.add({"no": "D-2", "at": T0}, grade=4, origin=1, at=T0, grade4_key="grade4_downloaded")
    s.add({"no": "D-3", "message": "보통", "at": T0}, grade=2, origin=1, at=T0)
    d = s.to_dict()
    assert d["grade4_denied"] == 1 and d["grade4_downloaded"] == 1
    assert [i["no"] for i in d["items"]] == ["D-3"]
    assert "D-1" not in json.dumps(d, ensure_ascii=False) and "D-2" not in json.dumps(d, ensure_ascii=False)


def test_secret_free_text_withheld_and_unknown_grade_is_secret():
    s = ai.Section(F)
    s.add({"no": "S-1", "user_id": "kim", "message": "대외비 사유"}, grade=3, origin=1)
    s.add({"no": "U-1", "message": "등급 모름"}, grade=None, origin="모름")
    s.add({"no": "P-1", "message": "사내 글"}, grade=2, origin=2)
    items = {i["no"]: i for i in s.to_dict()["items"]}
    assert items["S-1"]["message"] is None and items["S-1"]["withheld"] is True and items["S-1"]["user_id"] == "kim"
    assert items["U-1"]["grade"] == 3 and items["U-1"]["message"] is None and items["U-1"]["origin"] is None
    assert items["P-1"]["message"] == "사내 글" and items["P-1"]["withheld"] is False and items["P-1"]["origin"] == 2


def test_undefined_field_is_rejected():
    s = ai.Section(F)
    with pytest.raises(ValueError):
        s.add({"no": "X", "pw_hash": "..."}, grade=2, origin=1)
    with pytest.raises(ValueError):
        ai.Section({"x": "비밀"})
    with pytest.raises(ValueError):
        ai.kinds(ident=["a"], ops=["a"])


def test_latest_first_max_50_and_truncated():
    s = ai.Section(F, lists=("items", "top"))
    for i in range(60):
        s.add({"no": f"N{i}", "at": T0 + timedelta(minutes=i)}, grade=2, origin=1, at=T0 + timedelta(minutes=i))
    s.add({"no": "T1"}, grade=2, origin=1, into="top")
    s.count("fail_count", 3)
    s.set("mfa_supported", True)
    d = s.to_dict()
    assert len(d["items"]) == 50 and d["items"][0]["no"] == "N59" and d["items"][-1]["no"] == "N10"
    assert d["truncated"] is True and d["top"][0]["no"] == "T1" and d["fail_count"] == 3 and d["mfa_supported"] is True
    assert d["items"][0]["at"] == "2026-12-12T09:59:00"
    with pytest.raises(ValueError):
        s.add({"no": "Z"}, grade=2, origin=1, into="없는목록")


def test_envelope_shape_and_field_kinds():
    s = ai.Section(F)
    s.add({"no": "1"}, grade=2, origin=1)
    w = ai.Window(T0 - timedelta(hours=24), T0)
    with clock.freeze(T0):
        env = ai.envelope("erp", w, {"jobs": s, "access": ai.Section.not_recorded()})
    assert set(env) == {"system", "as_of", "window", "sections", "field_kinds"}
    assert env["system"] == "erp" and env["as_of"] == "2026-12-12T09:00:00"
    assert env["sections"]["access"] == {"not_recorded": True, "items": [], "truncated": False}
    assert env["field_kinds"]["jobs"]["user_id"] == "식별자" and env["field_kinds"]["jobs"]["message"] == "자유글"
    assert env["field_kinds"]["jobs"]["grade"] == "운영" and env["field_kinds"]["access"] == {}


def test_record_and_page_responses():
    rec = ai.record_response("erp", {"exists": True, "user_id": "kim"}, ai.kinds(ident=["user_id"], ops=["exists"]))
    assert rec["grade"] == 2 and rec["origin"] == 1 and rec["user_id"] == "kim" and rec["field_kinds"]["user_id"] == "식별자"
    pf = ai.kinds(ident=["emp_no"])
    p = ai.page_response("erp", [{"emp_no": "E1"}, {"emp_no": "E2"}], pf, page=1, total=501)
    assert p["has_more"] is True and p["page_size"] == 500 and [r["emp_no"] for r in p["items"]] == ["E1", "E2"]
    assert ai.page_response("erp", [], pf, page=2, total=501)["has_more"] is False
    assert ai.parse_page({}) == 1 and ai.parse_page({"page": "3"}) == 3
    with pytest.raises(Invalid):
        ai.parse_page({"page": "0"})


# ---------------- 계정 상태·조치 ----------------

def test_status_mapping():
    assert ai.common_status("영구사용") == "사용" and ai.common_status("기간사용") == "사용"
    assert ai.common_status("잠김") == "잠김" and ai.common_status("영구중지") == "중지" and ai.common_status("휴면") == "휴면"
    assert ai.common_status(None) == "없음" and ai.common_status("이상한값") == "중지"
    assert ai.common_status("사용", ai.STATUS_MAP_PMS) == "사용"
    assert ai.raw_statuses("사용") == ["영구사용", "기간사용"]


def test_parse_action_and_target_check():
    body = {"approval_no": "AP-1", "approver_emp_no": "E9", "requester_emp_no": "E1", "reason": "잠김"}
    a = ai.parse_action(body, "E1")
    assert a.actor("hubx-to-erp") == "연동:hubx-to-erp(승인 AP-1)"
    assert a.detail("hubx-to-erp")["approver_emp_no"] == "E9"
    with pytest.raises(Invalid) as e:
        ai.parse_action(body, "E2")
    assert e.value.code == "대상불일치"
    with pytest.raises(Invalid) as e:
        ai.parse_action({"approval_no": "AP-1"}, "E1")
    assert e.value.code == "invalid"
    assert ai.mask_email("kimcs@example.com") == "ki***@example.com"


# ---------------- 수신 장식자: GET이 자료 본문을 그대로 돌려준다 ----------------

@if_endpoint("IF-T-08", "/toy/ai/accounts/{emp_no}", method="GET")
def _ai_get(req):
    emp_no = req.path_params["emp_no"]
    ai.check_target(emp_no, req.query.get("req_emp_no"))
    data = ai.record_response("toy", {"emp_no": emp_no}, ai.kinds(ident=["emp_no"]))
    return InboundResult(if_key=f"{emp_no}:{req.query.get('req_emp_no')}", data=data)


def _app():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(build_if_router())
    return TestClient(app)


def test_inbound_get_returns_data_body_and_logs_key(system):
    with system.database.session() as s:
        a = toy.Account(peer_system_cd=code("1201", "MES"), direction_cd=code("1202", "받음"), account_id="mes-to-toy",
                        allowed_if="IF-T-08", use_yn=True)
        s.add(a)
        sk = derive_sign_key(accounts.issue_key(a))
    c = _app()
    url = "/if/v1/toy/ai/accounts/E1?req_emp_no=E1"
    h = sign_headers("mes-to-toy", sk, b"", method="GET", url=url)
    r = c.get(url, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["emp_no"] == "E1" and body["system"] == "toy" and "processed" not in body and "result" not in body
    # 같은 요청 ID는 409
    assert c.get(url, headers=h).status_code == 409
    bad = "/if/v1/toy/ai/accounts/E1?req_emp_no=E2"
    r = c.get(bad, headers=sign_headers("mes-to-toy", sk, b"", method="GET", url=bad))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    with system.database.session() as s:
        logs = s.scalars(select(toy.IfLog).order_by(toy.IfLog.log_seq)).all()
        assert logs[0].if_key == "E1:E1" and logs[0].http_status == 200
        assert [lg.http_status for lg in logs] == [200, 409, 422]
