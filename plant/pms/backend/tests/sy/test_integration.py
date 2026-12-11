"""연동 수신·송신이 PMS 바인딩으로 도는지(01 7.9·7.10절, 4.8절). 시험용 `@if_endpoint`·`outbound`를 이 파일에서 등록한다.

받는 쪽: ERP가 서명해 부르는 모양을 직접 만들어 넣는다. 보내는 쪽: `set_transport`로 ERP를 흉내 낸다.
"""

import json
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.inbound import InboundResult, hold_inbound, if_endpoint
from plant_common.integration.outbox import dispatch_due, enqueue, outbound, release_hold
from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.sy.models import IfAccount, IfLog, IfOutbox
from pms.modules.sy.services import set_config

HOLD = {"on": True}


@if_endpoint("IF-PMS-98", "/pms/test-echo")
def _echo(req):
    p = req.payload or {}
    if p.get("hold") and HOLD["on"]:
        return hold_inbound(f"프로젝트 없음 {p['key']}", p["key"])
    return InboundResult(processed=1, if_key=p.get("key"), sec_grade=p.get("grade"),
                         warnings=["부서코드 D310 없음"] if p.get("warn") else [])


SEEN: list[tuple] = []


@if_endpoint("IF-PMS-96", "/pms/test-acct")
def _acct_echo(req):
    """보류 재처리의 계정 재확인 시험: 처음엔 보류, 재처리 때 계정·행위자를 적는다."""
    from plant_common import context as ctxmod

    if not req.reprocessing:
        return hold_inbound("계정 시험 보류", (req.payload or {}).get("key"))
    c = ctxmod.current()
    SEEN.append((req.account_id, req.reprocessing, c.actor_kind, c.actor_label))
    return InboundResult(processed=1)


@if_endpoint("IF-PMS-97", "/pms/test-denied")
def _denied(req):
    return InboundResult(processed=1)


outbound("IF-PMS-98", path="/if/v1/erp/test-echo")


@pytest.fixture()
def keys(db):
    """받음 계정 `erp-to-pms`의 키를 발급하고(시험용 인터페이스 허용), 보냄 계정 `pms-to-erp`에 ERP가 발급한 키를 넣는다."""
    with db() as s:
        recv = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        recv.allowed_if += ",IF-PMS-98"
        raw = accounts.issue_key(recv)
        send = s.scalars(select(IfAccount).where(IfAccount.account_id == "pms-to-erp")).one()
        send.allowed_if += ",IF-PMS-98"
        accounts.input_key(send, "erp-issued-key-0123456789abcdef")
    HOLD["on"] = True
    return raw


