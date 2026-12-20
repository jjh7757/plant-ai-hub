"""AI 허브 인터페이스 IF-AI-01·02·11·12 (AI 02 2절, 연동 계약 4.4·6절). 그룹웨어에는 IF-AI-03이 없다."""

import importlib
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.mail import mailer

from gw.modules.ifm.models import IfAccount, IfLog, IfOutbox
from gw.modules.nt.models import NtMail
from gw.modules.sy.models import (
    SyAccountChangeLog, SyAttachFile, SyAttachGroup, SyAttachViewLog, SyUser,
)

from tests.ifhelp import issue_key, signed_get, signed_post

READ, EXEC = "hub-to-gw", "hubx-to-gw"


@pytest.fixture(autouse=True)
def _ai_registered():
    """ifm 시험의 레지스트리 복원이 앞서 등록된 수신 주소를 지울 수 있다. 그때는 다시 등록한다(ex 시험 conftest와 같은 방식)."""
    from gw.modules.ifm import inbound
    from gw.modules.sy.interfaces import ai as ai_if

    if ("GET", "/gw/ai/ops-summary") not in inbound.ENDPOINTS:
        importlib.reload(ai_if)


@pytest.fixture()
def hub(app, client):
    """서명해서 부르는 함수. GET이면 쿼리를 주소에서 떼어 보낸다."""

    def call(path: str, *, account: str = READ, body: dict | None = None, rid: str | None = None, key=None):
        if body is not None:
            return signed_post(client, path, body, account=account, request_id=rid, key=key)
        p, _, q = path.partition("?")
        params = dict(x.split("=", 1) for x in q.split("&")) if q else None
        return signed_get(client, p, params, account=account, request_id=rid, key=key)

    return call


def _action(emp_no, approval="AP-2026-001"):
    return {"approval_no": approval, "approver_emp_no": "EIT01", "requester_emp_no": emp_no, "reason": "비밀번호를 잊었습니다"}


def _lock(db, user_id, fail=5):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        u.prev_status = u.user_status
        u.user_status = code("1501", "잠김")
        u.fail_count = fail


def _status(db, user_id):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        return code_name(u.user_status), u.fail_count


# ---------------- 계정·서명·허용 인터페이스 ----------------

def test_hub_accounts_seeded_and_peer_mapping(db):
    from gw.system import peer_of_if

    assert peer_of_if("IF-AI-01") == "허브" and peer_of_if("IF-GW-01") == "ERP"
    with db() as s:
        rows = {a.account_id: a for a in s.scalars(select(IfAccount))}
    assert rows[READ].allowed_if == "IF-AI-01,IF-AI-02,IF-AI-04" and rows[EXEC].allowed_if == "IF-AI-11,IF-AI-12"
    for acc in (READ, EXEC):
        assert code_name(rows[acc].peer_system) == "허브" and code_name(rows[acc].direction) == "받음"
    # 기존 시스템 사이 계정에는 IF-AI가 없다
    assert not any("IF-AI" in a.allowed_if for k, a in rows.items() if not k.startswith("hub"))


