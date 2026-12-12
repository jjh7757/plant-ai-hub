"""승인 게이트와 승인 실행기 (AI 01 5절, 02 5.1절).

가짜 네 시스템(`FakePeers`)은 서명 v2를 계정별 키로 검증하고, 읽기(IF-AI-02)는 `hub-to-*`, 실행(IF-AI-11·12)은 `hubx-to-*`만 받는다.
"""

import json
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration import accounts
from plant_common.integration import client as ifclient
from plant_common.integration.signing import SignatureError, derive_sign_key, verify
from plant_common.mail import mailer

from hub import cli
from hub.modules.ap import executor
from hub.modules.ap import services as ap
from hub.modules.ap.models import ApRequest
from hub.modules.au import services as au
from hub.modules.au.models import AuEvent
from hub.modules.ifm import keys
from hub.modules.ifm.models import IfAccount
from hub.modules.sy.models import SyNotice
from hub.modules.tl import peers

from .conftest import last_mail_code
from .helpers import EXEC_KEY, RAW_KEYS, install_read_keys
from .test_agents import HELPDESK, FakeAgent, bearer, get_token, itops, register_install  # noqa: F401  (itops는 픽스처)

EXEC_RAW = {s: f"exec-key-for-{s}-0123456789abcdef" for s in ("erp", "pms", "mes", "gw")}
ACCOUNT_KINDS = {"emp_no": "식별자", "user_id": "식별자", "exists": "운영", "status": "운영", "status_raw": "운영",
                 "fail_count": "운영", "locked_at": "운영", "employment": "운영", "grade": "운영", "origin": "운영"}


class FakePeers:
    """네 시스템. 상태는 `status[(sys, 사번)]`, ERP 재직은 `employment[사번]`. 실행 응답은 `exec_reply`로 바꿀 수 있다."""

    def __init__(self):
        self.status = {("pms", "150012"): "잠김", ("erp", "150012"): "사용", ("pms", "120015"): "잠김",
                       ("erp", "120015"): "사용"}
        self.employment = {"150012": "재직", "120015": "재직"}
        self.calls: list[httpx.Request] = []
        self.exec_calls: list[tuple[str, str, dict]] = []
        self.exec_reply = None
        self.down: set[str] = set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        path = urlsplit(str(req.url)).path
        parts = path.split("/")  # ['', 'if', 'v1', sys, 'ai', 'accounts', emp, (leaf)]
        sys_, emp = parts[3], parts[6]
        if sys_ in self.down:
            raise httpx.ConnectError("down")
        acct = req.headers["X-IF-Account"]
        is_exec = len(parts) > 7
        expected = f"hubx-to-{sys_}" if is_exec else f"hub-to-{sys_}"
        if acct != expected:  # 허용 인터페이스가 다른 계정은 403(연동 계약 6절)
            return httpx.Response(403, json={"code": "forbidden", "message": f"{acct}에는 허용되지 않음"})
        key = derive_sign_key(EXEC_RAW[sys_] if is_exec else RAW_KEYS[sys_])
        try:
            verify(dict(req.headers), req.content, [key], method=req.method, path=path, query=req.url.query)
        except SignatureError as e:
            return httpx.Response(401, json={"code": "unauthenticated", "message": e.reason})
        if not is_exec:
            assert req.url.params["req_emp_no"] == emp
            st = self.status.get((sys_, emp))
            body = {"system": sys_, "emp_no": emp, "user_id": f"u{emp}", "exists": st is not None,
                    "status": st or "없음", "status_raw": st, "fail_count": 5 if st == "잠김" else 0,
                    "locked_at": "2027-01-19T09:00:00" if st == "잠김" else None, "grade": 2, "origin": 1,
                    "field_kinds": ACCOUNT_KINDS}
            if sys_ == "erp":
                body["employment"] = self.employment.get(emp)
            return httpx.Response(200, json=body)
        payload = json.loads(req.content)
        self.exec_calls.append((sys_, parts[7], payload))
        if self.exec_reply is not None:
            return self.exec_reply
        if parts[7] == "unlock":
            if self.status.get((sys_, emp)) != "잠김":
                return httpx.Response(409, json={"code": "not_locked", "message": "잠긴 계정이 아닙니다."})
            self.status[(sys_, emp)] = "사용"
            return httpx.Response(200, json={"result": "ok", "status_before": "잠김", "status_after": "사용"})
        self.status[(sys_, emp)] = "사용"
        return httpx.Response(200, json={"result": "ok", "method": "임시비밀번호", "mailed_to": "k***@example.invalid"})


