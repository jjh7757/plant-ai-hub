"""ERP 01 7.10절: 대기열 넣기, 송신, 재시도, 4xx, 순서, 수신 서명·중복·보류·경고."""

import json
import uuid
from datetime import datetime, timedelta

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import install_error_handlers
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.inbound import (
    InboundResult, build_if_router, hold_inbound, if_endpoint,
)
from plant_common.integration.outbox import dispatch_due, enqueue, outbound, release_hold, resend
from plant_common.integration.signing import sign_headers, derive_sign_key

from . import toy

ST = lambda n: code("1203", n)  # noqa: E731


def _send_account(db, allowed="IF-T-01,IF-T-02"):
    a = toy.Account(peer_system_cd=code("1201", "ERP"), direction_cd=code("1202", "보냄"), account_id="toy-to-erp",
                    base_url="http://peer", allowed_if=allowed, use_yn=True)
    db.add(a)
    accounts.input_key(a, "peer-issued-key-0123456789")
    db.flush()
    return a


def test_enqueue_cancels_older_waiting(system, db):
    a = enqueue("IF-T-01", "K1", {"v": 1})
    b = enqueue("IF-T-01", "K1", {"v": 2})
    c = enqueue("IF-T-01", "K2", {"v": 3})
    assert a.state_cd == ST("취소") and b.state_cd == ST("대기") and c.state_cd == ST("대기")


def test_dispatch_success_and_log(system):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"result": "ok", "processed": 1, "warnings": []})

    ifclient.set_transport(httpx.MockTransport(handler))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "K1", {"v": 1})
    st = dispatch_due()
    assert st.success == 1
    # 서명 헤더 네 개가 붙었다
    h = seen[0].headers
    assert h["X-IF-Account"] == "toy-to-erp" and h["X-IF-Signature"] and h["X-IF-Timestamp"] and h["X-IF-Request-Id"]
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("성공") and row.done_at is not None
        log = s.scalars(select(toy.IfLog)).one()
        assert log.http_status == 200 and log.peer_result_cd == code("1205", "성공")


def test_2xx_partial_errors_closed_as_success_with_warning(system):
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(
        200, json={"result": "partial", "errors": [{"key": "I-1", "message": "모르는 코드"}]})))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "K1", {"v": 1})
    assert dispatch_due().success == 1
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("성공") and "상대 경고" in row.last_error and "I-1" in row.last_error
        log = s.scalars(select(toy.IfLog)).one()
        assert log.peer_result_cd == code("1205", "경고") and "I-1" in log.warn_detail


def test_2xx_without_errors_or_non_json_unchanged(system):
    bodies = iter([httpx.Response(200, json={"result": "ok", "errors": []}), httpx.Response(200, text="OK")])
    ifclient.set_transport(httpx.MockTransport(lambda r: next(bodies)))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "K1", {"v": 1})
        enqueue("IF-T-01", "K2", {"v": 2})
    assert dispatch_due().success == 2
    with system.database.session() as s:
        for row in s.scalars(select(toy.Outbox)):
            assert row.state_cd == ST("성공") and row.last_error is None
        assert all(g.peer_result_cd == code("1205", "성공") for g in s.scalars(select(toy.IfLog)))


def test_retry_backoff_then_fail(system):
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(503, json={"message": "busy"})))
    outbound("IF-T-01", path="/if/v1/x")
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0), system.database.session() as s:
        _send_account(s)
        s.add(toy.Config(config_key="IF_RETRY_MAX", value_text="3"))
        enqueue("IF-T-01", "K1", {"v": 1})
    with clock.freeze(t0):
        assert dispatch_due().retry == 1
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("대기") and row.try_count == 1
        assert row.next_try_at == t0 + timedelta(minutes=1)  # 첫 간격 × 2^0
    with clock.freeze(t0 + timedelta(seconds=30)):
        assert dispatch_due().picked == 0  # 아직 시각 전
    with clock.freeze(t0 + timedelta(minutes=1)):
        dispatch_due()
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.try_count == 2 and row.next_try_at == t0 + timedelta(minutes=1) + timedelta(minutes=2)
    with clock.freeze(t0 + timedelta(minutes=10)):
        assert dispatch_due().failed == 1  # 최대 3회
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("실패") and "503" in row.last_error
        resend(row)  # 담당자 재전송: 대기, 시도횟수 0
        assert row.state_cd == ST("대기") and row.try_count == 0