def test_signature_and_allowed_interfaces(hub, make_user):
    make_user("kim")
    assert hub("/gw/ai/ops-summary").status_code == 200
    # 서명이 틀리면 401(같은 문구)
    r = hub("/gw/ai/ops-summary", key="wrong-key-0000000000000000")
    assert r.status_code == 401
    # 실행 계정으로 읽기, 읽기 계정으로 실행을 부르면 403
    assert hub("/gw/ai/ops-summary", account=EXEC).status_code == 403
    assert hub("/gw/ai/accounts/kim/unlock", body=_action("kim")).status_code == 403
    # 기존 계정(erp-to-gw)으로는 IF-AI를 못 부른다
    assert hub("/gw/ai/ops-summary", account="erp-to-gw").status_code == 403
    # 같은 요청 ID는 409
    rid = str(uuid.uuid4())
    assert hub("/gw/ai/accounts/kim?req_emp_no=kim", rid=rid).status_code == 200
    r = hub("/gw/ai/accounts/kim?req_emp_no=kim", rid=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"


# ---------------- IF-AI-01 ----------------

def test_ops_summary_shape_and_window(hub, admin):
    r = hub("/gw/ai/ops-summary")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["system"] == "gw" and set(d) == {"system", "as_of", "window", "sections", "field_kinds"}
    secs = d["sections"]
    assert set(secs) == {"if_queue", "if_log", "jobs", "logins", "access", "mail", "keys"}
    assert "not_recorded" not in secs["access"] and "not_recorded" not in secs["mail"]
    assert secs["logins"]["mfa_supported"] is True
    # admin 픽스처의 로그인(gwadmin, 2단계 인증 거침)이 관리자 로그인으로 잡힌다
    adm = [i for i in secs["logins"]["items"] if i["kind"] == "관리자로그인"]
    assert adm and adm[0]["user_id"] == "gwadmin" and adm[0]["grade"] == 2 and adm[0]["origin"] == 1
    assert d["field_kinds"]["logins"]["user_id"] == "식별자" and d["field_kinds"]["if_queue"]["last_error"] == "자유글"
    assert d["field_kinds"]["access"]["deny_reason"] == "자유글" and d["field_kinds"]["mail"]["to_addr"] == "식별자"
    for bad in ("argon2", "pw_hash", "session_hash", "key_enc", "code_hash", "token_hash"):
        assert bad not in r.text
    # 기간: 48시간 초과·역순은 422 기간초과
    r = hub("/gw/ai/ops-summary?since=2026-12-01T00:00:00&until=2026-12-04T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"
    r = hub("/gw/ai/ops-summary?since=2026-12-04T00:00:00&until=2026-12-03T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"


def test_ops_summary_queue_grade_rules(hub, db):
    from gw.core import if_enqueue

    with db() as s:
        for key, grade in (("CT-777", "통제기술"), ("SECRET-1", "대외비"), ("PLAIN-1", "사내")):
            oid = if_enqueue("IF-GW-03", f"doc:{key}", {"k": key}, sec_grade=code("1508", grade), session=s)
            row = s.get(IfOutbox, oid) if isinstance(oid, int) else oid
            row.state = code("1514", "실패")
            row.last_error = f"오류 본문 {key}"
    d = hub("/gw/ai/ops-summary").json()
    q = d["sections"]["if_queue"]
    assert q["grade4_count"] == 1 and q["by_state"]["실패"] == 3
    keys = {i["if_key"]: i for i in q["items"]}
    assert "doc:CT-777" not in keys and "CT-777" not in json.dumps(d, ensure_ascii=False)
    assert keys["doc:SECRET-1"]["last_error"] is None and keys["doc:SECRET-1"]["withheld"] is True
    assert keys["doc:PLAIN-1"]["last_error"] == "오류 본문 PLAIN-1" and keys["doc:PLAIN-1"]["withheld"] is False
    assert keys["doc:PLAIN-1"]["peer_system"] == "ERP"


def test_ops_summary_logins_failures_locked_and_keys(hub, db, client, make_user):
    make_user("lee")
    for _ in range(5):
        client.post("/api/v1/gw/auth/login", json={"user_id": "lee", "password": "Wrong!pass9"})
    client.post("/api/v1/gw/auth/login", json={"user_id": "Wrong-Pass-As-Id", "password": "x"})
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        a.valid_to = clock.today() + timedelta(days=10)
    d = hub("/gw/ai/ops-summary").json()
    logins = d["sections"]["logins"]
    assert logins["failed_logins"] >= 6 and logins["fail_top"][0]["user_id"] == "lee" and logins["fail_top"][0]["count"] >= 5
    assert logins["locked_accounts"] == 1 and logins["locked"][0]["user_id"] == "lee" and logins["locked"][0]["locked_at"]
    assert "Wrong-Pass-As-Id" not in json.dumps(d, ensure_ascii=False)  # 없는 사용자의 입력값은 싣지 않는다
    k = d["sections"]["keys"]["items"]
    assert ("gw-to-erp", 10) in [(i["account_id"], i["days_left"]) for i in k]


def test_ops_summary_access_grade_split_and_origin(hub, db, make_user):
    u = make_user("seo")
    now = clock.now()
    with db() as s:
        def attach(grade, origin, serl=1):
            g = SyAttachGroup(owner_doc="03", sec_grade=code("1508", grade), data_origin=code("1509", origin))
            s.add(g)
            s.flush()
            s.add(SyAttachFile(attach_group_seq=g.attach_group_seq, serl=serl, file_name="a.pdf", file_size=10,
                               sec_grade=code("1508", grade), data_origin=code("1509", origin)))
            s.flush()
            return g.attach_group_seq

        def view(g, grade, result, reason=None):
            s.add(SyAttachViewLog(viewed_at=now, user_seq=u.user_seq, attach_group_seq=g, serl=1,
                                  sec_grade=code("1508", grade), result=code("1513", result), deny_reason=reason,
                                  client_ip="10.0.0.5"))

        g_secret, g_ctl, g_int = attach("대외비", "발주처 제공"), attach("통제기술", "자사"), attach("사내", "자사")
        view(g_secret, "대외비", "거부", "등급 자격 없음 SECRET-WORDS")
        view(g_ctl, "통제기술", "거부", "CTL-WORDS")
        view(g_ctl, "통제기술", "내려받기")
        view(g_ctl, "통제기술", "화면보기")
        view(g_int, "사내", "내려받기")
        view(g_int, "사내", "거부", "사유 INT-WORDS")
    d = hub("/gw/ai/ops-summary").json()
    acc = d["sections"]["access"]
    assert acc["denied"] == 3 and acc["grade4_denied"] == 1 and acc["grade4_downloaded"] == 2
    text = json.dumps(d, ensure_ascii=False)
    assert "CTL-WORDS" not in text and f'"attach_group_seq": {g_ctl}' not in text  # 통제기술은 항목·자료 번호가 없다
    items = {i["attach_group_seq"]: i for i in acc["items"]}
    assert set(items) == {g_secret, g_int}
    assert items[g_secret]["deny_reason"] is None and items[g_secret]["withheld"] is True
    assert items[g_secret]["origin"] == 2 and items[g_secret]["grade"] == 3
    assert items[g_int]["deny_reason"] == "사유 INT-WORDS" and items[g_int]["origin"] == 1
    assert items[g_int]["user_id"] == "seo" and items[g_int]["owner_doc"] == "03" and items[g_int]["client_ip"] == "10.0.0.5"


def test_ops_summary_mail_failures(hub, db, make_user):
    u = make_user("mailee")
    now = clock.now()
    with db() as s:
        for st, subj in (("발송", "정상"), ("실패", "실패한 메일 제목"), ("기록만", "기록만")):
            s.add(NtMail(recipient_user_seq=u.user_seq, to_addr="mailee@example.local", mail_group=code("1523", "단독"),
                         base_date=now.date(), subject=subj, body_html="x", item_count=1, status=code("1524", st),
                         try_count=3 if st == "실패" else 1, last_error="SMTP 거절" if st == "실패" else None,
                         queued_at=now))
    m = hub("/gw/ai/ops-summary").json()["sections"]["mail"]
    assert (m["sent"], m["failed"], m["log_only"]) == (1, 1, 1)
    assert len(m["items"]) == 1 and m["items"][0]["subject"] == "실패한 메일 제목" and m["items"][0]["last_error"] == "SMTP 거절"
    assert m["items"][0]["to_addr"] == "mailee@example.local"


# ---------------- IF-AI-02 ----------------

def test_account_status(hub, make_user, db):
    make_user("park")
    make_user("outsider", ext=True)
    _lock(db, "park", 5)
    r = hub("/gw/ai/accounts/park?req_emp_no=park")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["exists"] is True and d["user_id"] == "park" and d["status"] == "잠김" and d["status_raw"] == "잠김"
    assert d["fail_count"] == 5 and d["external"] is False and d["grade"] == 2
    assert d["pw_expires_at"] and d["mfa_target"] in (True, False) and isinstance(d["groups"], list)
    assert d["field_kinds"]["user_id"] == "식별자"
    assert "employment" not in d and "pw_hash" not in r.text
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-02").order_by(IfLog.log_seq.desc())).first()
        assert log.if_key == "park:park" and log.http_status == 200
    # 요청자와 대상이 다르면 422 대상불일치
    r = hub("/gw/ai/accounts/park?req_emp_no=other")
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    # 사원은 있으나 계정이 없으면 exists false, 없음
    d = hub("/gw/ai/accounts/outsider?req_emp_no=outsider").json()
    assert d["exists"] is False and d["status"] == "없음" and d["employee_exists"] is True
    d = hub("/gw/ai/accounts/nobody?req_emp_no=nobody").json()
    assert d["exists"] is False and d["employee_exists"] is False and d["status"] == "없음"


RETIRED_URL = "/gw/ai/accounts/retired"


def test_retired_accounts_status_values_and_order(hub, make_user, db):
    make_user("a1")
    make_user("a2")
    make_user("a3", status="영구중지")
    make_user("outsider", ext=True)  # 사원은 있으나 계정이 없다
    _lock(db, "a2", 5)
    r = hub(RETIRED_URL, body={"emp_nos": ["a3", "NOPE", "a1", "a2", "a3", "outsider"]})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["emp_no"] for i in items] == ["a3", "NOPE", "a1", "a2", "outsider"]  # 요청 순서, 중복 제거
    by = {i["emp_no"]: i for i in items}
    assert (by["a1"]["exists"], by["a1"]["status"]) == (True, "사용")
    assert (by["a2"]["exists"], by["a2"]["status"]) == (True, "잠김")
    assert (by["a3"]["exists"], by["a3"]["status"]) == (True, "중지")
    assert by["NOPE"] == {"emp_no": "NOPE", "exists": False, "status": None, "last_login_at": None}
    assert by["outsider"]["exists"] is False and by["outsider"]["status"] is None
    assert set(by["a1"]) == {"emp_no", "exists", "status", "last_login_at"}  # 이름·그룹 등은 없다
    assert "emp_name" not in r.text and "groups" not in r.text


def test_retired_accounts_last_login_and_log(hub, make_user, db):
    make_user("b1")
    t = clock.now().replace(microsecond=0)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "b1")).one().last_login_at = t
    d = hub(RETIRED_URL, body={"emp_nos": ["b1"]}).json()
    assert d["items"][0]["last_login_at"] == t.isoformat()
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-04").order_by(IfLog.log_seq.desc())).first()
        assert log is not None and log.http_status == 200 and log.account_id == READ