def events(db, name):
    with db() as s:
        return list(s.scalars(select(AuEvent).where(AuEvent.event == name).order_by(AuEvent.seq)))


def requests(db):
    with db() as s:
        return list(s.scalars(select(ApRequest).order_by(ApRequest.ap_seq)))


@pytest.fixture()
def world(itops, client, make_user, db, login):  # noqa: F811
    secret = register_install(itops, HELPDESK, audience=["EMP"])
    agent = FakeAgent(secret)
    from hub.modules.ag import services as agsvc

    agsvc.set_agent_transport(httpx.MockTransport(agent))
    make_user("150012", ["EMP"], name="김도윤")
    install_read_keys(db, ("erp", "pms"))
    with db() as s:
        for sys_ in ("erp", "pms"):
            keys.ifkey_input(s, f"hubx-to-{sys_}", EXEC_RAW[sys_], exec_key=EXEC_KEY)
    peers_ = FakePeers()
    ifclient.set_transport(httpx.MockTransport(peers_))
    return {"agent": agent, "tok": get_token(client, "helpdesk", secret), "peers": peers_, "itops": itops}


def turn_and_propose(world, login, client, *, user="150012", proposal=None, text="PMS 계정이 잠겼습니다."):
    c = login(user)
    cid = c.post("/api/v1/hd/conversations", json={"agent_cd": "helpdesk"}).json()["conversation_id"]
    assert c.post(f"/api/v1/hd/conversations/{cid}/messages", json={"text": "PMS 로그인이 안 돼요"}).json()["delivered"]
    deleg = world["agent"].turns[-1]["delegation"]
    r = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(world["tok"], deleg),
                    json={"text": text, "template_id": "T-LOCKED",
                          "proposal": proposal or {"kind": "unlock", "system": "pms"}})
    assert r.status_code == 200, r.text
    return c, cid, r.json()["turn_id"], deleg


def press_and_confirm(c, turn_id):
    r = c.post(f"/api/v1/hd/turns/{turn_id}/request")
    assert r.status_code == 200 and r.json()["existing"] is False, r.text
    return c.post(f"/api/v1/hd/turns/{turn_id}/confirm", json={"code": last_mail_code()})


def approve(itops_client, no):  # noqa: F811
    r = itops_client.post(f"/api/v1/ap/requests/{no}/mfa")
    assert r.status_code == 200, r.text
    return itops_client.post(f"/api/v1/ap/requests/{no}/approve", json={"code": last_mail_code(), "note": "확인"})


def today_no(n=1):
    return f"A-{clock.today():%Y%m%d}-{n:03d}"


# ---------------------------------------------------------------- 처음부터 끝까지


