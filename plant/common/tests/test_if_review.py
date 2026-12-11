"""ERP 01 검토 지적(연동 수신·송신 공용, 예약 작업): 등급 미리 읽기, 예외 원문, 보류 재처리 계정,
송신 건 단위 예외, 예약 작업 잠금, 인증 전 정보, 본문 크기, 서명 헤더, 겹침 지난 옛 키."""

import json
import uuid
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from plant_common import clock, codes
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import AppError, Conflict
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.inbound import InboundResult, hold_inbound, if_endpoint
from plant_common.integration.outbox import dispatch_due, enqueue, outbound, release_hold
from plant_common.integration.signing import SignatureError, derive_sign_key, sign_headers, verify
from plant_common.jobs import JobResult, job, run_due, run_job
from plant_common.system import configure

from . import toy
from .test_outbox_inbound import _app, _post_to, _recv_account, _send_account

ST = lambda n: code("1203", n)  # noqa: E731


def _key(p):
    return p.get("key") if isinstance(p, dict) else None


# ---------------- 2번: 등급을 처리에 들어가기 전에 읽는다 ----------------

@if_endpoint("IF-T-05", "/toy/graded", key_of=_key)
def _recv_graded(req):
    p = req.payload
    if p.get("hold"):
        return hold_inbound("등급보류")
    if p.get("bad"):
        raise AppError("거절됨", code="rejected")
    if p.get("boom"):
        raise RuntimeError("INSERT INTO t (v) VALUES ('TOPSECRET-VALUE')")
    if p.get("raise_grade"):
        return InboundResult(processed=1, sec_grade=4)
    return InboundResult(processed=1)


def _graded_post(system, payload):
    if "graded_sk" not in system.extra:
        with system.database.session() as s:
            system.extra["graded_sk"] = _recv_account(s, allowed="IF-T-05")
    return _post_to(_app(), system.extra["graded_sk"], "/toy/graded", payload)


def _last_log(system):
    with system.database.session() as s:
        return s.scalars(select(toy.IfLog).order_by(toy.IfLog.log_seq.desc())).first()


def test_held_secret_body_is_summarized_in_log_and_outbox_grade(system):  # 2번 보류 경로
    r = _graded_post(system, {"key": "G1", "sec_grade": 3, "hold": True, "memo": "TOPSECRET-MEMO"})
    assert r.status_code == 200 and r.json()["held"] == 1
    lg = _last_log(system)
    assert "TOPSECRET-MEMO" not in (lg.body or "") and lg.body_is_summary
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.sec_grade == 3  # 보류 건의 [본문보기]가 요약만 보이도록 등급이 같이 저장된다


def test_grade_in_rows_counts_even_on_apperror_and_exception(system):  # 2번 거절·오류 경로
    r = _graded_post(system, {"key": "G2", "bad": True, "rows": [{"sec_grade": 1}, {"sec_grade": 4, "v": "TOPSECRET-ROW"}]})
    assert r.status_code == 400
    lg = _last_log(system)
    assert "TOPSECRET-ROW" not in (lg.body or "") and lg.body_is_summary
    r = _graded_post(system, {"key": "G3", "boom": True, "sec_grade": 3, "memo": "TOPSECRET-MEMO"})
    assert r.status_code == 500
    lg = _last_log(system)
    assert "TOPSECRET-MEMO" not in (lg.body or "") and lg.body_is_summary


def test_unreadable_grade_is_treated_as_secret(system):  # 2번 "알 수 없음 = 대외비 이상"
    r = _graded_post(system, {"key": "G4", "bad": True, "sec_grade": "높음", "memo": "TOPSECRET-MEMO"})
    assert r.status_code == 400
    lg = _last_log(system)
    assert "TOPSECRET-MEMO" not in (lg.body or "") and lg.body_is_summary


