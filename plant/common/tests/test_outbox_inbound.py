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


def test_each_attempt_uses_new_request_id_and_duplicate_request_is_sender_defect(system):
    """시도마다 새 요청 ID(재시도도). 409 duplicate_request는 재시도하지 않고 실패, last_error에 송신 결함이 드러난다."""
    rids = []
    answers = iter([httpx.Response(503, json={"message": "busy"}),
                    httpx.Response(409, json={"result": "error", "code": "duplicate_request", "message": "같은 요청 ID"})])

    def handler(req: httpx.Request):
        rids.append(req.headers["X-IF-Request-Id"])
        return next(answers)

    ifclient.set_transport(httpx.MockTransport(handler))
    outbound("IF-T-01", path="/if/v1/x")
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0):
        with system.database.session() as s:
            _send_account(s)
            enqueue("IF-T-01", "K1", {"v": 1})
        assert dispatch_due().retry == 1
    with clock.freeze(t0 + timedelta(hours=1)):
        st = dispatch_due()
    assert st.failed == 1 and len(rids) == 2 and rids[0] != rids[1]
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("실패") and row.last_error.startswith("같은 요청 ID 재사용(송신 결함)")
    with clock.freeze(t0 + timedelta(hours=2)):
        assert dispatch_due().picked == 0  # 다시 보내지 않는다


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
    h = sign_headers(account, sk, body, method="POST", url="/if/v1/toy/results", request_id=rid, timestamp=ts)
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


# ---------------- 보류 재처리: 받았던 주소로 돌려보낸다 / 거절 사유 목록 ----------------

SEEN: list[tuple[str, dict, bool]] = []
HOLD_ON = {"on": True}


@if_endpoint("IF-T-03", "/toy/a/{pid}/events", key_of=lambda p: p.get("key") if p else None)
def _recv_a(req):
    if HOLD_ON["on"] and not req.reprocessing:
        return hold_inbound("보류A")
    SEEN.append(("A", dict(req.path_params), True))
    return InboundResult(processed=1)


@if_endpoint("IF-T-03", "/toy/b", key_of=lambda p: p.get("key") if p else None)
def _recv_b(req):
    if HOLD_ON["on"] and not req.reprocessing:
        return hold_inbound("보류B")
    SEEN.append(("B", dict(req.path_params), True))
    return InboundResult(processed=1)


@if_endpoint("IF-T-04", "/toy/reject")
def _recv_reject(req):
    from plant_common.errors import AppError

    if req.payload.get("plain"):
        raise AppError("그냥 거절", code="rejected")
    raise AppError("거절", code="rejected", details=[{"code": "NO_QTY", "count": 2, "message": "수량 없음"}])


def _post_to(c, sk, path, payload):
    body = json.dumps(payload).encode()
    return c.post(f"/if/v1{path}", content=body, headers=sign_headers("mes-to-toy", sk, body, method="POST", url=f"/if/v1{path}"))


def test_held_inbound_reprocessed_by_own_route_with_path_params(system):
    SEEN.clear()
    HOLD_ON["on"] = True
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-03")
    c = _app()
    assert _post_to(c, sk, "/toy/a/P-77/events", {"key": "KA"}).json()["held"] == 1
    assert _post_to(c, sk, "/toy/b", {"key": "KB"}).json()["held"] == 1
    with system.database.session() as s:
        routes = sorted(json.loads(r.hold_route)["p"] for r in s.scalars(select(toy.Outbox)))
        assert routes == ["/toy/a/{pid}/events", "/toy/b"]
    HOLD_ON["on"] = False
    try:
        with system.database.session() as s:
            assert release_hold("보류A") == 1 and release_hold("보류B") == 1
        assert dispatch_due().success == 2
    finally:
        HOLD_ON["on"] = True
    # 같은 번호(IF-T-03)여도 각자의 처리가 불렸고, 경로 변수가 전달됐다
    assert sorted((k, tuple(pp.items())) for k, pp, _ in SEEN) == [("A", (("pid", "P-77"),)), ("B", ())]