def test_retired_accounts_limits_and_account(hub):
    assert hub(RETIRED_URL, body={"emp_nos": [f"E{i}" for i in range(200)]}).status_code == 200
    for bad in ({"emp_nos": [f"E{i}" for i in range(201)]}, {"emp_nos": []}, {"emp_nos": "a1"}, {"emp_nos": [None]},
                {"emp_nos": [""]}, {}):
        r = hub(RETIRED_URL, body=bad)
        assert r.status_code == 422, (bad, r.text)
    # 허용 목록에 IF-AI-04가 없는 계정(실행 계정)은 403
    assert hub(RETIRED_URL, account=EXEC, body={"emp_nos": ["a1"]}).status_code == 403


def test_ops_summary_biz_total_excludes_if_ai(hub, db):
    now = clock.now()
    with db() as s:
        for no in ("IF-GW-03", "IF-AI-04"):
            s.add(IfLog(direction=code("1515", "받음", session=s), if_no=no, if_key="x", http_status=200, started_at=now,
                        ended_at=now, elapsed_ms=1, agent_result=code("1517", "성공", session=s)))
    until = (now + timedelta(minutes=5)).isoformat()
    lg = hub(f"/gw/ai/ops-summary?until={until}").json()["sections"]["if_log"]
    assert lg["biz_total"] == 1 and lg["total"] == 2  # total은 그대로, 업무 연동만 biz_total


