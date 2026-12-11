"""에이전트 등록·설치·토큰·위임 (AI 01 3절), 도구 노출 제어(4.1절)."""

import json

import httpx
import pytest
from sqlalchemy import select

from plant_common.integration.signing import signature, split_url

from hub.modules.ag import services as agsvc
from hub.modules.ag.models import AgAgent, AgToken, AgTurn
from hub.modules.au.models import AuEvent

from .helpers import FakeSystems, install_read_keys

MORNING = {"agent_cd": "ops_morning", "name": "IT 운영 아침 점검", "version": "1.0.0", "maker": "정보보안팀",
           "call_url": "http://127.0.0.1:9510", "tools": ["ops.summary", "ops.backups", "ops.alerts", "hub.status", "llm.converse"],
           "purpose": "briefing.compose", "run_mode": "일정", "schedule": "매일 07:30", "audience": ["IT-OPS"]}
HELPDESK = {"agent_cd": "helpdesk", "name": "1차 헬프데스크", "version": "1.0.0", "call_url": "http://127.0.0.1:9520",
            "tools": ["account.status", "ticket.forward", "llm.converse"], "purpose": "helpdesk.reply", "run_mode": "대화",
            "audience": ["EMP", "EXT"]}


def events(db, name):
    with db() as s:
        return list(s.scalars(select(AuEvent).where(AuEvent.event == name).order_by(AuEvent.seq)))


@pytest.fixture()
def itops(make_user, login):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    return login("120015")


def register_install(itops, manifest, tools=None, audience=None) -> str:
    r = itops.post("/api/v1/ag/agents", json={"manifest": manifest})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "등록"
    r = itops.post(f"/api/v1/ag/agents/{manifest['agent_cd']}/install",
                   json={"tools": tools if tools is not None else manifest["tools"],
                         "audience": audience or manifest["audience"]})
    assert r.status_code == 200, r.text
    return r.json()["secret"]


def get_token(client, agent_cd, secret) -> str:
    r = client.post("/agent/v1/token", json={"agent_cd": agent_cd, "secret": secret})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def bearer(tok, deleg=None):
    h = {"Authorization": f"Bearer {tok}"}
    if deleg:
        h["X-Hub-Delegation"] = deleg
    return h


def test_only_itops_manages_agents(make_user, login, client):
    make_user("150012", ["EMP"])
    emp = login("150012")
    assert emp.post("/api/v1/ag/agents", json={"manifest": MORNING}).status_code == 403
    assert client.get("/api/v1/ag/agents").status_code == 401


def test_register_validates_manifest(itops):
    bad = dict(MORNING, agent_cd="Ops-Morning", tools=["ops.summary", "db.query"])
    r = itops.post("/api/v1/ag/agents", json={"manifest": bad})
    assert r.status_code == 422 and len(r.json()["problems"]) == 2


def test_install_secret_once_and_token(itops, client, db):
    secret = register_install(itops, MORNING, tools=["ops.summary", "hub.status"])
    assert secret and len(secret) >= 40
    # 허브는 비밀 원문을 두지 않는다: 대조 해시(Argon2id)와 암호화한 서명 키만
    with db() as s:
        a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == "ops_morning")).one()
        assert a.secret_hash.startswith("$argon2id$") and secret.encode() not in (a.sign_key_enc or b"")
        assert agsvc.agent_sign_key(a) == agsvc.derive_agent_sign_key(secret)
    # 다시 설치해도 비밀은 다시 보이지 않는다
    r = itops.post("/api/v1/ag/agents/ops_morning/install", json={"tools": ["ops.summary"], "audience": ["IT-OPS"]})
    assert r.json()["secret"] is None
    r = client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": secret})
    assert r.status_code == 200 and r.json()["expires_in"] == 900 and r.json()["tools"] == ["ops.summary"]
    with db() as s:
        tok = s.scalars(select(AgToken)).one()
        assert tok.token_hash != r.json()["access_token"] and len(tok.token_hash) == 64
    # 틀린 비밀과 없는 에이전트는 같은 401
    a = client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": "x" * 43})
    b = client.post("/agent/v1/token", json={"agent_cd": "nobody", "secret": "x" * 43})
    assert a.status_code == b.status_code == 401 and a.json()["message"] == b.json()["message"]
    assert [e.result for e in events(db, "토큰발급")] == ["성공", "실패", "실패"]
    assert [e.event for e in events(db, "설치")] == ["설치", "설치"] and len(events(db, "등록")) == 1


