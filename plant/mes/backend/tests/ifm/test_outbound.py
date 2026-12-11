"""보내는 쪽 연동 장치 — MES 01 4.7절 [보냄] 그림, 7.13절 표(대기열 넣기·통지 순번·송신 순서·서명·결과 해석),
7.14절(실행이 쌓은 송신의 job_run_seq), 9.3절(ERP 주소).

ERP는 `erp_mock`(가짜 transport)으로 흉내 낸다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration.signing import derive_sign_key, verify

from mes.core import if_enqueue, if_next_seq
from mes.modules.ifm import services as ifs
from mes.modules.ifm.models import IfAccount, IfKeyState, IfLog, IfOutbox
from mes.modules.sy.job_services import run_task_now
from mes.modules.sy.models import SyEnv, SyJob, SyJobRun

SEND_KEY = "test-send-key-0123456789abcdef"  # conftest erp_mock이 보냄 계정에 넣는 키


def _ob(db, seq) -> IfOutbox:
    with db() as s:
        return s.get(IfOutbox, seq)


def _st(db, cd) -> str:
    with db():
        return ifs.state_name(cd)


@pytest.fixture()
def failed_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(ifs, "notify_if_failed", lambda row, reason, session=None: calls.append((row.if_no, reason)))
    return calls


# ---------------------------------------------------------------- 대기열 넣기·통지 순번 (7.13절)


def test_enqueue_seq_and_cancel_old(db):  # 7.13 대기열 넣기·통지 순번: 순번을 매겨 seq_no에, 옛 건은 취소
    with db():
        a = if_enqueue("IF-MES-03", "WR202701180001", {"result_no": "WR202701180001", "qty": 1}, "pp_result", 11, "사내")
        b = if_enqueue("IF-MES-03", "WR202701180001", {"result_no": "WR202701180001", "qty": 2}, "pp_result", 11, "사내")
        c = if_enqueue("IF-MES-03", "WR202701180002", {"result_no": "WR202701180002"}, "pp_result", 12)
    oa, ob, oc = _ob(db, a), _ob(db, b), _ob(db, c)
    assert (oa.seq_no, ob.seq_no, oc.seq_no) == (1, 2, 1)
    assert json.loads(ob.payload)["seq_no"] == 2 and json.loads(ob.payload)["qty"] == 2
    assert _st(db, oa.state) == "취소" and oa.last_error == "같은 연동 키의 새 건으로 대체"
    assert _st(db, ob.state) == "대기" and _st(db, ob.direction) == "보냄"
    assert ob.method == "POST" and ob.path == "/if/v1/erp/mes/work-results"
    assert ob.src_table == "pp_result" and ob.src_seq == 11
    with db() as s:
        assert _st(db, ob.sec_grade) == "사내"
        assert s.get(IfKeyState, ("IF-MES-03", "WR202701180001")).last_sent_seq == 2


def test_canceled_seq_not_reused_and_fail_hold_canceled(db):  # 7.13: 취소된 건의 순번은 다시 쓰지 않는다
    with db() as s:
        a = if_enqueue("IF-MES-07", "QI-2027-00001", {"x": 1}, path="inspections")
        s.get(IfOutbox, a).state = ifs.state_cd("실패")
        b = if_enqueue("IF-MES-07", "QI-2027-00001", {"x": 2}, path="inspections")
        s.get(IfOutbox, b).state = ifs.state_cd("보류")
        c = if_enqueue("IF-MES-07", "QI-2027-00001", {"x": 3}, path="inspections")
        ok = if_enqueue("IF-MES-07", "NCR-2027-0001", {"y": 1}, path="ncrs")
        s.get(IfOutbox, ok).state = ifs.state_cd("성공")
        if_enqueue("IF-MES-07", "NCR-2027-0001", {"y": 2}, path="ncrs")
    assert [_st(db, _ob(db, x).state) for x in (a, b, c)] == ["취소", "취소", "대기"]
    assert _ob(db, c).seq_no == 3 and _st(db, _ob(db, ok).state) == "성공"  # 성공 건은 그대로


def test_labor_has_no_own_seq_and_branch_paths(db):  # IF-MES-04는 자기 순번이 없다, 05·07은 주소 둘
    with db():
        n = if_next_seq("IF-MES-03", "WR1")  # 03이 자기 행에 남길 순번을 먼저 받는다
        lab = if_enqueue("IF-MES-04", "WR1|E1", {"result_no": "WR1", "result_seq_no": n}, "pp_result", 1)
        m = if_enqueue("IF-MES-05", "MI202701180001", {"tag": 1}, path="material-ids")
        p = if_enqueue("IF-MES-05", "WR1", {"r": 1}, path="/if/v1/erp/mes/prod-in-targets")
        r = if_enqueue("IF-MES-03", "WR1", {"result_no": "WR1"}, seq_no=n)
        with pytest.raises(ValueError):
            if_enqueue("IF-MES-05", "WR2", {"r": 1})  # 갈래를 고르지 않음
        with pytest.raises(LookupError):
            if_enqueue("IF-MES-99", "X", {})
    assert _ob(db, lab).seq_no is None and "seq_no" not in json.loads(_ob(db, lab).payload)
    assert _ob(db, m).path.endswith("/material-ids") and _ob(db, p).path.endswith("/prod-in-targets")
    assert _ob(db, m).seq_no == 1 and _ob(db, r).seq_no == n == 1


# ---------------------------------------------------------------- 송신 순서·서명 (7.13절)


def test_dispatch_order_and_signature(db, erp_mock):  # 7.13 송신 순서 IF-MES-03 → 04 → 06 → 05 → 07, 서명 헤더
    seen = erp_mock()
    with db():
        if_enqueue("IF-MES-07", "QI-1", {"n": 7}, path="inspections")
        if_enqueue("IF-MES-05", "MI-1", {"n": 5}, path="material-ids")
        if_enqueue("IF-MES-06", "WR1|M1|L1", {"n": 6})
        if_enqueue("IF-MES-04", "WR1|E1", {"n": 4})
        if_enqueue("IF-MES-03", "WR1", {"n": 3})
    st = ifs.dispatch_due()
    assert st.success == 5 and st.failed == 0
    assert [r.url.path.rsplit("/", 1)[-1] for r in seen] == [
        "work-results", "labor", "material-inputs", "material-ids", "inspections"]
    req = seen[0]
    assert str(req.url).startswith("http://127.0.0.1:8100/if/v1/erp/mes/")
    assert req.headers["X-IF-Account"] == "mes-to-erp"
    # 서명 v2 = HMAC(서명 키, ts\nid\n메서드\n경로\n쿼리\n본문)
    verify(dict(req.headers), req.content, [derive_sign_key(SEND_KEY)], method=req.method, path=req.url.path,
           query=req.url.query)
    assert json.loads(req.content)["seq_no"] == 1
    assert req.extensions["timeout"]["read"] == 30  # 시간 초과 30초
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-03")).one()
        assert ifs.state_name(lg.direction) == "보냄" and lg.http_status == 200 and lg.processed_count == 1
        assert ifs.state_name(lg.agent_result) == "성공" and ifs.state_name(lg.mes_result) == "성공"
        assert lg.account_id == "mes-to-erp" and lg.request_id == req.headers["X-IF-Request-Id"]


# ---------------------------------------------------------------- 결과 해석 (7.13절)


def test_2xx_warnings_recorded(db, erp_mock):  # 2xx 성공, warnings[]는 agent_detail·warn_detail에
    erp_mock(lambda r: httpx.Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0,
                                                 "errors": [], "warnings": ["출고 없는 투입"]}))
    with db():
        seq = if_enqueue("IF-MES-06", "WR1|M1|L1", {"n": 1})
    ifs.dispatch_due()
    assert _st(db, _ob(db, seq).state) == "성공"
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.outbox_seq == seq)).one()
        assert ifs.state_name(lg.agent_result) == "경고" and "출고 없는 투입" in lg.agent_detail
        assert lg.warn_detail == "출고 없는 투입"


def test_2xx_partial_errors_are_warning(db, erp_mock):  # 연동-요청 10번: 2xx의 errors[]는 경고로 남긴다
    erp_mock(lambda r: httpx.Response(200, json={"result": "partial", "processed": 1, "skipped": 0, "held": 0,
                                                 "errors": [{"key": "A", "code": "x", "message": "틀림"}],
                                                 "warnings": []}))
    with db():
        seq = if_enqueue("IF-MES-03", "WR9", {"n": 1})
    ifs.dispatch_due()
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.outbox_seq == seq)).one()
        assert ifs.state_name(lg.agent_result) == "경고" and "틀림" in lg.warn_detail and lg.error_count == 1


def test_4xx_fails_without_retry(db, erp_mock, failed_calls):  # 4xx는 업무 거절: 재시도 없이 실패 + IF-FAILED
    erp_mock(lambda r: httpx.Response(409, json={"result": "error", "code": "closed", "message": "마감"}))
    with db():
        seq = if_enqueue("IF-MES-03", "WR8", {"n": 1})
    ifs.dispatch_due()
    o = _ob(db, seq)
    assert _st(db, o.state) == "실패" and o.try_count == 1 and "409" in o.last_error
    assert failed_calls and failed_calls[0][0] == "IF-MES-03" and "업무 거절" in failed_calls[0][1]
    assert ifs.dispatch_due().picked == 0  # 다시 보내지 않는다


def test_5xx_retry_backoff_six_times(db, erp_mock, failed_calls):  # 5xx: 1분 × 2^(n−1) 간격, 6회째 실패
    seen = erp_mock(lambda r: httpx.Response(503, json={"message": "점검"}))
    t0 = datetime(2027, 1, 18, 9, 0, 0)
    with clock.freeze(t0), db():
        seq = if_enqueue("IF-MES-03", "WR7", {"n": 1})
    t = t0
    gaps = []
    for n in range(1, 7):
        with clock.freeze(t):
            ifs.dispatch_due()
        o = _ob(db, seq)
        assert o.try_count == n
        if n < 6:
            assert _st(db, o.state) == "대기"
            gaps.append(int((o.next_try_at - t).total_seconds() // 60))
            with clock.freeze(t + timedelta(seconds=30)):  # 시각 전에는 보내지 않는다
                assert ifs.dispatch_due().picked == 0
            t = o.next_try_at
    assert gaps == [1, 2, 4, 8, 16]
    assert _st(db, _ob(db, seq).state) == "실패" and len(seen) == 6
    assert failed_calls and "재시도 끝" in failed_calls[0][1]


def test_timeout_is_retryable(db, erp_mock):  # 시간 초과·연결 오류도 간격 재시도
    def boom(r):
        raise httpx.ReadTimeout("느림", request=r)

    erp_mock(boom)
    with db():
        seq = if_enqueue("IF-MES-03", "WR6", {"n": 1})
    ifs.dispatch_due()
    o = _ob(db, seq)
    assert _st(db, o.state) == "대기" and o.try_count == 1 and "ReadTimeout" in o.last_error
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.outbox_seq == seq)).one()
        assert lg.http_status is None and ifs.state_name(lg.agent_result) == "실패"


def test_base_url_fallback_and_missing(db, erp_mock, failed_calls):  # 계정의 상대 주소가 비면 if.erp_base_url
    seen = erp_mock()
    with db() as s:
        s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one().base_url = None
        s.scalars(select(SyEnv).where(SyEnv.env_key == "if.erp_base_url")).one().env_value = "http://erp.test:9999"
        a = if_enqueue("IF-MES-03", "WR5", {"n": 1})
    ifs.dispatch_due()
    assert str(seen[0].url).startswith("http://erp.test:9999/if/v1/erp/mes/work-results")
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "if.erp_base_url")).one().env_value = ""
        b = if_enqueue("IF-MES-03", "WR4", {"n": 1})
    ifs.dispatch_due()
    assert _st(db, _ob(db, a).state) == "성공" and _st(db, _ob(db, b).state) == "실패"
    assert "ERP 연동 주소" in _ob(db, b).last_error and failed_calls


def test_send_account_not_allowed(db, erp_mock, failed_calls):  # 보냄 계정의 허용 인터페이스 밖이면 보내지 않는다
    seen = erp_mock()
    with db() as s:
        s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one().allowed_if = "IF-MES-04"
        seq = if_enqueue("IF-MES-03", "WR3", {"n": 1})
    ifs.dispatch_due()
    assert not seen and _st(db, _ob(db, seq).state) == "실패"


# ---------------------------------------------------------------- 예약 실행과 송신 (7.14절)


def test_dispatch_job_links_run(db, erp_mock):  # IF.OUTBOX.DISPATCH 실행 = sy_job_run 한 줄, if_log.job_run_seq
    erp_mock()
    with db():
        seq = if_enqueue("IF-MES-03", "WR2", {"n": 1})
    run_seq = run_task_now("IF.OUTBOX.DISPATCH")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.processed_count == 1 and ifs.state_name(run.agent_result) == "성공"
        assert ifs.state_name(run.mes_result) == "성공" and "성공 1" in run.agent_detail
        lg = s.scalars(select(IfLog).where(IfLog.outbox_seq == seq)).one()
        assert lg.job_run_seq == run_seq
        assert s.scalars(select(SyJob).where(SyJob.task_name == "IF.OUTBOX.DISPATCH")).one().last_run_seq == run_seq


def test_enqueue_inside_job_links_job_run_seq(db):  # 7.14: 그 실행이 만든 송신은 if_outbox.job_run_seq로 잇는다
    from mes.modules.sy.job_services import job
    from mes.modules.sy.seed.s160_jobs import add_job

    made = {}

    @job("T.IF.ENQUEUE")
    def _enq(ctx):
        made["seq"] = if_enqueue("IF-MES-03", "WR-JOB", {"n": 1})
        return None

    with db() as s:
        add_job(s, "시험 송신 적재", "T.IF.ENQUEUE", "매일", run_time=datetime(2027, 1, 1, 5, 0).time())
    run_seq = run_task_now("T.IF.ENQUEUE")
    assert _ob(db, made["seq"]).job_run_seq == run_seq


# ---------------------------------------------------------------- 실패 알림 IF-FAILED (7.12절)


def test_notify_if_failed_creates_items(db, make_user):  # SYSADMIN·PRODCTL 구성원에게 IF-FAILED, 같은 건은 한 번만
    from mes.modules.nt.models import NtItem, NtRule

    sa = make_user("tifsa", ["SYSADMIN"])
    pc = make_user("tifpc", ["PRODCTL"])
    with db() as s:
        o = IfOutbox(direction=ifs.dir_cd("보냄"), if_no="IF-MES-03", if_key="WR-F1", payload="{}",
                     state=ifs.state_cd("실패"), try_count=1)
        s.add(o)
        s.flush()
        ifs.notify_if_failed(o, "업무 거절: 400", session=s)
        ifs.notify_if_failed(o, "업무 거절: 400", session=s)  # 같은 dedup_key → 중복 없음
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-FAILED")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert {i.recipient_user_seq for i in items} >= {sa.user_seq, pc.user_seq}
        assert len(items) == len({i.recipient_user_seq for i in items})
        assert all("IF-MES-03" in i.message and "WR-F1" in i.message and "업무 거절" in i.message for i in items)


def test_notify_if_failed_never_raises(db, monkeypatch):  # 알림이 실패해도 송신 처리 흐름을 깨지 않는다
    from mes.modules.nt import services as nts

    def boom(*a, **k):
        raise RuntimeError("엔진 오류")

    monkeypatch.setattr(nts, "nt_put", boom)
    with db() as s:
        o = IfOutbox(direction=ifs.dir_cd("보냄"), if_no="IF-MES-03", if_key="WR-F2", payload="{}",
                     state=ifs.state_cd("실패"), try_count=1)
        s.add(o)
        s.flush()
        ifs.notify_if_failed(o, "x", session=s)