def test_result_grade_higher_than_payload_wins_and_ungraded_body_stays(system):
    assert _graded_post(system, {"key": "G5", "memo": "PLAIN-MEMO", "sec_grade": 1}).status_code == 200
    lg = _last_log(system)
    assert "PLAIN-MEMO" in lg.body and not lg.body_is_summary  # 등급이 낮으면 지금처럼 전문
    assert _graded_post(system, {"key": "G6", "memo": "SECRET-BY-RESULT", "raise_grade": True}).status_code == 200
    lg = _last_log(system)
    assert "SECRET-BY-RESULT" not in lg.body and lg.body_is_summary  # 처리 결과가 더 높은 등급을 주면 그것


# ---------------- 3번: 예외 원문은 기록에 남기지 않는다 ----------------

def test_exception_text_not_in_if_log_and_engine_hides_parameters(system, caplog):
    r = _graded_post(system, {"key": "G7", "boom": True})
    assert r.status_code == 500
    lg = _last_log(system)
    assert "TOPSECRET-VALUE" not in (lg.pms_detail or "") and "RuntimeError" in lg.pms_detail
    assert system.database.engine.hide_parameters is True


@job("TOY.BOOM2")
def _boom2(ctx):
    raise RuntimeError("INSERT 값=주민번호990101")


def test_job_failure_detail_has_no_exception_text(system):
    with system.database.session() as s:
        j = toy.Job(job_name="폭발", task_name="TOY.BOOM2", job_kind_cd=code("1204", "간격"), interval_min=1, use_yn=True)
        s.add(j)
        s.flush()
        seq = j.job_seq
    run_seq = run_job(seq, manual_by=1)
    with system.database.session() as s:
        r = s.get(toy.JobRun, run_seq)
        assert "990101" not in r.pms_detail and "RuntimeError" in r.pms_detail


# ---------------- 4번: 보류 재처리는 처음 보낸 계정을 다시 본다 ----------------

SEEN_ACCT: list[tuple] = []
HOLD2 = {"on": True}


@if_endpoint("IF-T-07", "/toy/acct", key_of=_key)
def _recv_acct(req):
    if HOLD2["on"] and not req.reprocessing:
        return hold_inbound("계정보류")
    c = ctxmod.current()
    SEEN_ACCT.append((req.account_id, req.reprocessing, c.actor_kind, c.actor_label))
    return InboundResult(processed=1)


def _hold_one(system, allowed="IF-T-07"):
    SEEN_ACCT.clear()
    HOLD2["on"] = True
    with system.database.session() as s:
        sk = _recv_account(s, allowed=allowed)
    assert _post_to(_app(), sk, "/toy/acct", {"key": "A1"}).json()["held"] == 1
    with system.database.session() as s:
        assert s.scalars(select(toy.Outbox)).one().hold_account == "mes-to-toy"
    HOLD2["on"] = False


def test_reprocess_uses_original_account_as_actor(system):
    _hold_one(system)
    try:
        with system.database.session() as s:
            assert release_hold("계정보류") == 1
        assert dispatch_due().success == 1
    finally:
        HOLD2["on"] = True
    assert SEEN_ACCT == [("mes-to-toy", True, "if", "연동:mes-to-toy(재처리)")]


@pytest.mark.parametrize("how", ["stopped", "interface_removed"])
def test_reprocess_fails_when_account_no_longer_usable(system, how):
    _hold_one(system)
    try:
        with system.database.session() as s:
            a = accounts.find_account(s, "mes-to-toy")
            if how == "stopped":
                a.use_yn = False
            else:
                a.allowed_if = "IF-T-99"
            release_hold("계정보류")
        st = dispatch_due()
        assert st.failed == 1 and st.success == 0
    finally:
        HOLD2["on"] = True
    assert SEEN_ACCT == []  # 반영하지 않았다
    with system.database.session() as s:
        row = s.scalars(select(toy.Outbox)).one()
        assert row.state_cd == ST("실패") and "계정 사용 불가" in row.last_error


# ---------------- 5번: 송신 건 하나의 예외가 나머지를 멈추지 않는다 ----------------