def test_install_only_subset_of_requested(itops):
    itops.post("/api/v1/ag/agents", json={"manifest": MORNING})
    r = itops.post("/api/v1/ag/agents/ops_morning/install", json={"tools": ["account.status"], "audience": ["IT-OPS"]})
    assert r.status_code == 422
    r = itops.post("/api/v1/ag/agents/ops_morning/install", json={"tools": ["ops.summary"], "audience": ["EMP"]})
    assert r.status_code == 422  # 사용 대상은 줄일 수만 있다


def test_registered_but_not_installed_gets_nothing(itops, client):
    itops.post("/api/v1/ag/agents", json={"manifest": MORNING})
    # 비밀이 아직 없다 → 토큰을 받을 수 없다(기본은 닫힘)
    assert client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": "x"}).status_code == 401


def test_tools_list_is_install_scope_and_not_granted_403(itops, client, db):
    secret = register_install(itops, MORNING, tools=["hub.status"])
    tok = get_token(client, "ops_morning", secret)
    r = client.get("/agent/v1/tools", headers=bearer(tok))
    assert [t["tool_cd"] for t in r.json()["tools"]] == ["hub.status"]
    r = client.post("/agent/v1/tools/ops.summary", headers=bearer(tok), json={"run_id": "r1"})
    assert r.status_code == 403 and r.json()["code"] == "tool_not_granted"
    r = client.post("/agent/v1/tools/db.query", headers=bearer(tok), json={"run_id": "r1"})
    assert r.status_code == 403 and r.json()["code"] == "tool_not_granted"
    r = client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r1"})
    assert r.status_code == 200 and r.json()["items"][0]["llm_breaker"] == "닫힘"
    refused = [e for e in events(db, "도구호출") if e.result != "성공"]
    assert {e.result for e in refused} == {"tool_not_granted"} and all(e.agent_cd == "ops_morning" for e in refused)
    # 일정 실행은 run_id가 있어야 한다
    r = client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={})
    assert r.status_code == 422


def test_suspend_blocks_token_and_calls(itops, client, db):
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    assert itops.post("/api/v1/ag/agents/ops_morning/suspend").status_code == 200
    r = client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r1"})
    assert r.status_code == 403 and r.json()["code"] == "agent_suspended"
    r = client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": secret})
    assert r.status_code == 403 and r.json()["code"] == "agent_suspended"
    assert itops.post("/api/v1/ag/agents/ops_morning/resume").status_code == 200
    assert client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r1"}).status_code == 200
    assert len(events(db, "정지")) == 1


def test_version_change_needs_reconsent_and_kills_tokens(itops, client):
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    r = itops.post("/api/v1/ag/agents", json={"manifest": dict(MORNING, version="1.1.0")})
    assert r.json()["status"] == "등록" and r.json()["reconsent_required"] is True
    assert client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r"}).status_code == 401
    r = client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": secret})
    assert r.status_code == 403 and r.json()["code"] == "agent_not_installed"


def test_reissue_secret_invalidates_old(itops, client, db):
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    new = itops.post("/api/v1/ag/agents/ops_morning/secret").json()["secret"]
    assert new != secret
    assert client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r"}).status_code == 401
    assert client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": secret}).status_code == 401
    assert client.post("/agent/v1/token", json={"agent_cd": "ops_morning", "secret": new}).status_code == 200
    assert len(events(db, "비밀재발급")) == 1


def test_token_expires_after_15_minutes(itops, client):
    from datetime import timedelta

    from plant_common import clock

    secret = register_install(itops, MORNING)
    t0 = clock.now()
    with clock.freeze(t0):
        tok = get_token(client, "ops_morning", secret)
    with clock.freeze(t0 + timedelta(minutes=16)):
        r = client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "r"})
    assert r.status_code == 401 and r.json()["code"] == "token_invalid"


# ---------------------------------------------------------------- 대화와 위임 토큰


class FakeAgent:
    """에이전트 쪽: 허브가 보낸 /turn의 서명을 검증하고 받은 것을 모은다."""

    def __init__(self, secret):
        self.key = agsvc.derive_agent_sign_key(secret)
        self.turns = []

    def __call__(self, req: httpx.Request):
        path, query = split_url(str(req.url))
        h = req.headers
        expect = signature(self.key, h["X-Hub-Timestamp"], h["X-Hub-Request-Id"], "POST", path, query, req.content)
        if expect != h["X-Hub-Signature"] or h["X-Hub-Agent"] != "helpdesk":
            return httpx.Response(401)
        self.turns.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True})


@pytest.fixture()
def helpdesk(itops, client, make_user, db):
    secret = register_install(itops, HELPDESK, audience=["EMP"])  # 외부사원(EXT)은 이 설치의 사용 대상이 아니다
    fake = FakeAgent(secret)
    agsvc.set_agent_transport(httpx.MockTransport(fake))
    make_user("150012", ["EMP"], name="김도윤")
    tok = get_token(client, "helpdesk", secret)
    return {"secret": secret, "fake": fake, "tok": tok}