def test_held_inbound_without_hold_route_column_uses_by_if(system):
    SEEN.clear()
    HOLD_ON["on"] = True
    system.bindings["outbox"].names["hold_route"] = None  # 이 시스템에는 칸이 없다
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-03")
    c = _app()
    assert _post_to(c, sk, "/toy/b", {"key": "KB"}).json()["held"] == 1
    with system.database.session() as s:
        assert s.scalars(select(toy.Outbox)).one().hold_route is None
    HOLD_ON["on"] = False
    try:
        with system.database.session() as s:
            assert release_hold("보류B") == 1
        assert dispatch_due().success == 1
    finally:
        HOLD_ON["on"] = True
    # 예전처럼 인터페이스 번호의 처음 등록된 처리(A)가 불린다
    assert [(k, pp) for k, pp, _ in SEEN] == [("A", {})]


def test_held_inbound_stores_grade_as_this_systems_value(system):
    """보류 건의 등급: 본문에서 읽은 수준(정수)을 `grade_of_level`로 이 시스템이 저장하는 값으로 바꿔 넣는다.

    등급을 코드로 저장하는 시스템(PMS·MES·그룹웨어)은 정수를 그대로 넣으면 코드 칸에 맞지 않는다."""
    SEEN.clear()
    HOLD_ON["on"] = True
    system.grade_of_level = lambda n: n * 10  # 이 시스템의 저장 값(시험용)
    system.is_secret = lambda g: (g or 0) >= 3  # 수준(정수)도 저장 값도 받는다
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-03")
    c = _app()
    assert _post_to(c, sk, "/toy/b", {"key": "KG", "sec_grade": 2}).json()["held"] == 1
    assert _post_to(c, sk, "/toy/b", {"key": "KN"}).json()["held"] == 1
    with system.database.session() as s:
        got = {r.if_key: r.sec_grade for r in s.scalars(select(toy.Outbox))}
    assert got == {"KG": 20, "KN": None}  # 등급이 없는 본문은 비워 둔다(변환을 부르지 않는다)


def test_inbound_app_error_details_in_errors(system):
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-04")
    c = _app()
    r = _post_to(c, sk, "/toy/reject", {})
    assert r.status_code == 400 and r.json()["errors"] == [{"code": "NO_QTY", "count": 2, "message": "수량 없음"}]
    r2 = _post_to(c, sk, "/toy/reject", {"plain": True})
    assert r2.status_code == 400 and r2.json()["errors"] == ["그냥 거절"]


def test_retry_first_interval_in_seconds_when_env_key_is_given(system):
    """`env_keys`에 `if_retry_first_sec`을 주면(PMS) 첫 재시도 간격을 초 단위로 읽는다. 주지 않으면 위 시험처럼 분 단위다."""
    system.env_keys = {**system.env_keys, "if_retry_first_sec": "IF_RETRY_FIRST_SEC"}
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(503, json={"message": "busy"})))
    outbound("IF-T-01", path="/if/v1/x")
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0), system.database.session() as s:
        _send_account(s)
        s.add(toy.Config(config_key="IF_RETRY_FIRST_SEC", value_text="90"))
        enqueue("IF-T-01", "K1", {"v": 1})
    with clock.freeze(t0):
        assert dispatch_due().retry == 1
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.next_try_at == t0 + timedelta(seconds=90)  # 90초 × 2^0
        row.next_try_at = t0
    with clock.freeze(t0):
        assert dispatch_due().retry == 1
    with system.database.session() as s:
        assert s.scalars(select(toy.Outbox)).one().next_try_at == t0 + timedelta(seconds=180)  # 90초 × 2^1