def _post(client, raw, payload, *, path="/if/v1/pms/test-echo", request_id=None, account="erp-to-pms", timestamp=None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    h = sign_headers(account, derive_sign_key(raw), body, method="POST", url=path, request_id=request_id, timestamp=timestamp)
    return client.post(path, content=body, headers=h)


def _logs(db):
    """시험용 인터페이스(IF-PMS-98)의 기록만(시연 seed의 연동 기록은 거른다)."""
    with db() as s:
        return s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-98").order_by(IfLog.log_seq)).all()


# ---------------------------------------------------------------- 받음


def test_inbound_signed_request_is_logged_with_pms_columns(client, keys, db):
    r = _post(client, keys, {"key": "K1"})
    assert r.status_code == 200 and r.json()["processed"] == 1
    (lg,) = _logs(db)
    assert code_name(lg.direction_cd) == "받음" and lg.if_no == "IF-PMS-98" and lg.if_key == "K1"
    assert lg.account_id == "erp-to-pms" and lg.http_status == 200 and lg.created_at is not None
    # 상대 결과 = 서명·형식 검증, PMS 결과 = 받는 처리의 반영 결과(5.11절)
    assert code_name(lg.peer_result_cd) == "성공" and code_name(lg.pms_result_cd) == "성공"
    assert lg.warn_detail is None and lg.body_is_summary is False and "K1" in lg.body
    with db() as s:
        assert s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one().last_used_at is not None


def test_inbound_warning_is_pms_result_warning(client, keys, db):
    r = _post(client, keys, {"key": "K2", "warn": True})
    assert r.status_code == 200 and r.json()["warnings"] == ["부서코드 D310 없음"]
    (lg,) = _logs(db)
    assert code_name(lg.pms_result_cd) == "경고" and lg.warn_detail == "부서코드 D310 없음"


def test_inbound_bad_signature_is_401_and_logged_as_peer_failure(client, keys, db):
    r = _post(client, "wrong-key-0123456789abcdefghij", {"key": "K3"})
    assert r.status_code == 401
    (lg,) = _logs(db)
    assert code_name(lg.peer_result_cd) == "실패" and lg.pms_result_cd is None and lg.http_status == 401


def test_inbound_clock_skew_follows_config(client, keys, db):
    old = clock.epoch_seconds() - 400
    assert _post(client, keys, {"key": "K4"}, timestamp=old).status_code == 401  # 300초 초과
    with db() as s:
        set_config("01.if.clock_skew_sec", 900, session=s)
    assert _post(client, keys, {"key": "K4"}, timestamp=old).status_code == 200  # 설정값이 바뀌면 받아 준다


def test_inbound_duplicate_request_id_is_409(client, keys):
    rid = str(uuid.uuid4())
    assert _post(client, keys, {"key": "K5"}, request_id=rid).status_code == 200
    r = _post(client, keys, {"key": "K5"}, request_id=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"


def test_inbound_interface_outside_allowed_is_403(client, keys):
    assert _post(client, keys, {}, path="/if/v1/pms/test-denied").status_code == 403


def test_inbound_unknown_or_stopped_account_is_401(client, keys, db):
    assert _post(client, keys, {}, account="nobody").status_code == 401
    with db() as s:
        s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one().use_yn = False
    assert _post(client, keys, {"key": "K6"}).status_code == 401


def test_inbound_secret_grade_body_is_summary_only(client, keys, db):
    _post(client, keys, {"key": "S1", "memo": "극비 내용 XYZ", "grade": code("1008", "대외비")})
    _post(client, keys, {"key": "P1", "memo": "공개 내용 ABC", "grade": code("1008", "사내")})
    secret, plain = _logs(db)
    assert secret.body_is_summary is True and "XYZ" not in secret.body and "sha256" in json.loads(secret.body)
    assert plain.body_is_summary is False and "ABC" in plain.body


def test_inbound_hold_then_release_reprocesses(client, keys, db):
    r = _post(client, keys, {"key": "HRS-1", "hold": True})
    assert r.status_code == 200 and r.json()["held"] == 1
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one()
        assert code_name(row.direction_cd) == "받음" and code_name(row.state_cd) == "보류"
        assert row.hold_reason == "프로젝트 없음 HRS-1" and row.if_no == "IF-PMS-98" and row.if_key == "HRS-1"
        assert release_hold("프로젝트 없음 HRS-1", session=s) == 1
        assert code_name(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().state_cd) == "대기"
    HOLD["on"] = False
    assert dispatch_due().success == 1
    with db() as s:
        assert code_name(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().state_cd) == "성공"
    assert any(code_name(x.pms_result_cd) == "성공" and x.outbox_seq for x in _logs(db))


def _hold_acct(client, keys, db):
    SEEN.clear()
    with db() as s:
        recv = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        recv.allowed_if += ",IF-PMS-96"
    r = _post(client, keys, {"key": "AC-1"}, path="/if/v1/pms/test-acct")
    assert r.status_code == 200 and r.json()["held"] == 1
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-96")).one()
        assert row.hold_account == "erp-to-pms"  # 보류할 때 보낸 계정을 적는다
        assert release_hold("계정 시험 보류", session=s) == 1


def test_held_reprocess_records_original_account_as_actor(client, keys, db):
    _hold_acct(client, keys, db)
    assert dispatch_due().success == 1
    assert SEEN == [("erp-to-pms", True, "if", "연동:erp-to-pms(재처리)")]


def test_held_reprocess_fails_after_key_revoked(client, keys, db):
    """키를 폐기한 뒤 보류 건을 재처리하면 반영하지 않고 실패, 연동 기록에 남는다."""
    _hold_acct(client, keys, db)
    with db() as s:
        accounts.revoke_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())
    st = dispatch_due()
    assert st.failed == 1 and st.success == 0 and SEEN == []
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-96")).one()
        assert code_name(row.state_cd) == "실패" and "계정 사용 불가" in row.last_error
    with db() as s:
        logs = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-96").order_by(IfLog.log_seq)).all()
        assert code_name(logs[-1].pms_result_cd) == "실패" and "계정 사용 불가" in logs[-1].pms_detail


# ---------------------------------------------------------------- 보냄


def _send(db, handler, key="R1"):
    ifclient.set_transport(httpx.MockTransport(handler))
    with db() as s:
        enqueue("IF-PMS-98", key, {"report": 1}, src=("pj_project", 1), sec_grade=code("1008", "사내", session=s))
    return dispatch_due()


def test_outbound_success_signed_call_and_log(keys, db):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"result": "ok", "warnings": []})

    st = _send(db, handler)
    assert st.success == 1 and seen[0].url.path == "/if/v1/erp/test-echo"
    assert str(seen[0].url).startswith("http://127.0.0.1:8100")  # 보냄 계정 `pms-to-erp`의 상대 주소(ERP)
    assert seen[0].headers["X-IF-Account"] == "pms-to-erp" and seen[0].headers["X-IF-Signature"]
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one()
        assert code_name(row.state_cd) == "성공" and row.done_at is not None and code_name(row.direction_cd) == "보냄"
        assert row.src_table == "pj_project" and code_name(row.sec_grade_cd) == "사내"
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-98")).one()
        assert code_name(lg.direction_cd) == "보냄" and code_name(lg.peer_result_cd) == "성공" and lg.outbox_seq == row.outbox_seq


