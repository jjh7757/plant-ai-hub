"""서명 v2 헤더, 중복 ID(허브 건너뜀), 재시도, 업무 거절, 요약, 한 주기."""

import json
from datetime import timedelta

import httpx
import pytest
from plant_common.integration import signing
from plant_common.integration.client import IfClient, set_transport

from plantcollect import summary
from plantcollect.checks import mail as mailmod
from plantcollect.model import SRC_SERVER, CheckResult
from plantcollect.runner import Hooks, run_cycle
from plantcollect.sender import ALERTS_PATH, KeyMissing, load_client, send_pending, store_key
from plantcollect.state import State
from plantcollect.tracker import apply

from .conftest import at

RAW_KEY = "k" * 43


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    set_transport(None)


def bad_result(cid="svc:erp"):
    return CheckResult(check_id=cid, source=SRC_SERVER, category="서비스", level="상", title="ERP 응답 없음", ok_title="ERP 응답",
                       asset="erp")


def client(handler):
    set_transport(httpx.MockTransport(handler))
    return IfClient(base_url="http://hub.test", account_id="ops-to-hub", sign_key=signing.derive_sign_key(RAW_KEY))


def test_서명_v2_헤더와_본문(cfg, state):
    apply(state, [bad_result()], at(0))
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"result": "ok", "processed": 1})

    rep = send_pending(cfg, state, client(handler))
    assert rep.sent == 1 and state.pending == []
    req = seen[0]
    assert req.method == "POST" and req.url.path == ALERTS_PATH
    assert req.headers["X-IF-Account"] == "ops-to-hub"
    # 받는 쪽(허브)과 같은 규칙으로 검증된다
    signing.verify(dict(req.headers), req.content, [signing.derive_sign_key(RAW_KEY)], method="POST", path=ALERTS_PATH, query=b"")
    with pytest.raises(signing.SignatureError):
        signing.verify(dict(req.headers), req.content + b" ", [signing.derive_sign_key(RAW_KEY)], method="POST", path=ALERTS_PATH, query=b"")
    body = json.loads(req.content)
    assert body["source"] == "서버점검" and body["severity"] == "상" and body["sample"] is False


def test_시도마다_새_요청_ID(cfg, state):
    apply(state, [bad_result("svc:erp"), bad_result("svc:pms")], at(0))
    ids = []

    def handler(req):
        ids.append(req.headers["X-IF-Request-Id"])
        return httpx.Response(200, json={"result": "ok"})

    send_pending(cfg, state, client(handler))
    assert len(ids) == 2 and len(set(ids)) == 2


def test_허브가_건너뛰었다고_하면_지운다(cfg, state):
    apply(state, [bad_result()], at(0))
    rep = send_pending(cfg, state, client(lambda r: httpx.Response(200, json={"result": "ok", "skipped": 1})))
    assert (rep.sent, rep.skipped) == (0, 1) and state.pending == []


def test_5xx나_연결_오류는_남기고_멈춘다_같은_사건_ID로_다시(cfg, state):
    apply(state, [bad_result("svc:erp"), bad_result("svc:pms")], at(0))
    ev_ids = [e["source_event_id"] for e in state.pending]
    rep = send_pending(cfg, state, client(lambda r: httpx.Response(503)))
    assert rep.retry_later and len(state.pending) == 2
    got = []
    send_pending(cfg, state, client(lambda r: got.append(json.loads(r.content)["source_event_id"]) or httpx.Response(200, json={})))
    assert got == ev_ids and state.pending == []


def test_업무_거절_4xx는_dead로_옮기고_다음으로(cfg, state):
    apply(state, [bad_result("svc:erp"), bad_result("svc:pms")], at(0))
    codes = iter([422, 200])
    rep = send_pending(cfg, state, client(lambda r: httpx.Response(next(codes), json={"code": "invalid"})))
    assert rep.dead == 1 and rep.sent == 1 and state.pending == [] and len(state.dead) == 1


def test_409_중복_요청_ID는_송신_결함으로_적는다(cfg, state):
    apply(state, [bad_result()], at(0))
    send_pending(cfg, state, client(lambda r: httpx.Response(409, json={"code": "duplicate_request"})))
    assert "같은 요청 ID 재사용" in state.dead[0]["reason"]


def test_키는_암호화해_저장하고_원문은_없다(cfg):
    msg = store_key(cfg, RAW_KEY, "http://hub.test")
    text = cfg.key_path.read_text(encoding="utf-8")
    assert RAW_KEY not in text and RAW_KEY not in msg and "kkkk" in msg  # 끝 4자리만
    c = load_client(cfg)
    assert c.sign_key == signing.derive_sign_key(RAW_KEY) and c.base_url == "http://hub.test"
    cfg.enc_key = "다른-키"
    with pytest.raises(ValueError):
        load_client(cfg)


def test_키가_없으면_안내한다(cfg, state):
    with pytest.raises(KeyMissing):
        load_client(cfg)
    apply(state, [bad_result()], at(0))
    rep = run_cycle(cfg, state, now=at(0), only=set(), force=True)
    assert rep.send is None and any("인증키가 없습니다" in n for n in rep.notes) and len(state.pending) == 1


