"""브리핑 한 번(가짜 허브): 규칙 먼저, 모델은 상·중 항목 참조로만, 게이트웨이 실패면 규칙 요약만. 서버 `/run` 서명."""

import json
import time
import uuid
from datetime import datetime

import httpx
from fastapi.testclient import TestClient

from plant_common.integration.signing import signature, split_url

from ops_morning.config import Settings, load_rules
from ops_morning.hubclient import HubClient
from ops_morning.run import run
from ops_morning.server import create_app, derive_sign_key

RULES = load_rules()
NOW = "2027-01-19T07:30:00"


class FakeHub:
    def __init__(self, converse=None):
        self.calls: list[tuple[str, dict]] = []
        self.briefing: dict | None = None
        self.converse_resp = converse or (200, {"text": "1. 백업 확인 (RB1)", "route": {"sent": 2, "meta_only": 0, "excluded": 0},
                                                "provider": "stub", "model": "stub.deterministic-1"})

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else {}
        if path == "/agent/v1/token":
            return httpx.Response(200, json={"access_token": "tok"})
        assert req.headers["authorization"] == "Bearer tok"
        self.calls.append((path, body))
        if path == "/agent/v1/tools/hub.status":
            return httpx.Response(200, json={"items": [{"as_of": NOW, "ref": "RH", "llm_breaker": "닫힘", "llm_enabled": True,
                                                        "gateway_24h": {}, "last_verify": {"at": "2027-01-19T07:00:00", "result": "통과"},
                                                        "anchor_collected_count": 3}], "counts": {}})
        if path == "/agent/v1/tools/ops.summary":
            return httpx.Response(200, json={"items": [{"system": "erp", "section": "if_queue", "list": "items", "ref": "RQ1",
                                                        "state": "실패", "if_no": "IF-MES-01", "created_at": "2027-01-19T01:00:00"}],
                                             "counts": {"systems": {"erp": {"sections": {"if_queue": {"by_state": {"실패": 1}}}}},
                                                        "errors": {"pms": {"code": "connection_error"}}}})
        if path == "/agent/v1/tools/ops.backups":
            return httpx.Response(200, json={"items": [], "counts": {}})
        if path == "/agent/v1/tools/ops.alerts":
            return httpx.Response(200, json={"items": [], "counts": {}})
        if path == "/agent/v1/llm/converse":
            code, payload = self.converse_resp
            return httpx.Response(code, json=payload)
        if path == "/agent/v1/briefings":
            self.briefing = body
            return httpx.Response(200, json={"briefing_seq": 7, "send_result": "기록만"})
        return httpx.Response(404, json={"code": "not_found"})


def client(hub):
    return HubClient("http://hub", "ops_morning", "s", transport=httpx.MockTransport(hub))


def titles(sections):
    return [s["title"] for s in sections]


def test_model_used_with_only_high_mid_refs():
    hub = FakeHub()
    out = run(client(hub), RULES, "r1", datetime(2027, 1, 18))
    assert out.briefing_seq == 7 and out.model_used and out.counts["상"] >= 1
    conv = [b for p, b in hub.calls if p == "/agent/v1/llm/converse"][0]
    assert conv["purpose"] == "briefing.compose" and conv["run_id"] == "r1" and "RQ1" in conv["data_refs"]
    assert "messages" not in conv  # 에이전트가 모델에 쓰는 글은 없다. 문장틀과 자료 참조만
    sent = hub.briefing
    assert titles(sent["sections"])[0].startswith("[IT 운영 아침 점검] 2027-01-19 (화)")
    assert "[모델 의견] 먼저 볼 것" in titles(sent["sections"]) and sent["model_note"].startswith("stub/")
    assert any("조회 오류" == t for t in titles(sent["sections"]))  # pms 조회 오류가 구역으로 남는다
    assert "RQ1" in sent["refs"]
    # 숫자 표는 규칙이 만든 것
    tbl = [s for s in sent["sections"] if s["title"] == "시스템별 현황"][0]["table"]
    assert tbl["rows"][0][:2] == ["ERP", 1]
    # 허브 감사 한 줄은 통과여도 늘 보인다(02 7.2절, 실연동 점검 4.9 S6)
    srv = [s for s in sent["sections"] if s["title"] == "서버·백업"][0]
    assert "허브 감사: 무결성 검사 통과(01-19 07:00) · 앵커 수거 3개" in srv["lines"]


