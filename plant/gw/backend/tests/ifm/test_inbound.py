"""01 7.13 연동 수신 장치 `@if_endpoint`: 검사 순서, 동기, 비밀 응답, 보류, 경고, 기록."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from gw.modules.ifm import keys
from gw.modules.ifm.models import IfAccount, IfLog, IfOutbox
from gw.modules.ifm.services import (
    InboundRequest, InboundResult, SyncResult, dispatch_due, hold_inbound, if_endpoint, release_hold,
)

from tests.ifhelp import issue_key, signed_get, signed_post

CALLS: list = []


@pytest.fixture(autouse=True)
def _reset_calls():
    CALLS.clear()


def _logs(db, **where):
    with db() as s:
        q = select(IfLog).order_by(IfLog.log_seq)
        return [(lg, code_name(lg.agent_result), code_name(lg.gw_result)) for lg in s.scalars(q)]


@if_endpoint("IF-GW-04", "/gw/test/results")
def _receive(req: InboundRequest) -> InboundResult:
    CALLS.append(req)
    if req.payload.get("warn"):
        return InboundResult(processed=1, warnings=["부서 D310의 부서장 150099 미수신"])
    if req.payload.get("reject"):
        raise Invalid("거절합니다.")
    if req.payload.get("hold"):
        return hold_inbound("시험 보류", rows=3, if_key=req.payload["hold"])
    return InboundResult(processed=2, skipped=1, if_key=req.payload.get("key"))


def test_receive_ok_and_log(client, db):  # 7.13 받는 순서: 검사 → 받는 처리 → if_log(호출방식 대기열, Agent 성공, GW 성공)
    r = signed_post(client, "/gw/test/results", {"key": "K1"})
    assert r.status_code == 200
    assert r.json() == {"result": "ok", "processed": 2, "skipped": 1, "held": 0, "errors": [], "warnings": []}
    (lg, agent, gw), = _logs(db)
    assert (agent, gw) == ("성공", "성공") and code_name(lg.call_kind) == "대기열" and code_name(lg.direction) == "받음"
    assert lg.if_no == "IF-GW-04" and lg.if_key == "K1" and lg.account_id == "erp-to-gw" and lg.http_status == 200
    assert (lg.processed_count, lg.skipped_count) == (2, 1) and lg.request_id and lg.body == '{"key": "K1"}'
    with db() as s:
        assert s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one().last_used_at is not None


def test_bad_signature_401(client, db):  # 7.13 서명: 서명이 틀리면 401, Agent 실패로 기록
    r = signed_post(client, "/gw/test/results", {"a": 1}, headers={"X-IF-Signature": "0" * 64})
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated" and not CALLS
    (lg, agent, gw), = _logs(db)
    assert agent == "실패" and gw is None and "서명" in lg.agent_detail and lg.http_status == 401


def test_wrong_key_401(client):  # 7.13 서명: 다른 키로 서명
    issue_key(client.app)
    r = signed_post(client, "/gw/test/results", {"a": 1}, key="x" * 64)
    assert r.status_code == 401 and not CALLS


def test_timestamp_skew_401(client, db):  # 7.13 서명: 시각 차 300초 초과 거절(`if.sig_skew_sec`)
    now = clock.epoch_seconds()
    assert signed_post(client, "/gw/test/results", {}, timestamp=now - 290).status_code == 200  # 경계(300초)에 10초 여유: 느린 기계에서 요청이 늦게 닿아도 흔들리지 않게
    r = signed_post(client, "/gw/test/results", {}, timestamp=now - 400)
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."  # 서명 전 실패는 모두 같은 문구
    assert "허용 범위" in _logs(db)[-1][0].agent_detail  # 사유는 연동 기록에만
    assert signed_post(client, "/gw/test/results", {}, timestamp=now + 400).status_code == 401


def test_unknown_account_and_no_key_401(client):  # 7.14: 계정이 없거나 키가 없으면 401
    issue_key(client.app)
    assert signed_post(client, "/gw/test/results", {}, account="nobody", key="k" * 64).status_code == 401
    # gw-to-erp는 보냄 계정이라 받을 수 없다
    assert signed_post(client, "/gw/test/results", {}, account="gw-to-erp", key="k" * 64).status_code == 401


def test_not_allowed_interface_403(client, db):  # 7.13: 허용 인터페이스 밖(erp-to-gw는 IF-GW-03을 부를 수 없다)
    @if_endpoint("IF-GW-03", "/gw/test/forbidden")
    def f(req):
        CALLS.append(req)

    r = signed_post(client, "/gw/test/forbidden", {})
    assert r.status_code == 403 and r.json()["code"] == "forbidden" and not CALLS
    (_, agent, _), = _logs(db)
    assert agent == "실패"
    # 서명이 틀리면 허용 인터페이스를 따지기 전에 같은 401(계정·인터페이스를 알리지 않는다, 연동 계약 6절)
    bad = signed_post(client, "/gw/test/forbidden", {}, headers={"X-IF-Signature": "0" * 64})
    ghost = signed_post(client, "/gw/test/forbidden", {}, account="nobody", key="k" * 64)
    assert bad.status_code == ghost.status_code == 401 and bad.json() == ghost.json() and "IF-GW" not in bad.text


def test_oversized_body_is_413(client, db):  # 연동 계약 6절: 본문 상한 1MB(읽다가 끊는다)
    r = signed_post(client, "/gw/test/results", {"key": "BIG", "memo": "x" * 1_100_000})
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large" and not CALLS
    assert _logs(db)[-1][0].http_status == 413


def test_human_session_cannot_call_if(admin):  # 7.14 사람 계정과 분리: 사람 세션(쿠키)만으로는 연동 주소가 열리지 않는다
    r = admin.post("/if/v1/gw/test/results", json={"a": 1})
    assert r.status_code == 401 and not CALLS


def test_unknown_path_and_method(client):
    issue_key(client.app)
    assert signed_post(client, "/gw/test/none", {}).status_code == 404
    assert signed_get(client, "/gw/test/results").status_code == 405


def test_duplicate_request_id_replays_first_response(client, db):  # 7.13: 같은 요청ID(대기열 수신)는 처리하지 않고 앞의 응답을 그대로
    rid = "11111111-1111-4111-8111-111111111111"
    r1 = signed_post(client, "/gw/test/results", {"key": "K1", "warn": True}, request_id=rid)
    r2 = signed_post(client, "/gw/test/results", {"key": "K1", "warn": True}, request_id=rid)
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    assert len(CALLS) == 1  # 받는 처리는 한 번만
    rows = _logs(db)
    assert [(a, g) for _, a, g in rows] == [("성공", "경고"), ("경고", None)]  # 둘째 기록은 되풀이 표시


def test_duplicate_failed_request_replays_same_status(client):  # 첫 응답이 업무 거절이어도 그대로 되풀이
    rid = "22222222-2222-4222-8222-222222222222"
    assert signed_post(client, "/gw/test/results", {"reject": 1}, request_id=rid).status_code == 422
    r = signed_post(client, "/gw/test/results", {"reject": 1}, request_id=rid)
    assert r.status_code == 422 and "거절합니다" in r.json()["message"] and len(CALLS) == 1


def test_bad_json_400(client):  # 7.13: 본문 형식 검사
    r = signed_post(client, "/gw/test/results", raw=b"{not json")
    assert r.status_code == 400 and r.json()["code"] == "invalid" and not CALLS


def test_warnings_logged_as_warning(client, db):  # 7.13 경고: gw_result 경고, warn_detail, 200
    r = signed_post(client, "/gw/test/results", {"warn": True})
    assert r.status_code == 200 and r.json()["warnings"] == ["부서 D310의 부서장 150099 미수신"]
    (lg, agent, gw), = _logs(db)
    assert gw == "경고" and "D310" in lg.warn_detail


def test_business_reject_rolls_back_and_logs_failure(client, db):  # 4.6 업무 거절 → 409/422, if_log 실패
    @if_endpoint("IF-GW-04", "/gw/test/rollback")
    def f(req):
        s = req.session
        s.add(IfLog(direction=code("1515", "받음"), if_no="IF-GW-04", started_at=clock.now_ms(), ended_at=clock.now_ms(),
                    agent_result=code("1517", "성공"), request_id="rollback-marker"))
        s.flush()
        raise Conflict("이미 처리했습니다.")

    r = signed_post(client, "/gw/test/rollback", {})
    assert r.status_code == 409 and r.json()["errors"] == ["이미 처리했습니다."]
    rows = _logs(db)
    assert [lg.request_id for lg, _, _ in rows if lg.request_id == "rollback-marker"] == []  # 받는 처리의 쓰기는 롤백
    lg, agent, gw = rows[-1]
    assert (agent, gw, lg.http_status, lg.error_count) == ("성공", "실패", 409, 1)


def test_receive_bug_is_500(client, db):  # 받는 처리의 버그는 500(상대가 재시도)
    @if_endpoint("IF-GW-04", "/gw/test/bug")
    def f(req):
        raise RuntimeError("boom")

    r = signed_post(client, "/gw/test/bug", {})
    assert r.status_code == 500
    assert _logs(db)[-1][2] == "실패"


def test_path_params_become_key(client, db):  # 경로 변수는 `req.path_params`, 연동 키가 없으면 그 값이 연동 키
    @if_endpoint("IF-GW-04", "/gw/test/org/{bundle}")
    def f(req):
        CALLS.append(req.path_params)
        return InboundResult(processed=1)

    assert signed_post(client, "/gw/test/org/depts", {"rows": []}).status_code == 200
    assert CALLS == [{"bundle": "depts"}] and _logs(db)[-1][0].if_key == "depts"


def test_secret_grade_body_is_summarized(client, db):  # 7.13 본문 기록: 대외비 이상은 요약(인터페이스, 연동 키, 항목 수, SHA-256)
    @if_endpoint("IF-GW-04", "/gw/test/secret")
    def f(req):
        return InboundResult(processed=1, sec_grade=code("1508", "대외비"), if_key="D1")

    assert signed_post(client, "/gw/test/secret", {"title": "비밀 제목", "password": "pw"}).status_code == 200
    lg = _logs(db)[-1][0]
    assert lg.body_is_summary is True and "sha256" in lg.body and "비밀 제목" not in lg.body


def test_sensitive_fields_scrubbed_in_log(client, db):  # 7.13 본문 기록: 비밀번호·인증키·토큰·작성 화면 주소는 어떤 기록에도 없다
    assert signed_post(client, "/gw/test/results", {"password": "p@ss", "auth_key": "k", "token": "t",
                                                      "compose_url": "http://x/#t", "ok": 1}).status_code == 200
    body = json.loads(_logs(db)[-1][0].body)
    assert body["password"] == body["auth_key"] == body["token"] == body["compose_url"] == "(가림)" and body["ok"] == 1


# ---------------------------------------------------------------- 동기 호출·비밀 응답


@if_endpoint("IF-GW-05", "/gw/test/status", method="GET", sync=True)
def _status(req: InboundRequest):
    CALLS.append(req)
    return SyncResult({"header": {"doc": req.query["erp_doc_no"]}, "lines": [1, 2]}, if_key=req.query["erp_doc_no"],
                      log_detail=f"조회자 {req.query.get('req_emp_no')}")


def test_sync_get_returns_body_and_logs(client, db):  # 7.13 동기 호출: GET은 본문 자리에 빈 문자열 서명, 쿼리 전달, 응답 그대로
    r = signed_get(client, "/gw/test/status", {"doc_kind_cd": "Slip", "erp_doc_no": "S1", "req_emp_no": "E9"})
    assert r.status_code == 200 and r.json() == {"header": {"doc": "S1"}, "lines": [1, 2]}
    assert CALLS[0].query["req_emp_no"] == "E9" and CALLS[0].payload is None
    lg, agent, gw = _logs(db)[-1]
    assert code_name(lg.call_kind) == "동기" and (agent, gw) == ("성공", "성공") and lg.if_key == "S1"
    assert "응답 200" in lg.gw_detail and "조회자 E9" in lg.gw_detail
    assert json.loads(lg.resp_summary)["lines"] == "[2건]" and lg.processed_count == 0


def test_sync_get_bad_signature_401(client):  # GET 서명 검사
    r = signed_get(client, "/gw/test/status", {"erp_doc_no": "S1"}, headers={"X-IF-Signature": "f" * 64})
    assert r.status_code == 401 and not CALLS


@if_endpoint("IF-GW-02", "/gw/test/drafts", sync=True, secret_response=True)
def _draft(req: InboundRequest):
    CALLS.append(req)
    if req.payload.get("bad"):
        raise Invalid("기안자불가", code="기안자불가")
    return {"draft_no": "D-1", "compose_url": "https://gw.example.local/approval/compose/erp/D-1#tok123",
            "expires_at": "2026-12-09T10:00:00"}


def test_secret_response_duplicate_is_409(client, db):  # 7.13 비밀 응답: 같은 요청ID는 처리도 응답 저장도 하지 않고 409 duplicate_request
    rid = "33333333-3333-4333-8333-333333333333"
    r1 = signed_post(client, "/gw/test/drafts", {"x": 1}, request_id=rid)
    assert r1.status_code == 200 and r1.json()["compose_url"].endswith("#tok123")
    r2 = signed_post(client, "/gw/test/drafts", {"x": 1}, request_id=rid)
    assert r2.status_code == 409 and r2.json()["code"] == "duplicate_request" and "compose_url" not in r2.json()
    assert len(CALLS) == 1
    rows = _logs(db)
    first = rows[0][0]
    assert code_name(first.call_kind) == "동기"
    summ = json.loads(first.resp_summary)  # 작성 화면 주소는 SHA-256 앞 12자만, 토큰 원문은 어디에도 없다
    assert len(summ["compose_url_sha12"]) == 12 and summ["draft_no"] == "D-1" and summ["expires_at"]
    assert all("tok123" not in str(v) for v in (first.resp_summary, first.body, first.gw_detail))
    assert rows[1][1] == "실패" and rows[1][0].http_status == 409


def test_sync_new_request_id_is_reissue(client):  # 새 요청ID로 다시 부르면 처리한다(재발급)
    assert signed_post(client, "/gw/test/drafts", {}).status_code == 200
    assert signed_post(client, "/gw/test/drafts", {}).status_code == 200 and len(CALLS) == 2


def test_sync_business_reject_422(client, db):  # 동기 업무 거절은 그 상태와 코드로 답한다
    r = signed_post(client, "/gw/test/drafts", {"bad": 1})
    assert r.status_code == 422 and r.json()["code"] == "기안자불가"
    lg, agent, gw = _logs(db)[-1]
    assert (agent, gw, lg.http_status) == ("성공", "실패", 422)


def test_sync_cannot_hold(client, db):  # 7.13 동기 호출: hold_inbound를 부르면 500과 오류 기록
    @if_endpoint("IF-GW-05", "/gw/test/syncheld", sync=True)
    def f(req):
        return hold_inbound("안 됨")

    r = signed_post(client, "/gw/test/syncheld", {})
    assert r.status_code == 500
    lg, agent, gw = _logs(db)[-1]
    assert gw == "실패" and "hold_inbound" in lg.gw_detail
    with db() as s:
        assert s.scalars(select(IfOutbox)).first() is None


def test_secret_response_requires_sync():
    with pytest.raises(ValueError):
        if_endpoint("IF-GW-04", "/gw/test/x", secret_response=True)


# ---------------------------------------------------------------- 보류


def test_hold_inbound_and_release(client, db):  # 7.13 보류: 200으로 받고 받음·보류로 남김 → release_hold → 송신 작업이 받는 처리를 다시 부른다
    r = signed_post(client, "/gw/test/results", {"hold": "H1"})
    assert r.status_code == 200 and r.json()["held"] == 3 and r.json()["processed"] == 0
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert (code_name(row.direction), code_name(row.state), row.hold_reason, row.held_rows, row.if_key) == \
               ("받음", "보류", "시험 보류", 3, "H1")
        assert row.path == "/gw/test/results" and row.request_id and json.loads(row.payload) == {"hold": "H1"}
    lg = _logs(db)[-1][0]
    assert lg.held_count == 3 and "보류" in lg.gw_detail
    assert dispatch_due().picked == 0  # 보류 건은 건드리지 않는다
    # 다시 처리할 때는 보류하지 않게 바꾼다
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        row.payload = json.dumps({"key": "H1"})
        assert release_hold("시험 보류") == 1
    st = dispatch_due()
    assert st.picked == 1 and st.success == 1
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert code_name(row.state) == "성공" and row.done_at is not None and row.hold_reason is None
    assert len(CALLS) == 2  # 처음 받을 때 + 재처리


def test_reprocess_held_can_hold_again_and_fail(client, db):  # 재처리에서 다시 보류하거나 업무 거절이면 그 상태로
    signed_post(client, "/gw/test/results", {"hold": "H2"})
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert release_hold("시험 보류") == 1
    assert dispatch_due().held == 1  # 같은 본문이라 또 보류
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert code_name(row.state) == "보류"
        row.payload = json.dumps({"reject": 1})
        release_hold("시험 보류")
    assert dispatch_due().failed == 1
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert code_name(row.state) == "실패" and "거절합니다" in row.last_error


def test_hold_replaces_older_same_key(client, db):  # 같은 연동 키의 옛 보류 건은 새 건으로 대체
    signed_post(client, "/gw/test/results", {"hold": "HK"})
    signed_post(client, "/gw/test/results", {"hold": "HK"})
    with db() as s:
        states = [code_name(r.state) for r in s.scalars(select(IfOutbox).order_by(IfOutbox.outbox_seq))]
    assert states == ["취소", "보류"]


SEEN_ACCT: list[tuple] = []


@if_endpoint("IF-GW-04", "/gw/test/acct")
def _acct(req: InboundRequest) -> InboundResult:
    """보류 재처리의 계정 재확인 시험: 처음엔 보류, 재처리 때 계정·행위자를 적는다."""
    from plant_common import context as ctxmod

    if not req.reprocessing:
        return hold_inbound("계정 시험 보류", if_key="AC1")
    c = ctxmod.current()
    SEEN_ACCT.append((req.account_id, req.reprocessing, c.actor_kind, c.actor_label))
    return InboundResult(processed=1)


def _hold_acct(client, db):
    SEEN_ACCT.clear()
    assert signed_post(client, "/gw/test/acct", {"x": 1}).json()["held"] == 1
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.path == "/gw/test/acct")).one()
        assert row.hold_account == "erp-to-gw"  # 보류할 때 보낸 계정을 적는다
        assert release_hold("계정 시험 보류") == 1


def test_reprocess_records_original_account_as_actor(client, db):  # 연동 계약 6절 "재처리": 행위자 연동:{계정}(재처리)
    _hold_acct(client, db)
    assert dispatch_due().success == 1
    assert SEEN_ACCT == [("erp-to-gw", True, "if", "연동:erp-to-gw(재처리)")]
    lg = _logs(db)[-1][0]
    assert lg.agent_detail == "보류 재처리" and lg.account_id == "erp-to-gw"


def test_reprocess_fails_after_key_revoked(client, db):  # 키를 폐기한 뒤 보류 건 재처리 → 반영하지 않고 실패, 기록
    _hold_acct(client, db)
    with db() as s:
        keys.revoke_key(s, s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one(), by_user=None,
                        reason="시험")
    st = dispatch_due()
    assert st.failed == 1 and st.success == 0 and SEEN_ACCT == []
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.path == "/gw/test/acct")).one()
        assert code_name(row.state) == "실패" and row.last_error.startswith("계정 사용 불가")
    lg, _agent, gw = _logs(db)[-1]
    assert gw == "실패" and "계정 사용 불가" in lg.gw_detail


def test_signature_covers_path_query_and_method(client, db):  # 연동 계약 6절 "인증" 서명 v2(2026-12-11)
    q = {"doc_kind_cd": "Slip", "erp_doc_no": "S1", "req_emp_no": "E9"}
    assert signed_get(client, "/gw/test/status", q).status_code == 200
    # 쿼리를 바꾸면(다른 문서·다른 조회자) 401
    assert signed_get(client, "/gw/test/status", {**q, "erp_doc_no": "S2"}, signed_as=("GET", "/gw/test/status", q)).status_code == 401
    # 경로를 바꾸면 401
    assert signed_get(client, "/gw/test/status", q, signed_as=("GET", "/gw/test/other", q)).status_code == 401
    # 메서드를 바꾸면 401
    assert signed_get(client, "/gw/test/status", q, signed_as=("POST", "/gw/test/status", q)).status_code == 401
    # 본문이 있는 POST: 같은 계정에 허용된 다른 주소로 옮기면 401
    assert signed_post(client, "/gw/test/results", {"key": "MV"}, signed_as=("POST", "/if/v1/gw/test/acct")).status_code == 401
    assert len(CALLS) == 1


# ---------------------------------------------------------------- 인증키 상태와 수신


def test_revoked_key_gives_401(client, db):  # 7.14 폐기: 그 계정의 받는 호출은 401
    assert signed_post(client, "/gw/test/results", {}).status_code == 200
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        keys.revoke_key(s, a, by_user=None, reason="시험")
    assert signed_post(client, "/gw/test/results", {}).status_code == 401


def test_overlap_old_key_accepted_until_end(client, db):  # 7.14 재발급: 겹침 시간 안은 옛 키도, 끝나면 옛 키는 401
    old = issue_key(client.app)
    t0 = clock.now()
    with clock.freeze(t0), db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        new = keys.reissue_key(s, a, by_user=None, reason="시험", overlap_min=10)
    with clock.freeze(t0 + timedelta(minutes=5)):
        assert signed_post(client, "/gw/test/results", {}, key=old).status_code == 200
        assert signed_post(client, "/gw/test/results", {}, key=new).status_code == 200
    with clock.freeze(t0 + timedelta(minutes=11)):
        assert signed_post(client, "/gw/test/results", {}, key=old).status_code == 401
        assert signed_post(client, "/gw/test/results", {}, key=new).status_code == 200


def test_expired_validity_gives_401(client, db):  # 7.14 유효기간: 유효종료일이 지난 계정은 401
    issue_key(client.app)
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        a.valid_to = clock.today() - timedelta(days=1)
    assert signed_post(client, "/gw/test/results", {}).status_code == 401