def test_4xx_fails_without_retry(system):
    ifclient.set_transport(httpx.MockTransport(
        lambda r: httpx.Response(422, json={"code": "PM없음", "message": "PM이 없습니다"})))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "K1", {"v": 1})
    st = dispatch_due()
    assert st.failed == 1 and st.retry == 0
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("실패") and "PM없음" in row.last_error


def test_dispatch_order_by_rank(system):
    order = []
    ifclient.set_transport(httpx.MockTransport(
        lambda r: (order.append(json.loads(r.content)["bundle"]), httpx.Response(200, json={}))[1]))
    rank = {"biz-units": 1, "depts": 2, "employees": 3}
    outbound("IF-T-01", path=lambda p: f"/org/{p['bundle']}", rank=lambda p: rank[p["bundle"]])
    with system.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "E1", {"bundle": "employees"})
        enqueue("IF-T-01", "D1", {"bundle": "depts"})
        enqueue("IF-T-01", "B1", {"bundle": "biz-units"})
    dispatch_due()
    assert order == ["biz-units", "depts", "employees"]


# ---------------- 수신 ----------------

CLOSED = {"202612": True}


@if_endpoint("IF-T-02", "/toy/results", key_of=lambda p: p.get("key") if p else None)
def _receive(req):
    p = req.payload
    if CLOSED.get(p.get("yyyymm")):
        return hold_inbound(f"생산실적마감 {p['yyyymm']}")
    return InboundResult(processed=1, warnings=["출고 없는 투입"] if p.get("warn") else [])


def _app():
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(build_if_router())
    return TestClient(app)


def _recv_account(db, allowed="IF-T-02"):
    a = toy.Account(peer_system_cd=code("1201", "MES"), direction_cd=code("1202", "받음"), account_id="mes-to-toy",
                    allowed_if=allowed, use_yn=True)
    db.add(a)
    raw = accounts.issue_key(a)
    db.flush()
    return derive_sign_key(raw)


def _post(c, sk, payload, *, account="mes-to-toy", rid=None, ts=None):
    body = json.dumps(payload).encode()
    h = sign_headers(account, sk, body, request_id=rid, timestamp=ts)
    return c.post("/if/v1/toy/results", content=body, headers=h)


def test_inbound_ok_duplicate_and_bad_signature(system):
    with system.database.session() as s:
        sk = _recv_account(s)
    c = _app()
    rid = str(uuid.uuid4())
    r = _post(c, sk, {"key": "W1", "yyyymm": "202611", "warn": True}, rid=rid)
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["warnings"] == ["출고 없는 투입"]
    # 같은 요청 ID는 거절(연동 계약 6절)
    r2 = _post(c, sk, {"key": "W1", "yyyymm": "202611"}, rid=rid)
    assert r2.status_code == 409 and r2.json()["code"] == "duplicate_request"
    # 서명이 다르면 401
    r3 = _post(c, derive_sign_key("wrong-key-000000000000"), {"key": "W2"})
    assert r3.status_code == 401
    # 시각 차 300초 초과
    r4 = _post(c, sk, {"key": "W3"}, ts=clock.epoch_seconds() - 400)
    assert r4.status_code == 401
    with system.database.session() as s:
        logs = s.scalars(select(toy.IfLog).order_by(toy.IfLog.log_seq)).all()
        ok = logs[0]
        assert ok.pms_result_cd == code("1205", "경고") and ok.warn_detail == "출고 없는 투입"
        assert ok.if_key == "W1"
        assert [lg.http_status for lg in logs] == [200, 409, 401, 401]


def test_inbound_not_allowed_interface(system):
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-99")
    r = _post(_app(), sk, {"key": "W1"})
    assert r.status_code == 403


def test_inbound_hold_and_release(system):
    with system.database.session() as s:
        sk = _recv_account(s)
    r = _post(_app(), sk, {"key": "W9", "yyyymm": "202612"})
    assert r.status_code == 200 and r.json()["held"] == 1
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.direction_cd == code("1202", "받음") and row.state_cd == ST("보류")
        assert row.hold_reason == "생산실적마감 202612"
    CLOSED["202612"] = False  # 마감을 푼다
    try:
        with system.database.session() as s:
            assert release_hold("생산실적마감 202612") == 1
        st = dispatch_due()
        assert st.success == 1
        with system.database.session() as s:
            assert s.scalars(select(toy.Outbox)).one().state_cd == ST("성공")
    finally:
        CLOSED["202612"] = True