def test_full_flow_proposal_to_unlock(world, login, client, db):
    c, cid, tid, _ = turn_and_propose(world, login, client)
    turns = c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"]
    btn = turns[-1]["button"]
    assert btn == {"label": "PMS 잠금 해제 요청", "kind": "계정잠금해제", "system": "pms", "turn_id": tid, "request": None}
    assert requests(db) == []  # 제안만으로는 아무것도 생기지 않는다

    r = press_and_confirm(c, tid)
    assert r.status_code == 200, r.text
    no = r.json()["approval_no"]
    assert no == today_no() and r.json()["state"] == "요청됨"
    detail = world["itops"].get(f"/api/v1/ap/requests/{no}").json()
    assert detail["evidence"]["status"] == "잠김" and detail["employment"] == "재직"
    assert detail["target_emp_no"] == "150012" and detail["requester_emp_no"] == "150012"
    assert detail["agent_note"] == {"text": "PMS 계정이 잠겼습니다.", "template_id": "T-LOCKED"}
    assert "user_id" not in detail["evidence"]
    ev = events(db, "승인요청")[-1]
    assert ev.result == "성공" and ev.on_behalf == "150012" and ev.target == no and ev.agent_cd == "helpdesk"
    with db() as s:  # IT-OPS 화면 알림
        assert s.scalars(select(SyNotice).where(SyNotice.kind == "승인대기")).one().to_group_cd == "IT-OPS"

    r = approve(world["itops"], no)
    assert r.status_code == 200 and r.json()["state"] == "승인", r.text
    assert world["peers"].exec_calls == []  # 서버는 실행하지 않는다(실행기만)
    assert events(db, "승인")[-1].actor_id == "120015"

    done = executor.run_once(EXEC_KEY)
    assert done == [(no, "실행됨")]
    sys_, leaf, body = world["peers"].exec_calls[0]
    assert (sys_, leaf) == ("pms", "unlock")
    assert body["approval_no"] == no and body["approver_emp_no"] == "120015" and body["requester_emp_no"] == "150012"
    assert world["peers"].status[("pms", "150012")] == "사용"
    ev = events(db, "실행")[-1]
    assert ev.target == no and ev.actor_kind == "허브" and json.loads(ev.detail)["account_id"] == "hubx-to-pms"
    assert executor.run_once(EXEC_KEY) == []  # 한 번만

    with db() as s:
        assert ap.notify_pending(s) == 1
    with db() as s:
        n = s.scalars(select(SyNotice).where(SyNotice.kind == "승인결과")).one()
        assert "실행됨" in n.title and n.to_user_seq is not None
    turns = c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"]
    assert turns[-1]["speaker"] == "허브" and "잠금이 풀렸습니다" in turns[-1]["text"]
    ev_out = [t for t in world["agent"].turns if t.get("event") == "approval.resolved"]
    assert len(ev_out) == 1 and ev_out[0]["state"] == "실행됨" and ev_out[0]["approval_no"] == no
    assert "150012" not in json.dumps(ev_out[0], ensure_ascii=False)
    assert any("잠금이 풀렸습니다" in m.body for m in mailer().sent)
    mine = c.get("/api/v1/hd/requests").json()["requests"]
    assert mine[0]["approval_no"] == no and mine[0]["state"] == "실행됨"
    with db() as s:
        assert ap.notify_pending(s) == 0
        assert au.verify(s).ok  # 감사 사슬이 이어진다


def test_password_reset_flow(world, login, client, db):
    world["peers"].status[("pms", "150012")] = "사용"
    c, _, tid, _ = turn_and_propose(world, login, client, proposal={"kind": "password_reset", "system": "pms"})
    no = press_and_confirm(c, tid).json()["approval_no"]
    assert approve(world["itops"], no).json()["state"] == "승인"
    assert executor.run_once(EXEC_KEY) == [(no, "실행됨")]
    assert world["peers"].exec_calls[0][1] == "password-reset"
    with db() as s:
        r = s.scalars(select(ApRequest)).one()
        assert json.loads(r.exec_result)["method"] == "임시비밀번호"


# ---------------------------------------------------------------- 제안 검사 (에이전트)