def test_one_bad_row_does_not_stop_the_rest(system):
    sent = []
    ifclient.set_transport(httpx.MockTransport(lambda r: (sent.append(r.url.path), httpx.Response(200, json={}))[1]))

    def bad_path(p):
        raise ValueError("SELECT * FROM secret WHERE k='TOPSECRET-PATH'")

    outbound("IF-T-06", path=bad_path)
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s, allowed="IF-T-01,IF-T-06")
        enqueue("IF-T-06", "BAD", {"v": 1})
        enqueue("IF-T-01", "OK", {"v": 2})
    st = dispatch_due()
    assert st.success == 1 and st.failed == 1 and sent == ["/if/v1/x"]
    with system.database.session() as s:
        bad = s.scalars(select(toy.Outbox).where(toy.Outbox.if_key == "BAD")).one()
        assert bad.state_cd == ST("실패") and bad.try_count == 1
        assert "TOPSECRET-PATH" not in bad.last_error and "ValueError" in bad.last_error
        assert all("TOPSECRET-PATH" not in (g.peer_detail or "") for g in s.scalars(select(toy.IfLog)))


def test_undecryptable_key_does_not_stop_the_rest(system):
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        a = _send_account(s)
        a.key_enc = b"not-a-valid-ciphertext"
        enqueue("IF-T-01", "K1", {"v": 1})
        enqueue("IF-T-01", "K2", {"v": 2})
    st = dispatch_due()
    assert st.failed == 2 and st.picked == 2  # 둘 다 멈추지 않고 각자 실패로 닫혔다
    with system.database.session() as s:
        assert {r.state_cd for r in s.scalars(select(toy.Outbox))} == {ST("실패")}


# ---------------- 6번: 송신은 처리중을 먼저 커밋하고, 멈춘 처리중은 되살린다 ----------------

@pytest.fixture()
def filesys(tmp_path):
    cfg = toy.make_system(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    configure(cfg)
    cfg.database.create_all(toy.Base)
    with cfg.database.session() as s:
        toy.seed_codes(s)
    codes.invalidate()
    yield cfg
    ifclient.set_transport(None)
    cfg.database.dispose()


def test_claim_is_committed_before_sending(filesys):
    seen = []

    def handler(req):
        with filesys.database.new_session() as other:  # 다른 연결: 커밋된 것만 보인다
            seen.append(other.scalars(select(toy.Outbox.state_cd)).one())
        return httpx.Response(200, json={})

    ifclient.set_transport(httpx.MockTransport(handler))
    outbound("IF-T-01", path="/if/v1/x")
    with filesys.database.session() as s:
        _send_account(s)
        enqueue("IF-T-01", "K1", {"v": 1})
    assert dispatch_due().success == 1
    assert seen == [ST("처리중")]


def test_second_runner_cannot_pick_same_row(system):
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    outbound("IF-T-01", path="/if/v1/x")
    with system.database.session() as s:
        _send_account(s)
        row = enqueue("IF-T-01", "K1", {"v": 1})
        row.state_cd = ST("처리중")  # 다른 실행이 이미 가져갔다
        row.last_try_at = clock.now()
    assert dispatch_due().picked == 0


def test_stale_processing_row_is_revived_and_sent(system):
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    sent = []
    ifclient.set_transport(httpx.MockTransport(lambda r: (sent.append(1), httpx.Response(200, json={}))[1]))
    outbound("IF-T-01", path="/if/v1/x")
    with clock.freeze(t0), system.database.session() as s:
        _send_account(s)
        row = enqueue("IF-T-01", "K1", {"v": 1})
        row.state_cd = ST("처리중")
        row.last_try_at = t0
    with clock.freeze(t0 + timedelta(minutes=5)):
        assert dispatch_due().picked == 0 and sent == []  # 아직 도는 중일 수 있다
    with clock.freeze(t0 + timedelta(hours=1)):
        st = dispatch_due()
    assert st.success == 1 and sent == [1]
    with system.database.session() as s:
        assert s.scalars(select(toy.Outbox)).one().state_cd == ST("성공")


# ---------------- 6번: 예약 작업 잠금 ----------------

HANDLER_CALLS = []


@job("TOY.LOCKED")
def _locked(ctx):
    HANDLER_CALLS.append(1)
    return JobResult(processed=1)


@job("TOY.TAKEOVER")
def _takeover(ctx):
    # 오래 도는 사이 잠금이 풀리고 다른 실행이 새로 잠갔다고 가정
    ctx.session.execute(update(toy.Job).where(toy.Job.job_seq == ctx.job_seq).values(
        locked_until=datetime(2099, 1, 1)))
    return JobResult(processed=1)


def _job(system, task, **kw):
    with system.database.session() as s:
        j = toy.Job(job_name=task, task_name=task, job_kind_cd=code("1204", "간격"), interval_min=1, use_yn=True, **kw)
        s.add(j)
        s.flush()
        return j.job_seq


def test_run_job_refuses_when_locked_and_keeps_other_lock(system):
    HANDLER_CALLS.clear()
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0):
        seq = _job(system, "TOY.LOCKED", locked_until=t0 + timedelta(minutes=10),
                   next_run_at=t0 - timedelta(minutes=1))
        with pytest.raises(Conflict):
            run_job(seq, manual_by=1)  # 수동 실행이 예약 실행과 겹치지 않는다
        assert run_due() == [] and HANDLER_CALLS == []
    with system.database.session() as s:
        assert s.get(toy.Job, seq).locked_until == t0 + timedelta(minutes=10)
        assert s.scalars(select(toy.JobRun)).all() == []