def test_gateway_failure_falls_back_to_rules_only():
    for resp in [(503, {"code": "llm_disabled", "message": "x", "fallback": True}),
                 (429, {"code": "quota_exceeded", "message": "x", "fallback": True}),
                 (503, {"code": "llm_unavailable", "message": "x", "fallback": True}),
                 (409, {"code": "scope_local_only", "message": "x", "fallback": True}),
                 (422, {"code": "leak_suspect", "message": "x"})]:
        hub = FakeHub(converse=resp)
        out = run(client(hub), RULES, "r1", datetime(2027, 1, 18))
        assert out.briefing_seq == 7 and not out.model_used
        assert "model_note" not in hub.briefing
        sec = [s for s in hub.briefing["sections"] if s["title"] == "[모델 의견]"][0]
        assert "모델 의견을 생략했습니다(" in sec["lines"][0]
        assert any(s["title"] == "상" and "IF-MES-01" in "".join(s["lines"]) for s in hub.briefing["sections"])  # 규칙 요약은 그대로


def test_local_model_tier_marks_section_title():
    """허브가 사내 모델로 보냈으면(AI 04 3.3절, tier 사내) 모델 구역 머리줄에 (사내 모델)을 붙인다."""
    hub = FakeHub(converse=(200, {"text": "1. 백업 확인 (RB1)", "route": {"sent": 1, "meta_only": 1, "excluded": 0},
                                  "provider": "local", "model": "kanana-2-3b-instruct-q8", "tier": "사내", "grade": 3,
                                  "full_text": 1}))
    run(client(hub), RULES, "r1", datetime(2027, 1, 18))
    assert "[모델 의견] 먼저 볼 것 (사내 모델)" in titles(hub.briefing["sections"])
    assert hub.briefing["model_note"].startswith("local/kanana-2-3b-instruct-q8")
    hub = FakeHub(converse=(200, {"text": "1. 백업 확인 (RB1)", "route": {}, "provider": "stub", "model": "m", "tier": "사외"}))
    run(client(hub), RULES, "r1", datetime(2027, 1, 18))
    assert "[모델 의견] 먼저 볼 것" in titles(hub.briefing["sections"])


def test_no_model_call_without_refs_or_when_disabled():
    hub = FakeHub()
    out = run(client(hub), RULES, "r2", datetime(2027, 1, 18), use_model=False)
    assert not out.model_used and not any(p.endswith("converse") for p, _ in hub.calls)


class Capture:
    """서버 시험용: 허브 호출을 모아 두고 /run 처리 결과를 본다."""


def signed_post(c: TestClient, secret: str, body: dict, *, agent="ops_morning", key_secret=None):
    raw = json.dumps(body).encode()
    ts, rid = str(int(time.time())), str(uuid.uuid4())
    path, q = split_url("http://testserver/run")
    sig = signature(derive_sign_key(key_secret or secret), ts, rid, "POST", path, q, raw)
    return c.post("/run", content=raw, headers={"X-Hub-Agent": agent, "X-Hub-Request-Id": rid, "X-Hub-Timestamp": ts,
                                                "X-Hub-Signature": sig, "Content-Type": "application/json"}), rid


def test_server_run_verifies_signature_and_runs():
    from pathlib import Path

    st = Settings("http://hub", "ops_morning", "the-secret", 9510, Path("rules.toml"))
    hub = FakeHub()
    app = create_app(st, client(hub), RULES)
    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"
    bad, _ = signed_post(c, "the-secret", {"run_id": "r1"}, key_secret="other-secret")
    assert bad.status_code == 401 and not app.state.runs
    wrong_agent, _ = signed_post(c, "the-secret", {"run_id": "r1"}, agent="helpdesk")
    assert wrong_agent.status_code == 401
    ok, rid = signed_post(c, "the-secret", {"run_id": "r1", "since": "2027-01-18T00:00:00"})
    assert ok.status_code == 200, ok.text  # 200을 먼저 답하고(TestClient는 끝나면 배경 작업까지 돈다)
    assert app.state.runs and app.state.runs[0].run_id == "r1" and hub.briefing is not None
    assert [b for p, b in hub.calls if p.endswith("ops.summary")][0]["args"]["since"] == "2027-01-18T00:00:00"
    st2 = Settings("http://hub", "ops_morning", "", 9510, Path("rules.toml"))
    assert TestClient(create_app(st2, client(hub), RULES)).post("/run", content=b"{}").status_code == 503