def test_proposal_for_other_person_rejected(world, login, client, db):
    c = login("150012")
    cid = c.post("/api/v1/hd/conversations", json={"agent_cd": "helpdesk"}).json()["conversation_id"]
    c.post(f"/api/v1/hd/conversations/{cid}/messages", json={"text": "서동민 과장님 계정도 풀어 줘"})
    h = bearer(world["tok"], world["agent"].turns[-1]["delegation"])
    url = f"/agent/v1/conversations/{cid}/reply"
    r = client.post(url, headers=h, json={"text": "x", "proposal": {"kind": "unlock", "system": "pms", "emp_no": "120015"}})
    assert r.status_code == 422 and r.json()["code"] == "proposal_target_mismatch"
    r = client.post(url, headers=h, json={"text": "x", "proposal": {"kind": "unlock", "system": "pms", "target": "P009"}})
    assert r.status_code == 422 and r.json()["code"] == "proposal_target_mismatch"
    for bad in ({"kind": "grant_role", "system": "pms"}, {"kind": "unlock", "system": "hub"},
                {"kind": "unlock", "system": "pms", "reason": "x"}):
        r = client.post(url, headers=h, json={"text": "x", "proposal": bad})
        assert r.status_code == 422 and r.json()["code"] == "invalid_proposal"
    # 본인: 사번이나, 그 대화에서 받은 가명 토큰(P001)은 된다
    tool = client.post("/agent/v1/tools/account.status", headers=h, json={"args": {"system": "pms"}}).json()
    token = tool["items"][0]["emp_no"]
    assert token == "P001"
    r = client.post(url, headers=h, json={"text": "x", "proposal": {"kind": "unlock", "system": "pms", "target": token}})
    assert r.status_code == 200
    r = client.post(url, headers=h, json={"text": "x", "proposal": {"kind": "계정잠금해제", "system": "pms", "emp_no": "150012"}})
    assert r.status_code == 200
    assert requests(db) == []


def test_agent_cannot_proceed_without_employee(world, login, client, db, make_user):
    c, cid, tid, deleg = turn_and_propose(world, login, client)
    # 에이전트가 "네"라고 써도, 같은 제안을 다시 올려도 요청은 생기지 않는다
    client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(world["tok"], deleg),
                json={"text": "네, 바로 진행하겠습니다.", "proposal": {"kind": "unlock", "system": "pms"}})
    assert requests(db) == []
    # 에이전트 토큰으로는 직원 API를 부를 수 없다(세션 필요)
    assert client.post(f"/api/v1/hd/turns/{tid}/request", headers=bearer(world["tok"], deleg)).status_code == 401
    assert client.post(f"/api/v1/hd/turns/{tid}/confirm", headers=bearer(world["tok"], deleg),
                       json={"code": "000000"}).status_code == 401
    # 다른 직원은 남의 버튼을 누를 수 없다
    make_user("150013", ["EMP"])
    assert login("150013").post(f"/api/v1/hd/turns/{tid}/request").status_code == 404
    # 버튼을 누르지 않고(인증번호 없이) 확인할 수 없다, 틀린 번호도 안 된다
    r = c.post(f"/api/v1/hd/turns/{tid}/confirm", json={"code": "123456"})
    assert r.status_code == 401 and r.json()["code"] == "mfa_expired"
    c.post(f"/api/v1/hd/turns/{tid}/request")
    good = last_mail_code()
    r = c.post(f"/api/v1/hd/turns/{tid}/confirm", json={"code": "000000" if good != "000000" else "111111"})
    assert r.status_code == 401 and r.json()["code"] == "mfa_invalid"
    assert requests(db) == []
    # 직원 턴(에이전트 턴이 아님)에는 버튼이 없다
    staff_turn = c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"][0]
    assert staff_turn["button"] is None and c.post(f"/api/v1/hd/turns/{staff_turn['turn_id']}/request").status_code == 404
    # 맞는 번호는 한 번만 쓴다
    assert c.post(f"/api/v1/hd/turns/{tid}/confirm", json={"code": good}).status_code == 200
    assert c.post(f"/api/v1/hd/turns/{tid}/confirm", json={"code": good}).status_code == 401


def test_retired_employee_refused(world, login, client, db):
    world["peers"].employment["150012"] = "퇴직"  # 동기화 사이의 퇴사자: 허브 동기화본은 아직 재직
    c, _, tid, _ = turn_and_propose(world, login, client)
    r = press_and_confirm(c, tid)
    assert r.status_code == 403 and r.json()["code"] == "not_employed"
    assert requests(db) == [] and events(db, "승인요청")[-1].result == "not_employed"
    # ERP를 못 보면 만들지 않는다(닫힌 쪽)
    world["peers"].employment["150012"] = "재직"
    world["peers"].down.add("erp")
    r = press_and_confirm(c, tid)
    assert r.status_code == 503 and r.json()["code"] == "system_unavailable"
    assert requests(db) == []


