"""01 7.13 연동 송신 장치: 대기열, 이벤트 순번, 순서 송신, 재시도, 결과 리스너, 뒤 순번 취소, 바로 보내기."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.integration.signing import SignatureError, derive_sign_key, verify

from gw.modules.ifm import keys
from gw.modules.ifm.models import IfAccount, IfKeyState, IfLog, IfOutbox
from gw.modules.ifm.outbound import attempt
from gw.modules.ifm.services import (
    dispatch_due, if_cancel_rest, if_dispatch_soon, if_enqueue, if_next_seq, if_result_listener, if_seq_ok,
)
from gw.modules.sy.models import SyDataChangeLog

from tests.ifhelp import ERP_KEY, ERP_URL
from tests.ifhelp import peer_erp as _peer_erp

T0 = datetime(2026, 12, 9, 9, 0, 0)


def peer_erp(app, handler=None, **kw):
    """ERP 키를 넣는 시각도 T0으로 고정한다. 실제 오늘에 넣으면 키의 유효 시작일이 T0보다 뒤가 되어, 고정 시각으로 보내는 요청이 '유효하지 않은 키'로 막힌다."""
    with clock.freeze(T0):
        return _peer_erp(app, handler, **kw)


def _enq(db, key="DOC1", payload=None, *, at=None, **kw):
    with clock.freeze(at or clock.now()), db():
        return if_enqueue("IF-GW-03", key, payload or {"event_kind": "상신"}, "ap_doc", 1, **kw)


def _rows(db, key="DOC1"):
    with db() as s:
        return [(r.outbox_seq, r.seq_no, code_name(r.state), r.try_count, r.wait_prev_yn, r.next_try_at, r.last_error)
                for r in s.scalars(select(IfOutbox).where(IfOutbox.if_key == key).order_by(IfOutbox.outbox_seq))]


def test_enqueue_assigns_event_serl_and_keeps_old(app, db):  # 7.13 통지 순번·대기열 넣기: 문서마다 1부터, 같은 키의 옛 건을 취소하지 않는다
    for i in range(3):
        _enq(db, payload={"event_kind": f"e{i}"})
    _enq(db, key="DOC2")
    with db() as s:
        rows = s.scalars(select(IfOutbox).where(IfOutbox.if_key == "DOC1").order_by(IfOutbox.outbox_seq)).all()
        assert [r.seq_no for r in rows] == [1, 2, 3] and {code_name(r.state) for r in rows} == {"대기"}
        assert [json.loads(r.payload)["event_serl"] for r in rows] == [1, 2, 3]
        assert (rows[0].method, rows[0].path) == ("POST", "/if/v1/gw/approval-events")
        assert rows[0].direction and code_name(rows[0].direction) == "보냄" and rows[0].src_table == "ap_doc"
        st = s.get(IfKeyState, ("IF-GW-03", "DOC2"))
        assert st.last_sent_seq == 1  # 문서마다 따로
    assert _rows(db)[0][4] is False and _rows(db)[1][4] is True  # 앞 순번이 끝나지 않았으면 wait_prev_yn


def test_next_seq_reserved_before_enqueue(app, db):  # 9.1: 04가 순번을 먼저 받아 본문에 넣었으면 그 순번을 쓴다
    with db() as s:
        n = if_next_seq("IF-GW-03", "DOC1")
        oid = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신", "event_serl": n})
        assert n == 1 and s.get(IfOutbox, oid).seq_no == 1
        assert if_next_seq("IF-GW-03", "DOC1") == 2  # 순번을 건너뛰거나 되풀이하지 않는다


def test_seq_not_reused_after_cancel(app, db):  # 7.13: 취소된 건의 순번은 다시 쓰지 않는다
    _enq(db)
    _enq(db)
    with db() as s:
        assert if_cancel_rest("IF-GW-03", "DOC1", 2, "시험") == 1
    _enq(db)
    assert [r[1] for r in _rows(db)] == [1, 2, 3] and _rows(db)[1][2] == "취소"


def test_unknown_if_no_raises(app, db):
    with db():
        with pytest.raises(LookupError):
            if_enqueue("IF-GW-99", "K", {})


def test_seq_ok_filters_reply_seq(app, db):  # 7.13 통지 순번: IF-GW-04 회신 순번을 이미 반영한 것보다 큰 것만 통과
    with db():
        assert if_seq_ok("IF-GW-04", "DOC1", 1) is True
        assert if_seq_ok("IF-GW-04", "DOC1", 1) is False  # 같은 순번
        assert if_seq_ok("IF-GW-04", "DOC1", 3) is True
        assert if_seq_ok("IF-GW-04", "DOC1", 2) is False  # 더 작은 것
        assert if_seq_ok("IF-GW-04", "DOC2", 1) is True  # 문서마다
    with db() as s:
        st = s.get(IfKeyState, ("IF-GW-04", "DOC1"))
        assert st.last_recv_seq == 3 and st.last_recv_changed_at is not None


def test_seq_ok_rolls_back_with_caller(app, db):  # 받는 처리가 실패해 롤백되면 순번도 되돌아간다
    with pytest.raises(RuntimeError):
        with db():
            assert if_seq_ok("IF-GW-04", "DOC9", 5)
            raise RuntimeError("받는 처리 실패")
    with db():
        assert if_seq_ok("IF-GW-04", "DOC9", 5) is True


def test_dispatch_sends_signed_request(app, db):  # 7.13 서명·송신 주소: if.erp_base_url + 경로, 계정 gw-to-erp의 서명
    sent = peer_erp(app)
    oid = _enq(db, payload={"event_kind": "상신", "appr_doc_id": "DOC1"})
    st = dispatch_due()
    assert (st.picked, st.success) == (1, 1)
    req = sent[0]
    assert str(req.url) == f"{ERP_URL}/if/v1/gw/approval-events" and req.method == "POST"
    assert req.headers["X-IF-Account"] == "gw-to-erp"
    body = json.loads(req.content)
    assert body["event_serl"] == 1 and body["event_kind"] == "상신"
    target = dict(method=req.method, path=req.url.path, query=req.url.query)  # 서명 v2: 메서드·경로·쿼리
    verify(dict(req.headers), req.content, [derive_sign_key(ERP_KEY)], **target)  # ERP가 같은 키에서 만든 서명 키로 검증된다
    with pytest.raises(SignatureError):
        verify(dict(req.headers), req.content, [derive_sign_key("another-key-0123456789")], **target)
    with pytest.raises(SignatureError):  # 다른 주소로 옮기면 통하지 않는다
        verify(dict(req.headers), req.content, [derive_sign_key(ERP_KEY)], method="POST", path="/if/v1/gw/approval-results")
    with db() as s:
        r = s.get(IfOutbox, oid)
        assert code_name(r.state) == "성공" and r.try_count == 1 and r.done_at and r.last_error is None
        lg, = s.scalars(select(IfLog))
        assert (code_name(lg.agent_result), code_name(lg.gw_result), lg.http_status) == ("성공", "성공", 200)
        assert code_name(lg.call_kind) == "대기열" and lg.outbox_seq == oid and lg.account_id == "gw-to-erp"
        assert s.get(IfKeyState, ("IF-GW-03", "DOC1")).last_sent_ok_seq == 1


def test_success_warnings_in_agent_detail(app, db):  # 7.13 결과 해석: 2xx의 warnings는 agent_detail에
    peer_erp(app, body={"result": "ok", "warnings": ["출고 없는 투입"]})
    _enq(db)
    dispatch_due()
    with db() as s:
        lg, = s.scalars(select(IfLog))
        assert code_name(lg.agent_result) == "경고" and "출고 없는 투입" in lg.agent_detail


def test_order_blocks_later_until_earlier_succeeds(app, db):  # 4.6·7.13 송신 순서: 앞 순번이 성공하기 전에는 뒤 순번을 보내지 않는다
    calls = []

    def handler(req):
        calls.append(json.loads(req.content)["event_serl"])
        return httpx.Response(503 if len(calls) == 1 else 200, json={"result": "ok"})

    peer_erp(app, handler)
    _enq(db, at=T0)
    _enq(db, at=T0)
    with clock.freeze(T0):
        dispatch_due()
    assert calls == [1]  # 1번이 5xx면 2번은 보내지 않는다
    r = _rows(db)
    assert (r[0][2], r[1][2], r[1][4]) == ("대기", "대기", True)
    with clock.freeze(T0 + timedelta(seconds=30)):
        assert dispatch_due().picked == 0
    with clock.freeze(T0 + timedelta(minutes=1)):
        st = dispatch_due()
    assert calls == [1, 1, 2] and st.success == 2  # 1번이 성공하면 같은 실행에서 2번도 나간다
    assert [x[2] for x in _rows(db)] == ["성공", "성공"] and _rows(db)[1][4] is False


def test_earlier_business_reject_blocks_later_and_notifies(app, db, notified):  # 7.13: 앞이 4xx로 실패하면 뒤는 보내지 않고 IF-FAILED(시스템·결재관리자)
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(409, json={"code": "conflict", "message": "다른 회차가 결재중"})

    peer_erp(app, handler)
    _enq(db)
    _enq(db)
    _enq(db)
    dispatch_due()
    assert len(calls) == 1
    assert [x[2] for x in _rows(db)] == ["실패", "대기", "대기"]
    failed = [c for rule, c in notified if rule == "IF-FAILED"]
    assert len(failed) == 1 and failed[0]["waiting_later"] == 2 and failed[0]["receivers"] == ["SYSADMIN", "APPRADMIN"]
    dispatch_due()
    assert len(calls) == 1  # 다음 송신에도 뒤 건은 기다린다


def test_retry_intervals_1_2_4_8_16_32_then_fail(app, db, notified):  # 7.13 결과 해석: 5xx는 1·2·4·8·16·32분 간격으로 6회까지, 그 뒤 실패 + IF-FAILED
    peer_erp(app, status=503, body={"message": "busy"})
    _enq(db, at=T0)
    t = T0
    waits = []
    for n in range(1, 8):
        with clock.freeze(t):
            st = dispatch_due()
        row = _rows(db)[0]
        assert st.picked == 1
        if row[2] == "대기":
            waits.append(int((row[5] - t).total_seconds() // 60))
            t = row[5]
        else:
            break
    assert waits == [1, 2, 4, 8, 16, 32]
    row = _rows(db)[0]
    assert row[2] == "실패" and row[3] == 7 and "503" in row[6]
    assert [rule for rule, _ in notified if rule == "IF-FAILED"] == ["IF-FAILED"]


def test_4xx_fails_immediately_without_retry(app, db):  # 7.13: 4xx는 업무 거절이라 재시도하지 않고 바로 실패
    peer_erp(app, status=422, body={"code": "invalid", "message": "PM 없음"})
    _enq(db)
    st = dispatch_due()
    assert (st.failed, st.retry) == (1, 0)
    row = _rows(db)[0]
    assert row[2] == "실패" and row[3] == 1 and "PM 없음" in row[6]
    with db() as s:
        lg, = s.scalars(select(IfLog))
        assert code_name(lg.agent_result) == "실패" and code_name(lg.gw_result) == "실패" and lg.http_status == 422


def test_timeout_and_connection_error_retry(app, db):  # 7.13: 시간 초과·연결 오류도 재시도
    def handler(req):
        raise httpx.ConnectTimeout("시간 초과")

    peer_erp(app, handler)
    _enq(db, at=T0)
    with clock.freeze(T0):
        assert dispatch_due().retry == 1
    row = _rows(db)[0]
    assert row[2] == "대기" and row[3] == 1 and row[5] == T0 + timedelta(minutes=1) and "ConnectTimeout" in row[6]
    with db() as s:
        lg, = s.scalars(select(IfLog))
        assert lg.http_status is None and code_name(lg.agent_result) == "실패" and code_name(lg.gw_result) == "경고"


def test_retry_settings_from_env(app, db):  # 3.4: if.retry_max·if.retry_first_min을 따른다
    from gw.modules.sy.services import env_set

    peer_erp(app, status=500)
    with db():
        env_set("if.retry_max", "1")
        env_set("if.retry_first_min", "3")
    _enq(db, at=T0)
    with clock.freeze(T0):
        dispatch_due()
    assert _rows(db)[0][5] == T0 + timedelta(minutes=3)
    with clock.freeze(T0 + timedelta(minutes=3)):
        dispatch_due()
    assert _rows(db)[0][2] == "실패"


def test_result_listener_called_per_attempt(app, db):  # 7.13 송신 결과 알림: 시도마다 (outbox_seq, if_key, seq_no, outcome, http_status, 요약)
    got = []

    @if_result_listener("IF-GW-03")
    def on_sent(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary):
        got.append((outbox_seq, if_key, seq_no, outcome, http_status, resp_summary))

    responses = iter([httpx.Response(503, json={"message": "busy"}), httpx.Response(200, json={"result": "ok"}),
                      httpx.Response(409, json={"code": "conflict", "message": "만료"})])
    peer_erp(app, lambda req: next(responses))
    oid = _enq(db, at=T0)
    with clock.freeze(T0):
        dispatch_due()
    with clock.freeze(T0 + timedelta(minutes=1)):
        dispatch_due()
    oid2 = _enq(db, key="DOC2", at=T0 + timedelta(minutes=2))
    with clock.freeze(T0 + timedelta(minutes=2)):
        dispatch_due()
    assert [(g[0], g[2], g[3], g[4]) for g in got] == [(oid, 1, "재시도", 503), (oid, 1, "성공", 200), (oid2, 1, "실패", 409)]
    assert got[2][5] and "만료" in got[2][5] and got[2][1] == "DOC2"


def test_result_listener_error_does_not_change_result(app, db):  # 7.13: 리스너가 실패해도 송신 결과는 그대로, 오류는 실행 기록에
    @if_result_listener("IF-GW-03")
    def boom(*a):
        raise RuntimeError("리스너 오류")

    peer_erp(app)
    _enq(db)
    st = dispatch_due()
    assert st.success == 1 and len(st.listener_errors) == 1 and "리스너 오류" in st.listener_errors[0]
    assert _rows(db)[0][2] == "성공"


def test_listener_can_cancel_rest_like_04(app, db):  # 4.6·G9: ERP가 상신을 409로 거절하면 리스너가 if_cancel_rest로 뒤 순번을 취소
    @if_result_listener("IF-GW-03")
    def on_sent(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary):
        if outcome == "실패" and http_status == 409:
            if_cancel_rest("IF-GW-03", if_key, seq_no + 1, "ERP 상신 거절")

    peer_erp(app, status=409, body={"message": "만료"})
    _enq(db)
    _enq(db)
    _enq(db)
    dispatch_due()
    assert [x[2] for x in _rows(db)] == ["실패", "취소", "취소"]
    assert _rows(db)[1][6] == "ERP 상신 거절"


def test_cancel_rest_scope_log_and_return(app, db):  # 7.13 뒤 순번 취소: from_seq 이상의 대기·보류만, 변경 기록 `연동재처리`
    for _ in range(4):
        _enq(db)
    with db() as s:
        rows = s.scalars(select(IfOutbox).order_by(IfOutbox.outbox_seq)).all()
        rows[3].state = "1514005"  # 보류
        rows[0].state = "1514003"  # 성공: 이미 나간 건은 건드리지 않는다
    with db():
        assert if_cancel_rest("IF-GW-03", "DOC1", 2, "ERP 상신 거절") == 3
        assert if_cancel_rest("IF-GW-03", "DOC1", 2, "다시") == 0
    assert [x[2] for x in _rows(db)] == ["성공", "취소", "취소", "취소"]
    with db() as s:
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "if_outbox")).all()
        assert len(logs) == 3 and {lg.work_kind for lg in logs} == {"연동재처리"}
        assert "ERP 상신 거절" in logs[0].changes
        assert if_cancel_rest("IF-GW-03", "NONE", 1, "x") == 0


def test_dispatch_soon_after_commit_only(app, db):  # 7.13 바로 보내기: 커밋 뒤 그 건 하나를 바로 한 번. 롤백이면 보내지 않는다
    sent = peer_erp(app)
    with db():
        oid = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신"})
        if_dispatch_soon(oid)
        assert sent == []  # 아직 커밋 전
    assert len(sent) == 1 and _rows(db)[0][2] == "성공"
    with pytest.raises(RuntimeError):
        with db():
            oid = if_enqueue("IF-GW-03", "DOC2", {"event_kind": "상신"})
            if_dispatch_soon(oid)
            raise RuntimeError("롤백")
    assert len(sent) == 1
    with db() as s:
        lg, = s.scalars(select(IfLog))
        assert lg.job_run_seq is None  # 예약 실행에 속하지 않는 즉시 송신(01-20의 `즉시` 행)


def test_dispatch_soon_respects_order_and_retry(app, db):  # 앞 순번 대기 규칙은 그대로, 실패하면 대기열(재시도 간격)로
    sent = peer_erp(app, status=503)
    with clock.freeze(T0), db():
        a = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신"})
        b = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "승인"})
        if_dispatch_soon(b)
    assert sent == []  # 2번은 1번이 끝나기 전에는 나가지 않는다
    with clock.freeze(T0), db():
        if_dispatch_soon(a)
    assert len(sent) == 1 and _rows(db)[0][2:4] == ("대기", 1) and _rows(db)[0][5] == T0 + timedelta(minutes=1)


def test_revoked_or_missing_send_key_fails_without_call(app, db, notified):  # 7.14 폐기: 보내는 건은 실패로 멈춘다
    sent = peer_erp(app)
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        keys.revoke_key(s, a, by_user=None, reason="시험")
    _enq(db)
    st = dispatch_due()
    assert st.failed == 1 and sent == []
    row = _rows(db)[0]
    assert row[2] == "실패" and "인증키" in row[6]
    assert [r for r, _ in notified if r == "IF-FAILED"]


def test_missing_erp_url_fails(app, db):
    from gw.modules.sy.services import env_set

    peer_erp(app)
    with db():
        env_set("if.erp_base_url", "")
    _enq(db)
    dispatch_due()
    assert "연동 주소" in _rows(db)[0][6]


def test_stuck_processing_returns_to_wait(app, db):  # 처리중으로 멈춘 건은 다음 송신 때 대기로
    sent = peer_erp(app)
    oid = _enq(db)
    with db() as s:
        r = s.get(IfOutbox, oid)
        r.state, r.last_try_at = "1514002", clock.now() - timedelta(minutes=30)
    assert dispatch_due().success == 1 and len(sent) == 1


def test_manual_resend_resets_and_sends(app, db):  # 5.21 [재발송]: 실패 → 대기, 시도횟수 0
    from gw.modules.ifm.outbound import resend_item

    peer_erp(app, status=422, body={"message": "x"})
    oid = _enq(db)
    dispatch_due()
    assert _rows(db)[0][2] == "실패"
    peer_erp(app, status=200)
    with db() as s:
        resend_item(s, s.get(IfOutbox, oid))
    assert _rows(db)[0][2:4] == ("대기", 0)
    assert dispatch_due().success == 1


def test_attempt_skips_non_waiting(app, db):
    peer_erp(app)
    oid = _enq(db)
    assert attempt(oid) == "성공" and attempt(oid) is None and attempt(99999) is None


def test_job_dispatch_records_run(app, db):  # 4.7 `IF.OUTBOX.DISPATCH`: 실행 기록에 Agent·GW 결과, 송신 기록은 그 실행에 이어진다
    from plant_common.jobs import run_task_now
    from gw.modules.sy.models import SyJobRun

    peer_erp(app, lambda req: httpx.Response(200, json={"result": "ok"}))
    oid = _enq(db)
    run_seq = run_task_now("IF.OUTBOX.DISPATCH")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.agent_result) == "성공" and code_name(run.gw_result) == "성공" and run.processed_count == 1
        assert "성공 1" in run.agent_detail
        lg, = s.scalars(select(IfLog))
        assert lg.job_run_seq == run_seq and s.get(IfOutbox, oid).job_run_seq is None


def test_job_dispatch_failed_marks_run(app, db):
    from plant_common.jobs import run_task_now
    from gw.modules.sy.models import SyJobRun

    peer_erp(app, status=422, body={"message": "x"})
    _enq(db)
    run_seq = run_task_now("IF.OUTBOX.DISPATCH")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.agent_result) == "실패" and code_name(run.gw_result) == "실패" and run.error_count == 1