def test_run_job_takes_lock_and_releases_only_its_own(system):
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0):
        a = _job(system, "TOY.LOCKED")
        b = _job(system, "TOY.TAKEOVER")
        run_job(a, manual_by=1)
        run_job(b, manual_by=1)
    with system.database.session() as s:
        assert s.get(toy.Job, a).locked_until is None
        assert s.get(toy.Job, b).locked_until == datetime(2099, 1, 1)  # 남이 건 잠금은 건드리지 않는다


def test_expired_lock_can_be_retaken(system):
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0):
        seq = _job(system, "TOY.LOCKED", locked_until=t0 - timedelta(minutes=1))
        run_job(seq, manual_by=1)
    with system.database.session() as s:
        assert s.get(toy.Job, seq).locked_until is None


# ---------------- 9번(하): 인증 전 정보, 본문 크기, 서명 헤더, 옛 키 ----------------

def test_bad_signature_is_401_even_when_interface_not_allowed(system):
    with system.database.session() as s:
        _recv_account(s, allowed="IF-T-99")
    c = _app()
    body = json.dumps({"key": "X"}).encode()
    wrong = sign_headers("mes-to-toy", derive_sign_key("wrong-key-000000000000"), body, method="POST", url="/if/v1/toy/results")
    r = c.post("/if/v1/toy/results", content=body, headers=wrong)
    ghost = sign_headers("nobody", derive_sign_key("wrong-key-000000000000"), body, method="POST", url="/if/v1/toy/results")
    r2 = c.post("/if/v1/toy/results", content=body, headers=ghost)
    assert r.status_code == 401 and r2.status_code == 401
    assert r.json() == r2.json()  # 계정이 있는지 알 수 없다
    assert "IF-T" not in r.text


def test_oversized_body_is_413(system):
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-05")
    c = _app()
    big = json.dumps({"key": "BIG", "memo": "x" * 1_100_000}).encode()
    h = sign_headers("mes-to-toy", sk, big, method="POST", url="/if/v1/toy/graded")
    assert c.post("/if/v1/toy/graded", content=big, headers=h).status_code == 413
    # Content-Length 없이 조각으로 보내도 읽다가 끊는다
    h2 = sign_headers("mes-to-toy", sk, big, method="POST", url="/if/v1/toy/graded")
    r = c.post("/if/v1/toy/graded", content=(big[i:i + 65536] for i in range(0, len(big), 65536)), headers=h2)
    assert r.status_code == 413
    assert _last_log(system).http_status == 413
    # 보통 크기는 받는다
    small = {"key": "SMALL"}
    assert _post_to(c, sk, "/toy/graded", small).status_code == 200


def test_body_limit_is_configurable_by_env(system):
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-05")
        s.add(toy.Config(config_key="if_max_body_bytes", value_text="100"))
    assert _post_to(_app(), sk, "/toy/graded", {"key": "K", "memo": "y" * 200}).status_code == 413