def test_already_unlocked_is_409(world, login, client, db):
    world["peers"].status[("pms", "150012")] = "사용"
    c, _, tid, _ = turn_and_propose(world, login, client)
    r = press_and_confirm(c, tid)
    assert r.status_code == 409 and r.json()["code"] == "not_locked" and r.json()["status_now"] == "사용"
    assert requests(db) == []


def test_one_open_request_per_target(world, login, client, db):
    c, cid, tid, deleg = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    r = c.post(f"/api/v1/hd/turns/{tid}/request")
    assert r.json() == {"existing": True, "approval_no": no, "state": "요청됨"}
    # 같은 대화의 다른 제안 턴에서 눌러도 열린 건을 알려 준다
    t2 = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(world["tok"], deleg),
                     json={"text": "잠겼습니다", "proposal": {"kind": "unlock", "system": "pms"}}).json()["turn_id"]
    assert c.post(f"/api/v1/hd/turns/{t2}/request").json()["approval_no"] == no
    assert c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"][-1]["button"]["request"]["approval_no"] == no
    assert len(requests(db)) == 1


# ---------------------------------------------------------------- 승인 (IT-OPS)


def test_requester_cannot_approve_own(world, login, client, db, make_user):
    world["peers"].status[("pms", "120015")] = "잠김"
    # 서동민(IT-OPS, EMP)이 직원으로서 본인 계정을 요청
    c, _, tid, _ = turn_and_propose(world, login, client, user="120015")
    no = press_and_confirm(c, tid).json()["approval_no"]
    r = world["itops"].post(f"/api/v1/ap/requests/{no}/mfa")
    assert r.status_code == 403 and r.json()["code"] == "self_approval"
    r = world["itops"].post(f"/api/v1/ap/requests/{no}/approve", json={"code": "123456"})
    assert r.status_code == 403 and r.json()["code"] == "self_approval"
    assert world["itops"].post(f"/api/v1/ap/requests/{no}/reject", json={}).status_code == 403
    make_user("120016", ["EMP", "IT-OPS"], name="다른담당")
    other = login("120016")
    assert approve(other, no).json()["state"] == "승인"


def test_approval_needs_fresh_mfa_every_time(world, login, client, db, make_user, admin):
    c, cid, tid, deleg = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    it = world["itops"]
    # 인증번호 없이·틀린 번호로는 안 된다
    r = it.post(f"/api/v1/ap/requests/{no}/approve", json={})
    assert r.status_code == 401
    it.post(f"/api/v1/ap/requests/{no}/mfa")
    good = last_mail_code()
    r = it.post(f"/api/v1/ap/requests/{no}/approve", json={"code": "000000" if good != "000000" else "111111"})
    assert r.status_code == 401 and r.json()["code"] == "mfa_invalid"
    # 직원·관리자는 승인함을 못 쓴다
    assert c.get("/api/v1/ap/requests").status_code == 403
    assert admin.post(f"/api/v1/ap/requests/{no}/mfa").status_code == 403
    # 로그인 때 2단계 인증을 했어도 승인마다 다시. 다른 건의 번호는 쓸 수 없다
    world["peers"].status[("erp", "150012")] = "잠김"
    t2 = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(world["tok"], deleg),
                     json={"text": "ERP도 잠겼습니다", "proposal": {"kind": "unlock", "system": "erp"}}).json()["turn_id"]
    no2 = press_and_confirm(c, t2).json()["approval_no"]
    it.post(f"/api/v1/ap/requests/{no2}/mfa")
    code_for_2 = last_mail_code()
    r = it.post(f"/api/v1/ap/requests/{no2}/approve", json={"code": good})  # 1번 건의 번호
    assert r.status_code == 401 and r.json()["code"] == "mfa_invalid"
    assert it.post(f"/api/v1/ap/requests/{no}/approve", json={"code": good}).json()["state"] == "승인"
    assert it.post(f"/api/v1/ap/requests/{no}/approve", json={"code": good}).status_code == 409  # 이미 처리됨
    assert it.post(f"/api/v1/ap/requests/{no2}/approve", json={"code": code_for_2}).json()["state"] == "승인"
    with db() as s:
        rows = {x.approval_no: x for x in s.scalars(select(ApRequest))}
        assert rows[no].approver_mfa_at and rows[no2].approver_mfa_at


