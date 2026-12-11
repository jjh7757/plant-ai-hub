"""연동내역조회 (ERP 01 5.60절) + 기록의 본문 (7.11절)."""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.inbound import InboundResult, if_endpoint
from plant_common.integration.outbox import dispatch_due, enqueue
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ifm.models import IfAccount, IfLog, IfOutbox

P = "/api/v1/if/FrmWIFLogList"
SECRET_MEMO = "극비 도면 내용 ABC-777"


# 시험용 받는 처리: 지금 처리한 값을 돌려주며 경고·등급을 고른다(받는 쪽 공통 처리의 기록 규칙을 본다)
@if_endpoint("IF-MES-99", "/test/log-list")
def _recv(req):
    p = req.payload or {}
    return InboundResult(processed=1, warnings=["출고 없는 투입: LOT-1"] if p.get("warn") else [], if_key=p.get("key"),
                         sec_grade=3 if p.get("secret") else None)


def _receive(client, raw: str, payload: dict):
    body = json.dumps(payload, ensure_ascii=False).encode()
    h = sign_headers("mes-to-erp", derive_sign_key(raw), body, method="POST", url="/if/v1/test/log-list")
    return client.post("/if/v1/test/log-list", content=body, headers=h)


@pytest.fixture()
def world(admin, db, client):
    with db() as s:
        m = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one()
        raw = accounts.issue_key(m)
        m.allowed_if = m.allowed_if + ",IF-MES-99"
        accounts.input_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one(),
                           "mes-issued-key-0123456789abc")
    assert _receive(client, raw, {"key": "N1", "mobile": "010-1111-2222", "memo": "보통 내용"}).status_code == 200
    r = _receive(client, raw, {"key": "W1", "warn": True})
    assert r.status_code == 200 and r.json()["warnings"] == ["출고 없는 투입: LOT-1"]
    assert _receive(client, raw, {"key": "S1", "secret": True, "memo": SECRET_MEMO}).status_code == 200
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={"result": "ok"})))
    with db() as s:
        enqueue("IF-MES-01", "items:OK", {"bundle": "items", "rows": [{"item_no": "A1"}]})
    dispatch_due()
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(422, json={"code": "invalid", "message": "품목 없음"})))
    with db() as s:
        enqueue("IF-MES-01", "items:SECRET", {"bundle": "items", "rows": [{"memo": SECRET_MEMO}]}, sec_grade=3)
        enqueue("IF-MES-01", "items:BAD", {"bundle": "items", "rows": [{"mobile": "010-3333-4444", "memo": "공개 메모"}]},
                sec_grade=1)
    dispatch_due()
    return {"raw": raw}


def _q(admin, **cond):
    cond.setdefault("log_from", clock.today().isoformat())
    cond.setdefault("log_to", clock.today().isoformat())
    r = admin.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _by_key(rows, if_key):
    return next(r for r in rows if r["if_key"] == if_key)


def _body(admin, row):
    r = admin.post(f"{P}/actions/body", json={"rows": [row]})
    assert r.status_code == 200, r.text
    return r.json()["result"], r.text


# 5.60 화면 정의
def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    d["cond"] = [c for c in d["cond"] if not c.get("hidden")]  # Jump가 채우는 숨은 조건(실행·기록 번호)은 빼고 본다
    assert d["kind"] == "조회" and d["buttons"] == ["query"] and [a["id"] for a in d["actions"]] == ["body"]
    assert d["actions"][0]["need"] == "read"
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "일시", "방향", "인터페이스", "상대시스템", "연동키", "요청ID", "소요시간(ms)", "HTTP상태", "Agent 결과", "ERP 결과",
        "오류내용", "업무경고", "본문요약여부"]
    assert [c["label"] for c in d["cond"]] == ["일자(부터)", "일자(까지)", "방향", "인터페이스", "상대시스템", "연동키",
                                               "결과", "업무경고만"]
    assert next(c for c in d["cond"] if c["name"] == "log_from")["required"] is True


# 5.60 규칙: 업무경고는 연동 오류와 따로 보이고, 경고가 있으면 ERP 결과는 경고(1028)
def test_warning_is_separate_from_errors(admin, world):
    rows = _q(admin)
    w = _by_key(rows, "W1")
    assert w["erp_result"] == "경고" and w["agent_result"] == "성공" and w["warn_detail"] == "출고 없는 투입: LOT-1"
    assert w["error_text"] is None and w["http_status"] == 200 and w["direction_nm"] == "받음"
    assert w["peer_system_nm"] == "MES" and w["request_id"] and w["elapsed_ms"] is not None and w["started_at"]
    n = _by_key(rows, "N1")
    assert n["erp_result"] == "성공" and n["warn_detail"] is None
    assert [r["if_key"] for r in _q(admin, warn_only=True)] == ["W1"]
    assert all(r["warn_detail"] is None for r in rows if r["if_key"] != "W1")
    bad = _by_key(rows, "items:BAD")
    assert bad["agent_result"] == "실패" and "품목 없음" in bad["error_text"] and bad["http_status"] == 422
    assert bad["direction_nm"] == "보냄" and bad["warn_detail"] is None