def hooks(results, mailstats=None):
    return Hooks(services=lambda c: results, disk=lambda c: [], sql=lambda c: [],
                 mail=lambda c, s, u: (mailstats[0], mailstats[1]) if mailstats else ([], None),
                 client=client(lambda r: httpx.Response(200, json={"result": "ok", "processed": 1})))


def test_한_주기_바뀔_때만_보낸다(cfg, state):
    sent = []
    h = hooks([bad_result()])
    h.client = client(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200, json={}))
    run_cycle(cfg, state, now=at(0), force=True, hooks=h)
    run_cycle(cfg, state, now=at(5), force=True, hooks=h)
    run_cycle(cfg, state, now=at(10), force=True, hooks=h)
    assert len(sent) == 1 and sent[0]["title"] == "ERP 응답 없음"


def test_주기가_안_됐으면_점검하지_않는다(cfg, state):
    calls = []
    h = hooks([])
    h.services = lambda c: calls.append(1) or []
    run_cycle(cfg, state, now=at(0), hooks=h)
    run_cycle(cfg, state, now=at(3), hooks=h)  # 5분 전
    run_cycle(cfg, state, now=at(5), hooks=h)
    assert len(calls) == 2


def test_요약은_07시_이후_하루_한_번(cfg, state):
    sent = []
    h = hooks([])
    h.client = client(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200, json={}))
    run_cycle(cfg, state, now=at(-30), force=True, hooks=h)  # 05:30
    assert sent == []
    run_cycle(cfg, state, now=at(60), force=True, hooks=h)  # 07:00
    run_cycle(cfg, state, now=at(120), force=True, hooks=h)
    assert [s["category"] for s in sent] == ["요약"] and sent[0]["source"] == "서버점검" and sent[0]["severity"] == "정보"
    run_cycle(cfg, state, now=at(60 + 24 * 60), force=True, hooks=h)  # 다음 날
    assert len(sent) == 2 and sent[0]["source_event_id"] != sent[1]["source_event_id"]


def test_요약_내용(cfg, state):
    cfg.mail_container = "x"
    ok = CheckResult(check_id="svc:erp", source=SRC_SERVER, category="서비스", level="정상", title="t", ok_title="ERP 응답", asset="erp")
    apply(state, [ok, bad_result("svc:pms")], at(0))
    state.data["mail_acc"].update(sent=10, bounced=2, deferred=1, since="2027-01-17T07:00:00")
    evs = summary.build(state, at(60))
    srv, ml = evs
    assert srv["metrics"]["services_up"] == 1 and srv["metrics"]["services_total"] == 2 and srv["metrics"]["levels"]["상"] == 1
    assert ml["source"] == "메일중계" and ml["metrics"]["bounce_rate_pct"] == 16.7 and ml["source_event_id"] == "summary|2027-01-18"


def test_메일_창은_읽었을_때만_앞으로(cfg, state):
    cfg.mail_container = "x"
    ok = [CheckResult(check_id="mail:bounce", source="메일중계", category="메일 반송", level="정상", title="t", ok_title="o")]
    h = hooks([], (ok, mailmod.MailStats(sent=3)))
    run_cycle(cfg, state, now=at(0), only={"mail"}, force=True, hooks=h, send=False)
    assert state.data["mail_cursor"] == "2027-01-18T06:00:00" and state.data["mail_acc"]["sent"] == 3
    h2 = hooks([], ([CheckResult(check_id="mail:read", source="메일중계", category="x", level="중", failed=True, title="t",
                                 ok_title="o", fail_threshold=2)], None))
    run_cycle(cfg, state, now=at(15), only={"mail"}, force=True, hooks=h2, send=False)
    assert state.data["mail_cursor"] == "2027-01-18T06:00:00" and state.data["mail_acc"]["sent"] == 3  # 못 읽은 창은 안 옮김


def test_시연_날짜는_사건과_요약에만_메일_창은_실제_시계(cfg, state):
    """`PLANTCOLLECT_DEMO_TODAY`: 사건 시각·요약 날짜만 시연 날로 옮기고, 메일 중계 읽기 창은 실제 시각(중계 기록이 실제 시각)."""
    from datetime import date

    from plantcollect.config import Config

    assert Config.from_env({"PLANTCOLLECT_DEMO_TODAY": "2027-01-19"}).demo_today == date(2027, 1, 19)
    assert Config.from_env({}).demo_today is None
    cfg.mail_container = "x"
    cfg.demo_today = date(2027, 1, 19)
    windows = []
    sent = []
    h = hooks([bad_result()])
    h.mail = lambda c, s, u: windows.append((s, u)) or ([], mailmod.MailStats(sent=4))
    h.client = client(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200, json={}))
    run_cycle(cfg, state, now=at(90), force=True, summary_now=True, hooks=h)  # 실제 2027-01-18 07:30
    assert windows[0][1] == at(90) and state.data["mail_cursor"] == "2027-01-18T07:30:00"  # 창은 실제 시계
    ev = [s for s in sent if s["category"] == "서비스"][0]
    assert ev["occurred_at"] == "2027-01-19T07:30:00"
    summ = {s["source"]: s for s in sent if s["category"] == "요약"}
    assert summ["서버점검"]["title"] == "서버 점검 요약 2027-01-19" and summ["서버점검"]["source_event_id"] == "summary|2027-01-19"
    assert summ["메일중계"]["detail"].startswith("2027-01-19T07:15:00 이후 보냄 4")
