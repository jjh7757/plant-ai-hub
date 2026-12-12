"""서버: 허브 서명 검증, 먼저 200, 같은 요청 ID 한 번, `/turn` 처리, `/event` 기록."""

import json
import time
import uuid
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from plant_common.integration.signing import signature, split_url

from helpdesk.config import Settings, load_rules
from helpdesk.server import create_app, derive_sign_key

from .fakehub import DELEG, FakeHub

SECRET = "the-secret"


def make(secret=SECRET):
    hub = FakeHub()
    hub.accounts["pms"] = {"status": "잠김", "fail_count": 5, "locked_at": "2027-01-19T08:55:00"}
    st = Settings("http://hub", "helpdesk", secret, 9520, Path("rules.toml"))
    app = create_app(st, load_rules(), transport=httpx.MockTransport(hub))
    return hub, app, TestClient(app)


def post(c, path, body, *, agent="helpdesk", key_secret=SECRET, ts=None, rid=None):
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    ts, rid = ts or str(int(time.time())), rid or str(uuid.uuid4())
    p, q = split_url(f"http://testserver{path}")
    sig = signature(derive_sign_key(key_secret), ts, rid, "POST", p, q, raw)
    return c.post(path, content=raw, headers={"X-Hub-Agent": agent, "X-Hub-Request-Id": rid, "X-Hub-Timestamp": ts,
                                              "X-Hub-Signature": sig, "Content-Type": "application/json"}), rid


TURN = {"conversation_id": 7, "turn_id": 3, "text": "PMS 로그인이 안 돼요", "delegation": DELEG}


def test_turn_verifies_signature_then_answers():
    hub, app, c = make()
    assert c.get("/health").json() == {"status": "ok", "agent": "helpdesk"}
    assert post(c, "/turn", TURN, key_secret="other")[0].status_code == 401
    assert post(c, "/turn", TURN, agent="ops_morning")[0].status_code == 401
    assert post(c, "/turn", TURN, ts=str(int(time.time()) - 3600))[0].status_code == 401
    assert c.post("/turn", json=TURN).status_code == 401  # 서명 없음
    assert hub.log == [] and not app.state.outcomes
    r, rid = post(c, "/turn", TURN)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert len(app.state.outcomes) == 1 and app.state.outcomes[0].template_id == "T-LOCKED"
    assert hub.calls("/reply")[0]["proposal"] == {"kind": "unlock", "system": "pms"}
    dup, _ = post(c, "/turn", TURN, rid=rid)
    assert dup.status_code == 409 and len(app.state.outcomes) == 1


def test_turn_body_validated_and_no_secret_is_503():
    _, _, c = make()
    assert post(c, "/turn", {"conversation_id": 7, "text": "x"})[0].status_code == 422  # 위임 토큰 없음
    assert post(c, "/turn", {"conversation_id": "7", "text": "x", "delegation": "d"})[0].status_code == 422
    _, _, c2 = make(secret="")
    assert c2.post("/turn", content=b"{}").status_code == 503


def test_event_recorded_and_does_not_call_hub():
    hub, app, c = make()
    ev = {"event": "approval.resolved", "conversation_id": 7, "approval_no": "A-20270119-001", "kind": "계정잠금해제",
          "system": "pms", "state": "실행됨", "result_code": "ok"}
    assert post(c, "/event", ev, key_secret="other")[0].status_code == 401
    r, rid = post(c, "/event", ev)
    assert r.status_code == 200 and app.state.events == [ev]
    assert post(c, "/event", ev, rid=rid)[0].status_code == 409
    assert hub.log == []  # 위임 토큰이 없어 대화에 말하지 않는다. 허브가 이미 허브 턴을 남겼다
    assert post(c, "/event", {"no": 1})[0].status_code == 422