def test_conditions(admin, world):
    rows = _q(admin)
    assert len(rows) == 6
    assert {r["if_key"] for r in _q(admin, direction=code("1025", "받음"))} == {"N1", "W1", "S1"}
    assert {r["if_key"] for r in _q(admin, direction=code("1025", "보냄"))} == {"items:OK", "items:SECRET", "items:BAD"}
    assert {r["if_no"] for r in _q(admin, if_no="IF-MES-99")} == {"IF-MES-99"} and len(_q(admin, if_no="IF-MES-01")) == 3
    assert len(_q(admin, peer_system=code("1024", "MES"))) == 6 and _q(admin, peer_system=code("1024", "PMS")) == []
    assert {r["if_key"] for r in _q(admin, if_key="items:")} == {"items:OK", "items:SECRET", "items:BAD"}
    assert {r["if_key"] for r in _q(admin, result=code("1028", "실패"))} == {"items:SECRET", "items:BAD"}
    assert {r["if_key"] for r in _q(admin, result=code("1028", "경고"))} == {"W1"}
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    assert _q(admin, log_from=tomorrow, log_to=tomorrow) == []
    # 일자는 필수
    r = admin.post(f"{P}/query", json={"cond": {"log_from": None}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "log_from"


# 7.11: 등급이 대외비 이상이면 [본문보기]는 요약만
def test_body_view_secret_grade_shows_summary_only(admin, world):
    rows = _q(admin)
    sent = _by_key(rows, "items:SECRET")
    assert sent["body_is_summary"] is True
    res, text = _body(admin, sent)
    assert res["summary"] is True and "sha256" in res["body"] and res["body"]["if_key"] == "items:SECRET"
    assert SECRET_MEMO not in text and "대외비" in admin.post(f"{P}/actions/body", json={"rows": [sent]}).json()["message"]
    # 받은 호출도 같다(받는 처리가 돌려준 등급)
    recv = _by_key(rows, "S1")
    assert recv["body_is_summary"] is True
    res, text = _body(admin, recv)
    assert res["summary"] is True and "sha256" in res["body"] and SECRET_MEMO not in text
    # 기록에도 원문이 없다
    with admin.app.state.system.database.session() as s:
        assert all(SECRET_MEMO not in (lg.body or "") for lg in s.scalars(select(IfLog)))


def test_body_view_shows_body_for_normal_grade_without_sensitive_fields(admin, world):
    rows = _q(admin)
    bad = _by_key(rows, "items:BAD")
    assert bad["body_is_summary"] is False
    res, text = _body(admin, bad)
    assert res["summary"] is False and res["body"]["rows"][0]["memo"] == "공개 메모"
    assert "010-3333-4444" not in text and res["body"]["rows"][0]["mobile"] == "(가림)"  # 휴대전화는 본문에 넣지 않는다
    res, _ = _body(admin, _by_key(rows, "N1"))
    assert res["body"]["memo"] == "보통 내용" and res["body"]["mobile"] == "(가림)" and res["summary"] is False


def test_body_view_summarizes_even_if_log_kept_raw_body(admin, world, db):
    """기록에 본문이 요약 없이 남았더라도(등급이 기록 뒤에 올랐거나 잘못 쌓인 경우), 원천 건의 등급이
    대외비 이상이면 본문보기는 요약만 낸다."""
    rows = _q(admin)
    sent = _by_key(rows, "items:SECRET")
    with db() as s:
        lg = s.get(IfLog, sent["log_seq"])
        lg.body = json.dumps({"bundle": "items", "rows": [{"memo": SECRET_MEMO}]}, ensure_ascii=False)
        lg.body_is_summary = False
        assert s.get(IfOutbox, lg.outbox_seq).sec_grade == 3
    res, text = _body(admin, sent)
    assert res["summary"] is True and "sha256" in res["body"] and SECRET_MEMO not in text
    # 같은 모양이어도 등급이 낮은 건이면 본문이 보인다
    with db() as s:
        ob = s.get(IfOutbox, s.get(IfLog, sent["log_seq"]).outbox_seq)
        ob.sec_grade = 2
    res, _ = _body(admin, sent)
    assert res["summary"] is False and res["body"]["rows"][0]["memo"] == SECRET_MEMO


def test_body_view_bad_row(admin, world):
    assert admin.post(f"{P}/actions/body", json={"rows": []}).status_code == 422
    assert admin.post(f"{P}/actions/body", json={"rows": [{"log_seq": 999999}]}).status_code == 404


def test_log_has_no_secret_values(admin, world, db):
    """연동 기록 어디에도 인증키 원문이 없다(7.11절 "휴대전화, 비밀번호, 인증키는 본문에 넣지 않는다")."""
    with db() as s:
        for lg in s.scalars(select(IfLog)):
            assert world["raw"] not in " ".join(str(getattr(lg, c) or "") for c in ("body", "agent_detail", "erp_detail",
                                                                                    "warn_detail", "account_id"))
            assert "010-" not in (lg.body or "")


# 7.1 권한: 읽기 권한이면 조회·본문보기, 권한이 없으면 모두 거절
def test_permissions(admin, world, make_user, login_as):
    make_user("log_viewer", ["회계"])
    make_user("log_none", ["인사"])
    row = _by_key(_q(admin), "items:SECRET")
    v = login_as("log_viewer")
    cond = {"log_from": clock.today().isoformat(), "log_to": clock.today().isoformat()}
    assert v.post(f"{P}/query", json={"cond": cond}).status_code == 200
    assert v.get(f"{P}/def").json()["def"]["actions"][0]["id"] == "body"
    r = v.post(f"{P}/actions/body", json={"rows": [row]})
    assert r.status_code == 200 and r.json()["result"]["summary"] is True  # 읽기 권한이어도 대외비는 요약
    n = login_as("log_none")
    assert n.get(f"{P}/def").status_code == 403 and n.post(f"{P}/query", json={"cond": cond}).status_code == 403
    assert n.post(f"{P}/actions/body", json={"rows": [row]}).status_code == 403