def test_outbound_retry_uses_seconds_setting(keys, db):
    """7.9절: 재시도 60초 × 2^(n−1). 설정 `01.if.retry_first_sec`은 초 단위다(공용은 분 단위 키를 읽는 것이 기본이라 초 경로를 더했다)."""
    t0 = clock.now()
    with clock.freeze(t0):
        st = _send(db, lambda r: httpx.Response(503, json={"message": "busy"}))
    assert st.retry == 1
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one()
        assert code_name(row.state_cd) == "대기" and row.try_count == 1 and row.next_try_at == t0 + timedelta(seconds=60)
        row.next_try_at = t0
    with clock.freeze(t0):
        assert dispatch_due().retry == 1
    with db() as s:
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().next_try_at == t0 + timedelta(seconds=120)  # 2배
        set_config("01.if.retry_first_sec", 30, session=s)
        s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().next_try_at = t0
    with clock.freeze(t0):
        dispatch_due()
    with db() as s:
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().next_try_at == t0 + timedelta(seconds=30 * 4)  # 세 번째: 30 × 2^2


def test_outbound_max_retries_then_failed(keys, db):
    t0 = clock.now()
    with db() as s:
        set_config("01.if.retry_max", 2, session=s)
    with clock.freeze(t0):
        _send(db, lambda r: httpx.Response(503, json={}))
    with db() as s:
        s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one().next_try_at = t0
    with clock.freeze(t0):
        assert dispatch_due().failed == 1
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one()
        assert code_name(row.state_cd) == "실패" and row.try_count == 2


def test_outbound_4xx_is_business_rejection_without_retry(keys, db):
    st = _send(db, lambda r: httpx.Response(422, json={"code": "invalid", "message": "없는 보고차수"}))
    assert st.failed == 1 and st.retry == 0
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-98")).one()
        assert code_name(row.state_cd) == "실패" and "없는 보고차수" in row.last_error and row.try_count == 1


def test_peer_system_is_erp_for_every_pms_interface():
    from pms.system import peer_of_if

    assert peer_of_if("IF-PMS-01") == "ERP" and peer_of_if("IF-PMS-10") == "ERP"
    with pytest.raises(ValueError):
        peer_of_if("IF-MES-01")