def test_account_status_mapping(hub, make_user, db):
    make_user("a1")
    make_user("a2", status="기간사용")
    make_user("a3", status="휴면")
    make_user("a4", status="영구중지")
    got = {u: hub(f"/gw/ai/accounts/{u}?req_emp_no={u}").json() for u in ("a1", "a2", "a3", "a4")}
    assert [(got[u]["status"], got[u]["status_raw"]) for u in ("a1", "a2", "a3", "a4")] == [
        ("사용", "영구사용"), ("사용", "기간사용"), ("휴면", "휴면"), ("중지", "영구중지")]


# ---------------- IF-AI-11 ----------------

def test_unlock(hub, db, make_user):
    make_user("jung")
    _lock(db, "jung", 5)
    r = hub("/gw/ai/accounts/jung/unlock", account=EXEC, body=_action("jung"))
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "status_before": "잠김", "status_after": "사용",
                        "status_before_raw": "잠김", "status_after_raw": "영구사용"}
    assert _status(db, "jung") == ("영구사용", 0)
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "jung")).one()
        lg = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq,
                                                        SyAccountChangeLog.work_kind == code("1506", "상태변경"))
                       .order_by(SyAccountChangeLog.log_seq.desc())).first()
        detail = json.loads(lg.detail)
        assert detail["by"] == "연동:hubx-to-gw(승인 AP-2026-001)" and detail["approver_emp_no"] == "EIT01"
        assert detail["user_status"] == ["잠김", "영구사용"] and lg.actor_user_seq is None
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-11")).one()
        assert log.if_key == "AP-2026-001"
    # 다시 부르면 잠김이 아니라 409 not_locked
    r = hub("/gw/ai/accounts/jung/unlock", account=EXEC, body=_action("jung", "AP-2026-002"))
    assert r.status_code == 409 and r.json()["code"] == "not_locked"
    # 대상불일치
    r = hub("/gw/ai/accounts/jung/unlock", account=EXEC, body=_action("other", "AP-2026-003"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"


def test_unlock_period_user_and_admin_refused(hub, db, make_user):
    make_user("han")
    make_user("boss", groups=["SYSADMIN"])
    make_user("aud", groups=["AUDIT"])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "han")).one().use_to = clock.today() + timedelta(days=90)
    for uid in ("han", "boss", "aud"):
        _lock(db, uid)
    r = hub("/gw/ai/accounts/han/unlock", account=EXEC, body=_action("han"))
    assert r.status_code == 200 and r.json()["status_after_raw"] == "기간사용"
    for i, uid in enumerate(("boss", "aud")):
        r = hub(f"/gw/ai/accounts/{uid}/unlock", account=EXEC, body=_action(uid, f"AP-9{i}"))
        assert r.status_code == 409 and r.json()["code"] == "not_allowed"
        assert _status(db, uid)[0] == "잠김"