def test_non_ascii_signature_is_signature_error_not_typeerror():
    now = clock.epoch_seconds()
    h = {"X-IF-Timestamp": str(now), "X-IF-Request-Id": str(uuid.uuid4()), "X-IF-Signature": "서명é"}
    with pytest.raises(SignatureError):
        verify(h, b"{}", [b"k" * 32], method="POST", path="/if/v1/toy/graded")


def test_non_ascii_signature_header_over_http_is_401_and_logged(system):
    with system.database.session() as s:
        _recv_account(s, allowed="IF-T-05")
    c = _app()
    h = {"X-IF-Account": "mes-to-toy", "X-IF-Request-Id": str(uuid.uuid4()),
         "X-IF-Timestamp": str(clock.epoch_seconds()), "X-IF-Signature": "é".encode("latin-1")}
    r = c.post("/if/v1/toy/graded", content=b"{}", headers=h)
    assert r.status_code == 401
    assert _last_log(system).http_status == 401


def test_expired_previous_key_ciphertext_is_cleared_on_verify(system):
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0), system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-05")
        a = accounts.find_account(s, "mes-to-toy")
        accounts.issue_key(a, overlap_min=10)  # 옛 키를 10분 겹쳐 둔다
        assert a.prev_key_enc
    with clock.freeze(t0 + timedelta(minutes=30)):
        body = json.dumps({"key": "K"}).encode()
        c = _app()
        c.post("/if/v1/toy/graded", content=body,
               headers=sign_headers("mes-to-toy", derive_sign_key("wrong-key-000000000000"), body, method="POST",
                                  url="/if/v1/toy/graded"))
    with system.database.session() as s:
        assert accounts.find_account(s, "mes-to-toy").prev_key_enc is None


# ---------------- 서명 v2: 메서드·경로·쿼리가 서명에 든다 (2026-12-11) ----------------

@if_endpoint("IF-T-05", "/toy/files/{fid}", method="GET")
def _recv_file(req):
    return {"fid": req.path_params["fid"], "q": req.query}


def test_signed_get_path_query_and_method_cannot_be_changed(system):
    with system.database.session() as s:
        sk = _recv_account(s, allowed="IF-T-05")
    c = _app()

    def h(url, method="GET"):
        return sign_headers("mes-to-toy", sk, b"", method=method, url=url)

    ok = c.get("/if/v1/toy/files/A-1?v=1", headers=h("/if/v1/toy/files/A-1?v=1"))
    assert ok.status_code == 200 and ok.json()["fid"] == "A-1"
    # 경로를 바꾸면(같은 계정에 허용된 다른 파일) 401
    r = c.get("/if/v1/toy/files/B-2?v=1", headers=h("/if/v1/toy/files/A-1?v=1"))
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."
    # 쿼리를 바꾸거나 더하면 401
    assert c.get("/if/v1/toy/files/A-1?v=2", headers=h("/if/v1/toy/files/A-1?v=1")).status_code == 401
    assert c.get("/if/v1/toy/files/A-1?v=1&w=1", headers=h("/if/v1/toy/files/A-1?v=1")).status_code == 401
    # 메서드를 바꾸면 401 (POST로 서명한 것을 GET으로)
    assert c.get("/if/v1/toy/files/A-1?v=1", headers=h("/if/v1/toy/files/A-1?v=1", "POST")).status_code == 401
    # 본문이 있는 POST도: 같은 계정이 허용된 다른 주소로 옮기면 401
    body = json.dumps({"key": "MV"}).encode()
    moved = sign_headers("mes-to-toy", sk, body, method="POST", url="/if/v1/toy/graded")
    assert c.post("/if/v1/toy/graded?x=1", content=body, headers=moved).status_code == 401
    # 퍼센트 인코딩한 경로와 순서가 다른 쿼리도 같은 정규형이면 통한다
    r = c.get("/if/v1/toy/files/%EA%B0%80%20A?b=2&a=1", headers=h("/if/v1/toy/files/가 A?a=1&b=2"))
    assert r.status_code == 200 and r.json()["fid"] == "가 A"