class ShiftedHub(FakeHub):
    """시연처럼 자료가 날짜를 옮긴 시각(2027-01-19)인 허브: 백업 표·복구 시험·수집기 요약 줄에도 시각이 있다."""

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/agent/v1/tools/ops.backups":
            self.calls.append((path, json.loads(req.content) if req.content else {}))
            rows = [{"target": t, "kind": "전체", "result": "성공", "ended_at": "2027-01-19T01:00:00", "location": "store",
                     "ref": f"RF{t}"} for t in RULES["backup"]["targets"]]
            rows.append({"target": "erp", "kind": "복구시험", "result": "성공", "ended_at": "2027-01-18T02:00:00", "rto_sec": 40,
                         "ref": "RT1"})
            return httpx.Response(200, json={"items": rows, "counts": {}})
        if path == "/agent/v1/tools/ops.alerts":
            self.calls.append((path, json.loads(req.content) if req.content else {}))
            return httpx.Response(200, json={"items": [
                {"source": "메일중계", "severity": "정보", "category": "요약", "title": "메일 중계 요약 2027-01-19",
                 "detail": "2027-01-18T07:30:00 이후 발송 3, 지연 0, 반송 0", "ref": "RA1"},
                {"source": "서버점검", "severity": "중", "category": "디스크", "title": "디스크 여유 부족(2027-01-19 06:00 측정)",
                 "ref": "RA2"}], "counts": {}})
        return super().__call__(req)


def test_shown_dates_are_real_when_clock_is_shifted(monkeypatch):
    """시연(시연 날짜 = 실제 + 34일): 판정은 시연 시각으로 하고, 브리핑 글의 날짜·시각은 모두 실제 날짜로 쓴다."""
    from plant_common import clock

    monkeypatch.setattr(clock, "_real_ms", lambda: datetime(2026, 12, 16, 7, 30, 0))
    clock.set_demo_today("2027-01-19@2026-12-16")
    try:
        hub = ShiftedHub()
        out = run(client(hub), RULES, "r1", datetime(2027, 1, 18))
    finally:
        clock.set_today(None)
    secs = {s["title"]: s for s in hub.briefing["sections"]}
    head = hub.briefing["sections"][0]
    assert head["title"] == "[IT 운영 아침 점검] 2026-12-16 (수)"
    assert head["lines"][0] == "기간 12-15 00:00 ~ 12-16 07:30"
    srv = secs["서버·백업"]
    assert srv["table"]["rows"][0][3] == "2026-12-16 01:00"  # 끝난 시각
    assert "마지막 복구 시험: 2026-12-15 02:00 erp 성공, 걸린 시간 40초" in srv["lines"]
    assert "[메일중계] 2026-12-15T07:30:00 이후 발송 3, 지연 0, 반송 0" in srv["lines"]
    assert "허브 감사: 무결성 검사 통과(12-16 07:00) · 앵커 수거 3개" in srv["lines"]
    assert any("디스크 여유 부족(2026-12-16 06:00 측정)" in ln for ln in secs["중"]["lines"])
    assert "2027-" not in json.dumps(hub.briefing["sections"], ensure_ascii=False)
    # 판정은 시연 시각 그대로: 전체 백업(시연 01-19 01:00)이 기준 안이라 "전체 백업 없음"이 나오지 않는다
    assert not any("전체 백업" in f.text and f.severity == "상" for f in out.findings)
    # 허브에 넘기는 조회 기간도 시연 시각 그대로
    assert [b for p, b in hub.calls if p.endswith("ops.summary")][0]["args"]["since"] == "2027-01-18T00:00:00"


def test_seed_width_zero_keeps_scenario_date_on_another_real_day(monkeypatch):
    """시드는 `OPS_MORNING_DEMO_TODAY=<날>@<날>`(폭 0)로 띄운다: 시연일(12-19)과 다른 실제 날(12-20)에 돌려도 글의 날짜는 허브 시각 그대로다."""
    from plant_common import clock

    from ops_morning import compose

    monkeypatch.setattr(clock, "_real_ms", lambda: datetime(2026, 12, 20, 7, 30, 0))
    clock.set_demo_today("2026-12-19@2026-12-19")
    try:
        assert clock.shifted_days() == 0
        head = compose.header(datetime(2026, 12, 19, 7, 30), datetime(2026, 12, 18), {"상": 0, "중": 0, "하": 0}, "-")
        assert head["title"] == "[IT 운영 아침 점검] 2026-12-19 (토)"
        assert head["lines"][0] == "기간 12-18 00:00 ~ 12-19 07:30"
        assert compose.shown_time("2026-12-19T01:00:00") == "2026-12-19 01:00"
        assert clock.epoch_seconds() == int(datetime(2026, 12, 20, 7, 30).replace(tzinfo=clock.KST).timestamp())  # 서명 시각은 원래 옮기지 않는다
    finally:
        clock.set_today(None)