def start_turn(login, text="PMS 로그인이 안 돼요", user="150012"):
    c = login(user)
    conv = c.post("/api/v1/hd/conversations", json={"agent_cd": "helpdesk"})
    assert conv.status_code == 200, conv.text
    cid = conv.json()["conversation_id"]
    r = c.post(f"/api/v1/hd/conversations/{cid}/messages", json={"text": text})
    assert r.status_code == 200 and r.json()["delivered"] is True, r.text
    return c, cid


def test_not_in_audience_cannot_talk(helpdesk, make_user, login, itops):
    make_user("900001", ["EXT"], ext=True)
    c = login("900001")
    r = c.post("/api/v1/hd/conversations", json={"agent_cd": "helpdesk"})
    assert r.status_code == 403 and r.json()["code"] == "agent_not_available"
    # 일정 에이전트와는 대화할 수 없다
    register_install(itops, MORNING)
    r = login("150012").post("/api/v1/hd/conversations", json={"agent_cd": "ops_morning"})
    assert r.status_code == 403


def test_turn_delivers_signed_with_delegation_not_emp_no(helpdesk, login):
    _, cid = start_turn(login)
    t = helpdesk["fake"].turns[-1]
    assert t["conversation_id"] == cid and t["delegation"] and t["delegation_expires_in"] == 600
    assert "150012" not in json.dumps(t, ensure_ascii=False)  # 에이전트는 사번을 받지 않는다


def test_account_status_target_is_delegated_emp(helpdesk, login, db, client):
    install_read_keys(db, ("pms",))
    seen = []

    def acct(req: httpx.Request):
        seen.append((req.url.path, dict(req.url.params)))
        return httpx.Response(200, json={"system": "pms", "as_of": "2027-01-19T09:00:00", "emp_no": "150012",
                                         "user_id": "kdy", "exists": True, "status": "잠김", "status_raw": "잠김",
                                         "fail_count": 5, "groups": ["PM"], "grade": 2, "origin": 1, "withheld": False,
                                         "field_kinds": {"emp_no": "식별자", "user_id": "식별자", "exists": "운영",
                                                         "status": "운영", "status_raw": "운영", "fail_count": "운영",
                                                         "groups": "운영", "grade": "운영", "origin": "운영", "withheld": "운영"}})

    fake = FakeSystems()
    fake.on("pms", "/if/v1/pms/ai/accounts/", acct)
    fake.install()
    _, cid = start_turn(login, "서동민 과장님 계정도 잠겼는지 봐 줘")
    deleg = helpdesk["fake"].turns[-1]["delegation"]
    tok = helpdesk["tok"]
    # 에이전트가 남의 사번을 넣으면 정의에 없는 인자라 거절
    r = client.post("/agent/v1/tools/account.status", headers=bearer(tok, deleg),
                    json={"args": {"system": "pms", "emp_no": "120015"}})
    assert r.status_code == 422 and r.json()["code"] == "invalid_args"
    r = client.post("/agent/v1/tools/account.status", headers=bearer(tok, deleg), json={"args": {"system": "pms"}})
    assert r.status_code == 200, r.text
    assert seen[-1] == ("/if/v1/pms/ai/accounts/150012", {"req_emp_no": "150012"})  # 허브가 본인 사번으로 채운다
    item = r.json()["items"][0]
    assert item["emp_no"] == "P001" and item["user_id"] == "P001" and item["status"] == "잠김"  # 같은 사람은 같은 토큰
    ev = [e for e in events(db, "도구호출") if e.result == "성공"][-1]
    assert ev.on_behalf == "150012" and ev.agent_cd == "helpdesk" and ev.args_hash


def test_delegation_required_and_bound_to_agent(helpdesk, login, client, itops):
    start_turn(login)
    deleg = helpdesk["fake"].turns[-1]["delegation"]
    tok = helpdesk["tok"]
    r = client.post("/agent/v1/tools/account.status", headers=bearer(tok), json={"args": {"system": "pms"}})
    assert r.status_code == 401 and r.json()["code"] == "delegation_required"
    # 다른 에이전트는 이 위임 토큰을 쓸 수 없다
    other = dict(HELPDESK, agent_cd="helpdesk2", call_url="http://127.0.0.1:9521")
    s2 = register_install(itops, other)
    tok2 = get_token(client, "helpdesk2", s2)
    r = client.post("/agent/v1/tools/account.status", headers=bearer(tok2, deleg), json={"args": {"system": "pms"}})
    assert r.status_code == 401 and r.json()["code"] == "delegation_invalid"