def test_approve_cancels_when_already_resolved(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    world["peers"].status[("pms", "150012")] = "사용"  # PMS 관리자가 먼저 풀었다
    r = approve(world["itops"], no)
    assert r.status_code == 409 and r.json()["code"] == "already_resolved"
    d = world["itops"].get(f"/api/v1/ap/requests/{no}").json()
    assert d["state"] == "취소" and d["cancel_reason"] == "이미 해결"
    assert events(db, "취소")[-1].result == "이미 해결"
    assert executor.run_once(EXEC_KEY) == [] and world["peers"].exec_calls == []


def test_reject_and_cancel(world, login, client, db):
    c, cid, tid, deleg = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    r = world["itops"].post(f"/api/v1/ap/requests/{no}/reject", json={"note": "본인 확인 필요"})
    assert r.status_code == 200 and r.json()["state"] == "반려"
    assert events(db, "반려")[-1].target == no
    assert world["itops"].post(f"/api/v1/ap/requests/{no}/mfa").status_code == 409
    # 다시 요청하고 이번엔 본인이 취소
    t2 = client.post(f"/agent/v1/conversations/{cid}/reply", headers=bearer(world["tok"], deleg),
                     json={"text": "잠겼습니다", "proposal": {"kind": "unlock", "system": "pms"}}).json()["turn_id"]
    no2 = press_and_confirm(c, t2).json()["approval_no"]
    assert no2 == today_no(2)
    assert c.post(f"/api/v1/hd/requests/{no2}/cancel").json()["state"] == "취소"
    assert events(db, "취소")[-1].actor_id == "150012"
    with db() as s:
        assert ap.notify_pending(s) == 2
    texts = [t["text"] for t in c.get(f"/api/v1/hd/conversations/{cid}").json()["turns"] if t["speaker"] == "허브"]
    assert any("반려" in x for x in texts) and any("취소" in x for x in texts)


def test_expire_and_remind(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    t0 = clock.now()
    with clock.freeze(t0 + timedelta(minutes=31)), db() as s:
        assert ap.expire_and_remind(s) == ([], [no])
    with clock.freeze(t0 + timedelta(minutes=40)), db() as s:
        assert ap.expire_and_remind(s) == ([], [])  # 다시 알림은 한 번
    with clock.freeze(t0 + timedelta(minutes=121)), db() as s:
        assert ap.expire_and_remind(s) == ([no], [])
    assert events(db, "만료")[-1].target == no
    r = world["itops"].post(f"/api/v1/ap/requests/{no}/mfa")
    assert r.status_code == 409
    with db() as s:
        notices = [n.title for n in s.scalars(select(SyNotice).where(SyNotice.kind == "승인대기"))]
        assert len(notices) == 2 and "30분" in notices[1]


def test_expired_on_approve_even_before_job(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    with db() as s:  # 대기 2시간이 지났지만 AP.EXPIRE가 아직 돌지 않았다
        s.scalars(select(ApRequest)).one().expires_at = clock.now() - timedelta(minutes=1)
    r = world["itops"].post(f"/api/v1/ap/requests/{no}/mfa")
    assert r.status_code == 409 and r.json()["code"] == "expired"
    with db() as s:
        assert ap.state_of(s.scalars(select(ApRequest)).one()) == "만료"


# ---------------------------------------------------------------- 승인 실행기


def test_executor_failure_is_not_retried(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    approve(world["itops"], no)
    world["peers"].exec_reply = httpx.Response(500, json={"code": "error", "message": "boom"})
    assert executor.run_once(EXEC_KEY) == [(no, "실행실패")]
    assert executor.run_once(EXEC_KEY) == []
    assert len(world["peers"].exec_calls) == 1
    ev = events(db, "실행실패")[-1]
    assert ev.target == no and ev.result == "error"
    with db() as s:
        r = s.scalars(select(ApRequest)).one()
        assert r.exec_http_status == 500 and json.loads(r.exec_result)["message"] == "boom"
        ap.notify_pending(s)
    with db() as s:
        assert s.scalars(select(SyNotice).where(SyNotice.kind == "실행실패")).one().to_group_cd == "IT-OPS"


def test_executor_wrong_exec_key_fails_without_call(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    approve(world["itops"], no)
    assert executor.run_once("another-wrong-exec-key") == [(no, "실행실패")]
    assert world["peers"].exec_calls == []
    with db() as s:
        assert s.scalars(select(ApRequest)).one().exec_code == "account_unusable"


def test_executor_claims_once(world, login, client, db):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    approve(world["itops"], no)
    with db() as s:
        seq = executor.claim_next(s)
    with db() as s:
        assert executor.claim_next(s) is None  # 이미 실행중
        assert ap.state_of(s.get(ApRequest, seq)) == "실행중"


def test_server_cannot_use_exec_accounts(world, db, monkeypatch, app):
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "hubx-to-pms")).one()
        with pytest.raises(ValueError):
            accounts.sign_key_for_send(a)  # 서버의 HUB_ENC_KEY로는 풀리지 않는다
        with pytest.raises(PermissionError):
            peers.call(s, "hubx-to-pms", "IF-AI-11", "POST", "/if/v1/pms/ai/accounts/150012/unlock")
        with pytest.raises(PermissionError):
            executor.load_exec_account(s, "hub-to-pms")  # 실행기는 읽기 계정을 쓰지 않는다
    # 실행기는 HUB_EXEC_ENC_KEY 없이는 뜨지 않는다
    monkeypatch.delenv("HUB_EXEC_ENC_KEY", raising=False)
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    with pytest.raises(SystemExit, match="HUB_EXEC_ENC_KEY"):
        cli.main(["executor", "--once"])
    # worker·serve는 환경의 실행 키를 지우고 시작한다
    import plant_common.jobs as jobs

    monkeypatch.setenv("HUB_EXEC_ENC_KEY", EXEC_KEY)
    monkeypatch.setattr(jobs, "run_due", lambda: [])
    assert cli.main(["worker", "--once"]) == 0
    import os

    assert "HUB_EXEC_ENC_KEY" not in os.environ
    import uvicorn

    import hub.config as hconfig
    import hub.main as hmain

    monkeypatch.setenv("HUB_EXEC_ENC_KEY", EXEC_KEY)
    seen = {}
    monkeypatch.setattr(hconfig, "load_settings", lambda: app.state.settings)
    monkeypatch.setattr(hmain, "create_app", lambda settings: seen.setdefault("env", os.environ.get("HUB_EXEC_ENC_KEY")))
    monkeypatch.setattr(cli, "record_startup", lambda settings: None)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    assert cli.main(["serve"]) == 0
    assert seen["env"] is None


def test_executor_cli_runs_with_key(world, login, client, db, monkeypatch, app):
    c, _, tid, _ = turn_and_propose(world, login, client)
    no = press_and_confirm(c, tid).json()["approval_no"]
    approve(world["itops"], no)
    monkeypatch.setenv("HUB_EXEC_ENC_KEY", EXEC_KEY)
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    assert cli.main(["executor", "--once"]) == 0
    assert world["peers"].status[("pms", "150012")] == "사용"


def test_mssql_permissions_for_hub_exec():
    sql = "\n".join(cli.MSSQL_PERMISSIONS)
    assert "GRANT UPDATE (state, exec_started_at, exec_at, exec_http_status, exec_code, exec_result) ON dbo.ap_request TO hub_exec" in sql
    assert "GRANT SELECT ON dbo.v_exec_account TO hub_exec" in sql and "GRANT SELECT, INSERT ON dbo.if_log TO hub_exec" in sql
    assert "ON dbo.if_account TO hub_exec" not in sql  # 실행 계정 보기만
    assert "DENY UPDATE, DELETE ON dbo.au_event TO hub_exec" in sql