def test_inbound_reject_log_does_not_lock_file_db(tmp_path):
    """거절 기록(`write_if_log(own_session=True)`)을 검사 세션이 열린 채로 쓰면 SQLite 파일 DB에서 잠긴다.

    검사 세션은 겹침 기간이 끝난 옛 키를 지우고(`sign_keys_for_verify`), 그 변경은 같은 요청 ID 조회의 autoflush로 DB에 나간다.
    그 뒤 따로 연 기록 세션이 쓰면 5초 기다린 뒤 `database is locked`가 났다. 기록은 검사 세션을 닫은 뒤 쓴다."""
    import time

    from plant_common import codes
    from plant_common.system import configure

    cfg = toy.make_system(f"sqlite:///{(tmp_path / 'toy.db').as_posix()}")
    configure(cfg)
    cfg.database.create_all(toy.Base)
    with cfg.database.session() as s:
        toy.seed_codes(s)
    codes.invalidate()
    try:
        with cfg.database.session() as s:
            sk = _recv_account(s)
        c = _app()
        rid = str(uuid.uuid4())
        assert _post(c, sk, {"key": "W1", "yyyymm": "202611"}, rid=rid).status_code == 200
        with cfg.database.session() as s:  # 겹침 기간이 끝난 옛 키가 남아 있다
            a = s.scalars(select(toy.Account).where(toy.Account.account_id == "mes-to-toy")).one()
            a.prev_key_enc, a.prev_valid_until = a.key_enc, clock.now() - timedelta(minutes=1)
        t0 = time.monotonic()
        r = _post(c, sk, {"key": "W1", "yyyymm": "202611"}, rid=rid)
        assert r.status_code == 409 and r.json()["code"] == "duplicate_request"
        assert time.monotonic() - t0 < 4
        with cfg.database.session() as s:
            assert [lg.http_status for lg in s.scalars(select(toy.IfLog).order_by(toy.IfLog.log_seq))] == [200, 409]
            a = s.scalars(select(toy.Account).where(toy.Account.account_id == "mes-to-toy")).one()
            assert a.prev_key_enc is None  # 옛 키 정리는 그대로 커밋된다
    finally:
        ifclient.set_transport(None)
        cfg.database.drop_all(toy.Base)
        cfg.database.dispose()


def test_write_if_log_later_survives_rollback_and_does_not_lock_file_db(tmp_path):
    """`write_if_log_later`: 주 세션이 이미 DB에 쓴 채여도(파일 DB) 트랜잭션이 끝난 뒤 따로 쓰므로 잠기지 않고, 되돌려져도 기록은 남는다.
    SAVEPOINT가 끝날 때는 쓰지 않는다. 여러 건을 모아도 순서대로 쓴다."""
    import time

    from plant_common import codes
    from plant_common.integration.iflog import write_if_log_later
    from plant_common.system import configure

    cfg = toy.make_system(f"sqlite:///{(tmp_path / 'toy.db').as_posix()}")
    configure(cfg)
    cfg.database.create_all(toy.Base)
    with cfg.database.session() as s:
        toy.seed_codes(s)
    codes.invalidate()

    def logs():
        with cfg.database.session() as s:
            return [(lg.if_key, lg.http_status) for lg in s.scalars(select(toy.IfLog).order_by(toy.IfLog.log_seq))]

    def log(s, key, status):
        write_if_log_later(s, direction_cd=code("1202", "보냄"), if_no="IF-T-01", if_key=key, http_status=status,
                           started_at=clock.now_ms())

    try:
        t0 = time.monotonic()
        try:
            with cfg.database.session() as s:  # 앞 처리가 쓴 것이 DB에 나간 채로 다음 호출의 기록을 모은다
                s.add(toy.Account(peer_system_cd=code("1201", "ERP"), direction_cd=code("1202", "보냄"), account_id="a1",
                                  base_url="http://peer", allowed_if="IF-T-01", use_yn=True))
                s.flush()
                log(s, "K1", 200)
                with s.begin_nested():
                    log(s, "K2", 409)
                assert logs() == []  # SAVEPOINT가 끝나도 아직 쓰지 않는다(바깥 트랜잭션이 쓰기 잠금을 쥐고 있다)
                raise RuntimeError("되돌림")
        except RuntimeError:
            pass
        assert logs() == [("K1", 200), ("K2", 409)]  # 업무는 되돌려졌어도 기록은 남는다
        with cfg.database.session() as s:
            assert s.scalars(select(toy.Account).where(toy.Account.account_id == "a1")).first() is None
            log(s, "K3", 200)
        assert logs()[-1] == ("K3", 200) and len(logs()) == 3  # 커밋 뒤에도 쓴다(한 번만)
        assert time.monotonic() - t0 < 4
    finally:
        cfg.database.drop_all(toy.Base)
        cfg.database.dispose()