def test_delegation_expires_and_closes_with_conversation(helpdesk, login, client):
    from datetime import timedelta

    from plant_common import clock

    c, cid = start_turn(login)
    deleg = helpdesk["fake"].turns[-1]["delegation"]
    with clock.freeze(clock.now() + timedelta(minutes=11)):
        r = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(helpdesk["tok"], deleg), json={"text": "안녕하세요"})
    assert r.status_code == 401
    c.post(f"/api/v1/hd/conversations/{cid}/messages", json={"text": "다시요"})
    deleg2 = helpdesk["fake"].turns[-1]["delegation"]
    assert c.post(f"/api/v1/hd/conversations/{cid}/close").status_code == 200
    r = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(helpdesk["tok"], deleg2), json={"text": "x"})
    assert r.status_code == 401


def test_reply_and_proposal(helpdesk, login, client, db):
    c, cid = start_turn(login)
    deleg = helpdesk["fake"].turns[-1]["delegation"]
    h = bearer(helpdesk["tok"], deleg)
    bad = client.post(f"/agent/v1/conversations/{cid}/reply", headers=h,
                      json={"text": "풀어 드릴게요", "proposal": {"kind": "권한부여", "system": "pms"}})
    assert bad.status_code == 422
    r = client.post(f"/agent/v1/conversations/{cid}/reply", headers=h,
                    json={"text": "PMS 계정이 잠겼습니다.", "template_id": "T-LOCKED",
                          "proposal": {"kind": "계정잠금해제", "system": "pms"}})
    assert r.status_code == 200
    # 다른 대화 번호로는 못 올린다
    assert client.post(f"/agent/v1/conversations/{cid + 1}/reply", headers=h, json={"text": "x"}).status_code == 403
    turns = c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"]
    assert [t["speaker"] for t in turns] == ["직원", "에이전트"] and json.loads(turns[1]["proposal"])["kind"] == "계정잠금해제"


def test_password_in_chat_is_masked_before_storage(helpdesk, login, db):
    c, cid = start_turn(login, "제 비번은 abc123!인데요")
    assert "abc123!" not in json.dumps(helpdesk["fake"].turns[-1], ensure_ascii=False)
    with db() as s:
        t = s.scalars(select(AgTurn).where(AgTurn.speaker == "직원")).one()
        assert t.masked and "abc123!" not in agsvc.turn_text(t) and "[가림]" in agsvc.turn_text(t)
    ev = events(db, "민감정보입력")
    assert len(ev) == 1 and ev[0].on_behalf == "150012" and "abc123" not in (ev[0].detail or "")


def test_other_user_cannot_read_conversation(helpdesk, login, make_user):
    _, cid = start_turn(login)
    make_user("150013", ["EMP"])
    assert login("150013").get(f"/api/v1/hd/conversations/{cid}").status_code == 404


def test_retire_kills_everything(helpdesk, login, client, itops):
    _, cid = start_turn(login)
    deleg = helpdesk["fake"].turns[-1]["delegation"]
    assert itops.post("/api/v1/ag/agents/helpdesk/retire").status_code == 200
    r = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(helpdesk["tok"], deleg), json={"text": "x"})
    assert r.status_code == 401
    assert client.post("/agent/v1/token", json={"agent_cd": "helpdesk", "secret": helpdesk["secret"]}).status_code == 401
    r = itops.post("/api/v1/ag/agents", json={"manifest": HELPDESK})
    assert r.status_code == 409


def test_llm_converse_opens_through_gateway(itops, client):
    """순서 3부터는 게이트웨이가 답한다(자세한 시험은 test_gateway.py)."""
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    r = client.post("/agent/v1/llm/converse", headers=bearer(tok), json={"purpose": "briefing.compose", "run_id": "r1"})
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "stub" and r.json()["template_id"] == "ops.morning"


def test_briefing_upload(itops, client, db):
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    st = client.post("/agent/v1/tools/hub.status", headers=bearer(tok), json={"run_id": "run-20270119"}).json()
    r = client.post("/agent/v1/briefings", headers=bearer(tok),
                    json={"run_id": "run-20270119", "sections": [{"title": "상", "lines": []}], "refs": st["refs"]})
    assert r.status_code == 200
    r = client.post("/agent/v1/briefings", headers=bearer(tok),
                    json={"run_id": "other-run", "sections": [{"title": "상"}], "refs": st["refs"]})
    assert r.status_code == 422  # 다른 실행의 참조 ID는 쓸 수 없다