def test_unlock_superuser_refused(hub, db, make_user):
    make_user("sup")
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "sup")).one()
        u.is_super = True
    _lock(db, "sup")
    r = hub("/gw/ai/accounts/sup/unlock", account=EXEC, body=_action("sup"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"


# ---------------- IF-AI-12 (설정 링크) ----------------

def test_password_reset_sends_setup_link_not_in_response(hub, db, make_user, setup_token):
    make_user("yoon", email="yoonsj@example.com")
    _lock(db, "yoon")
    before = len(mailer().sent)
    r = hub("/gw/ai/accounts/yoon/password-reset", account=EXEC, body=_action("yoon"))
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "method": "설정링크", "mailed_to": "yo***@example.com",
                        "status_before": "잠김", "status_after": "사용"}
    sent = mailer().sent[before:]
    assert len(sent) == 1 and sent[0].to == "yoonsj@example.com"
    token = setup_token("yoonsj@example.com")
    assert token and token not in r.text and "/setup#" not in r.text
    assert _status(db, "yoon") == ("영구사용", 0)  # 잠겼으면 함께 푼다
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "yoon")).one()
        logs = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq)).all()
        link = [lg for lg in logs if code_name(lg.work_kind) == "설정링크발송"]
        assert len(link) == 1
        d = json.loads(link[0].detail)
        assert d["by"] == "연동:hubx-to-gw(승인 AP-2026-001)" and d["approver_emp_no"] == "EIT01" and d["sent_to"] == "yo***@example.com"
        assert all(token not in (lg.detail or "") for lg in logs)
        for lg in s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-12")):
            assert token not in (lg.body or "") and token not in (lg.resp_summary or "") and token not in (lg.gw_detail or "")
        for m in s.scalars(select(NtMail)):
            assert token not in m.body_html


def test_password_reset_link_works_and_active_user_not_unlocked(hub, db, make_user, client, setup_token):
    make_user("kang", email="kang@example.com")
    r = hub("/gw/ai/accounts/kang/password-reset", account=EXEC, body=_action("kang"))
    assert r.status_code == 200 and r.json()["status_before"] == "사용" and r.json()["status_after"] == "사용"
    token = setup_token("kang@example.com")
    r = client.post("/api/v1/gw/auth/setup", json={"token": token, "new_password": "Brand!New2027x"})
    assert r.status_code == 200, r.text


def test_password_reset_refusals(hub, db, make_user):
    make_user("nomail", email="")
    make_user("stop", status="영구중지")
    make_user("sleep", status="휴면")
    make_user("root", groups=["SYSADMIN"])
    make_user("gone", work_status="퇴직")
    r = hub("/gw/ai/accounts/nomail/password-reset", account=EXEC, body=_action("nomail", "AP-1"))
    assert r.status_code == 422 and r.json()["code"] == "메일없음"
    for i, uid in enumerate(("stop", "sleep", "root", "gone", "nobody")):
        r = hub(f"/gw/ai/accounts/{uid}/password-reset", account=EXEC, body=_action(uid, f"AP-2{i}"))
        assert r.status_code == 409 and r.json()["code"] == "not_allowed", uid
    r = hub("/gw/ai/accounts/stop/password-reset", account=EXEC, body=_action("root", "AP-5"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    assert not mailer().sent or all("/setup#" not in m.body for m in mailer().sent)


def test_unlock_data_change_log_actor(hub, db, make_user):
    """변경 이력(`sy_data_change_log`)을 남기는 표라면 행위자는 `연동:hubx-to-gw`다."""
    from gw.modules.sy.models import SyDataChangeLog

    make_user("hist")
    _lock(db, "hist")
    assert hub("/gw/ai/accounts/hist/unlock", account=EXEC, body=_action("hist")).status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "hist")).one()
        rows = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_user",
                                                       SyDataChangeLog.row_key == str(u.user_seq))).all()
        assert all(r.actor_label == "연동:hubx-to-gw" for r in rows)
