"""AI 허브 인터페이스 IF-AI-01·02·11·12 (AI 02 2절, 연동 계약 4.4·6절). PMS에는 IF-AI-03이 없다."""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers
from plant_common.mail import mailer

from pms.modules.gr.models import DvDownloadLog, DvFileVer
from pms.modules.pj.models import PjProject
from pms.modules.sy.models import (
    IfAccount, IfLog, IfOutbox, NtMail, SyAuditLog, SyDownloadLog, SyJob, SyJobRun, SyLoginLog, SyUser,
)

READ, EXEC = "hub-to-pms", "hubx-to-pms"


@pytest.fixture()
def hub(db, client):
    """허브 계정 둘에 키를 발급하고, 서명해서 부르는 함수를 돌려준다."""
    keys = {}
    with db() as s:
        for acc in (READ, EXEC):
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == acc)).one()
            assert code_name(a.peer_system_cd) == "허브" and code_name(a.direction_cd) == "받음"
            keys[acc] = derive_sign_key(accounts.issue_key(a))

    def call(url: str, *, account: str = READ, body: dict | None = None, rid: str | None = None, key=None):
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        h = sign_headers(account, key or keys[account], raw, method=method, url=url, request_id=rid)
        if method == "GET":
            return client.get(url, headers=h)
        return client.post(url, content=raw, headers=h)

    return call


def _action(emp_no, approval="AP-2026-001"):
    return {"approval_no": approval, "approver_emp_no": "120015", "requester_emp_no": emp_no, "reason": "비밀번호를 잊었습니다"}


def _set_status(db, login_id, status, fail=0):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.login_id == login_id)).one()
        u.acct_status_cd = code("1006", status, session=s)
        u.fail_count = fail


# ---------------- 계정·서명·허용 인터페이스 ----------------

def test_hub_accounts_seeded_and_peer_mapping(db):
    from pms.system import peer_of_if

    assert peer_of_if("IF-AI-01") == "허브" and peer_of_if("IF-PMS-01") == "ERP"
    with db() as s:
        rows = {a.account_id: a.allowed_if for a in s.scalars(select(IfAccount))}
        assert code_name(code("1201", "허브", session=s)) == "허브"
    assert rows[READ] == "IF-AI-01,IF-AI-02,IF-AI-04" and rows[EXEC] == "IF-AI-11,IF-AI-12"
    assert not any("IF-AI" in (v or "") for k, v in rows.items() if not k.startswith("hub"))  # 기존 계정에는 없다


def test_signature_and_allowed_interfaces(hub, make_user):
    make_user("kim")
    assert hub("/if/v1/pms/ai/ops-summary").status_code == 200
    r = hub("/if/v1/pms/ai/ops-summary", key=derive_sign_key("wrong-key-0000000000000000"))
    assert r.status_code == 401
    # 실행 계정으로 읽기, 읽기 계정으로 실행을 부르면 403
    assert hub("/if/v1/pms/ai/ops-summary", account=EXEC).status_code == 403
    assert hub("/if/v1/pms/ai/accounts/kim/unlock", body=_action("kim")).status_code == 403
    # 같은 요청 ID는 409
    rid = str(uuid.uuid4())
    assert hub("/if/v1/pms/ai/accounts/kim?req_emp_no=kim", rid=rid).status_code == 200
    r = hub("/if/v1/pms/ai/accounts/kim?req_emp_no=kim", rid=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"


# ---------------- IF-AI-01 ----------------

def test_ops_summary_shape_and_window(hub, admin):
    r = hub("/if/v1/pms/ai/ops-summary")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["system"] == "pms" and set(d) == {"system", "as_of", "window", "sections", "field_kinds"}
    secs = d["sections"]
    assert set(secs) == {"if_queue", "if_log", "jobs", "logins", "access", "mail", "keys"}
    assert "not_recorded" not in secs["access"] and "not_recorded" not in secs["mail"]
    assert secs["access"]["grade4_denied"] == 0 and secs["access"]["grade4_downloaded"] == 0
    assert secs["logins"]["mfa_supported"] is True
    # admin 픽스처의 로그인(2단계 인증 거침)이 관리자 로그인으로 잡힌다
    adm = [i for i in secs["logins"]["items"] if i["kind"] == "관리자로그인"]
    assert adm and adm[0]["user_id"] == "pmsadmin" and adm[0]["mfa"] is True and adm[0]["grade"] == 2 and adm[0]["origin"] == 1
    assert d["field_kinds"]["logins"]["user_id"] == "식별자" and d["field_kinds"]["if_queue"]["last_error"] == "자유글"
    for bad in ("argon2", "pw_hash", "pw_prev", "session_id", "key_enc", "key_hash", "mfa_code"):
        assert bad not in r.text
    # 기간: 48시간 초과·역순은 422 기간초과
    r = hub("/if/v1/pms/ai/ops-summary?since=2026-12-01T00:00:00&until=2026-12-04T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"
    r = hub("/if/v1/pms/ai/ops-summary?since=2026-12-04T00:00:00&until=2026-12-03T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"


def test_ops_summary_grade4_counted_and_secret_free_text_withheld(hub, db):
    now = clock.now()
    with db() as s:
        for key, grade in (("CT-777", "통제기술"), ("SECRET-1", "대외비"), ("PLAIN-1", "사내")):
            s.add(IfOutbox(direction_cd=code("1202", "보냄", session=s), if_no="IF-PMS-05", if_key=key,
                           sec_grade_cd=code("1008", grade, session=s), state_cd=code("1203", "실패", session=s),
                           try_count=3, last_try_at=now, last_error=f"오류 본문 {key}"))
    d = hub("/if/v1/pms/ai/ops-summary").json()
    q = d["sections"]["if_queue"]
    assert q["grade4_count"] == 1 and q["by_state"]["실패"] >= 3
    keys = {i["if_key"]: i for i in q["items"]}
    assert "CT-777" not in keys and "CT-777" not in json.dumps(d, ensure_ascii=False)
    assert keys["SECRET-1"]["last_error"] is None and keys["SECRET-1"]["withheld"] is True and keys["SECRET-1"]["grade"] == 3
    assert keys["PLAIN-1"]["last_error"] == "오류 본문 PLAIN-1" and keys["PLAIN-1"]["withheld"] is False
    assert keys["PLAIN-1"]["origin"] is None  # 원천 표를 모르면 출처를 비운다


def test_ops_summary_access_download_log(hub, db, make_user):
    uid = make_user("dl")
    now = clock.now()
    with db() as s:
        pj = s.scalars(select(PjProject)).first()
        assert pj is not None
        origin = code_name(pj.data_origin_cd)
        for grade, reason in (("통제기술", "통제기술 사유"), ("대외비", "사유 필요"), ("사내", "권한 없음")):
            s.add(SyDownloadLog(downloaded_at=now, user_seq=uid, menu_cd="0601", max_grade_cd=code("1008", grade, session=s),
                                result_cd=code("1015", "거부", session=s), deny_reason=reason, pjt_list=str(pj.pjt_seq),
                                client_ip="10.0.0.7"))
        s.add(SyDownloadLog(downloaded_at=now, user_seq=uid, menu_cd="0601", max_grade_cd=code("1008", "사내", session=s),
                            result_cd=code("1015", "허용", session=s), client_ip="10.0.0.7"))
        ver = s.scalars(select(DvFileVer)).first()
        if ver is not None:  # 대외비 이상 내려받기는 성공만 기록된다
            for grade in ("통제기술", "대외비"):
                s.add(DvDownloadLog(file_ver_seq=ver.file_ver_seq, user_seq=uid, down_at=now,
                                    sec_grade=code("1008", grade, session=s)))
    a = hub("/if/v1/pms/ai/ops-summary").json()["sections"]["access"]
    assert a["denied"] == 3 and a["grade4_denied"] == 1
    reasons = {i["ref_no"] + str(i["grade"]): i for i in a["items"]}
    assert len(a["items"]) == 2 and all(i["grade"] != 4 for i in a["items"])
    secret = next(i for i in a["items"] if i["grade"] == 3)
    assert secret["reason"] is None and secret["withheld"] is True  # 대외비는 자유글을 비운다
    plain = next(i for i in a["items"] if i["grade"] == 2)
    assert plain["reason"] == "권한 없음" and plain["user_id"] == "dl" and plain["client_ip"] == "10.0.0.7"
    assert plain["origin"] == {"자사": 1, "발주처 제공": 2, "라이선서 제공": 3}[origin]  # 프로젝트 표와 조인해 채운 출처
    assert "통제기술 사유" not in json.dumps(a, ensure_ascii=False) and reasons
    if ver is not None:
        assert a["grade4_downloaded"] == 1 and a["secret_downloaded"] == 2


def test_ops_summary_logins_jobs_mail_keys(hub, db, client, make_user):
    make_user("lee")
    for _ in range(5):
        client.post("/api/v1/pms/auth/login", json={"user_id": "lee", "password": "Wrong!pass9"})
    now = clock.now()
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        a.valid_to = clock.today() + timedelta(days=10)
        job = s.scalars(select(SyJob)).first()
        s.add(SyJobRun(job_seq=job.job_seq, run_kind_cd=code("1206", "예약", session=s), base_date=clock.today(),
                       started_at=now, pms_result_cd=code("1205", "실패", session=s), pms_detail="작업 오류 글"))
        u = s.scalars(select(SyUser).where(SyUser.login_id == "lee")).one()
        s.add(NtMail(recipient_seq=u.user_seq, to_addr="lee@example.invalid", mail_group_cd=code("1103", "단독", session=s),
                     base_date=clock.today(), subject="제목 글", body_html="x", item_count=1,
                     status_cd=code("1104", "실패", session=s), try_count=1, last_error="SMTPError", queued_at=now))
    d = hub("/if/v1/pms/ai/ops-summary").json()["sections"]
    logins = d["logins"]
    assert logins["failed_logins"] >= 5 and logins["fail_top"][0]["user_id"] == "lee" and logins["fail_top"][0]["count"] >= 5
    assert logins["locked_accounts"] == 1 and logins["locked"][0]["user_id"] == "lee" and logins["locked"][0]["locked_at"]
    assert d["keys"]["items"] and [(i["account_id"], i["days_left"]) for i in d["keys"]["items"]] == [("erp-to-pms", 10)]
    assert d["jobs"]["failed"] == 1 and d["jobs"]["items"][0]["message"] == "작업 오류 글"
    assert d["mail"]["failed"] == 1 and d["mail"]["items"][0]["to_addr"] == "lee@example.invalid"
    assert d["mail"]["items"][0]["error"] == "SMTPError"
    with db() as s:
        assert s.scalars(select(SyLoginLog).where(SyLoginLog.login_id == "lee")).first() is not None


# ---------------- IF-AI-02 ----------------

def test_account_status(hub, make_user, db):
    make_user("park", kind="협력업체")
    _set_status(db, "park", "잠김", 5)
    r = hub("/if/v1/pms/ai/accounts/park?req_emp_no=park")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["exists"] is True and d["user_id"] == "park" and d["status"] == "잠김" and d["status_raw"] == "잠김"
    assert d["fail_count"] == 5 and d["external"] is True and d["grade"] == 2 and d["pw_expires_at"]
    assert isinstance(d["groups"], list) and d["mfa_target"] in (True, False) and "employment" not in d
    assert d["field_kinds"]["user_id"] == "식별자"
    for bad in ("pw_hash", "argon2"):
        assert bad not in r.text
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-02").order_by(IfLog.log_seq.desc())).first()
        assert log.if_key == "park:park" and log.http_status == 200
    r = hub("/if/v1/pms/ai/accounts/park?req_emp_no=other")
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    d = hub("/if/v1/pms/ai/accounts/NOBODY?req_emp_no=NOBODY").json()
    assert d["exists"] is False and d["status"] == "없음"


# ---------------- IF-AI-04 ----------------

RETIRED_URL = "/if/v1/pms/ai/accounts/retired"


def test_retired_accounts_status_values_and_order(hub, make_user, db):
    for n in ("a1", "a2", "a3"):
        make_user(n)
    _set_status(db, "a2", "잠김", 5)
    _set_status(db, "a3", "중지")
    r = hub(RETIRED_URL, body={"emp_nos": ["a3", "NOPE", "a1", "a2", "a3"]})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["emp_no"] for i in items] == ["a3", "NOPE", "a1", "a2"]  # 요청 순서, 중복 제거
    by = {i["emp_no"]: i for i in items}
    assert (by["a1"]["exists"], by["a1"]["status"]) == (True, "사용")
    assert (by["a2"]["exists"], by["a2"]["status"]) == (True, "잠김")
    assert (by["a3"]["exists"], by["a3"]["status"]) == (True, "중지")
    assert by["NOPE"] == {"emp_no": "NOPE", "exists": False, "status": None, "last_login_at": None}
    assert set(by["a1"]) == {"emp_no", "exists", "status", "last_login_at"}  # 이름·그룹 등은 없다
    assert "user_name" not in r.text and "groups" not in r.text


def test_retired_accounts_last_login_and_log(hub, make_user, db):
    make_user("b1")
    t = clock.now().replace(microsecond=0)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "b1")).one().last_login_at = t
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


# ---------------- IF-AI-01 biz_total ----------------

def test_ops_summary_biz_total_excludes_if_ai(hub, db):
    now = clock.now()
    with db() as s:
        for no in ("IF-PMS-05", "IF-AI-04"):
            s.add(IfLog(direction_cd=code("1202", "받음", session=s), if_no=no, if_key="x", http_status=200, started_at=now,
                        ended_at=now, elapsed_ms=1, created_at=now))
    until = (now + timedelta(minutes=5)).isoformat()
    lg = hub(f"/if/v1/pms/ai/ops-summary?until={until}").json()["sections"]["if_log"]
    assert lg["biz_total"] == 1 and lg["total"] == 2  # total은 그대로, 업무 연동만 biz_total


# ---------------- IF-AI-11 ----------------

def test_unlock(hub, db, make_user):
    make_user("jung")
    _set_status(db, "jung", "잠김", 5)
    r = hub("/if/v1/pms/ai/accounts/jung/unlock", account=EXEC, body=_action("jung"))
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "ok" and r.json()["status_before"] == "잠김" and r.json()["status_after"] == "사용"
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.login_id == "jung")).one()
        assert code_name(u.acct_status_cd) == "사용" and u.fail_count == 0
        lg = s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "sy_user", SyAuditLog.target_seq == u.user_seq,
                                                SyAuditLog.event_cd == code("1014", "계정상태변경", session=s))
                       .order_by(SyAuditLog.audit_seq.desc())).first()
        assert lg.actor_label == "연동:hubx-to-pms(승인 AP-2026-001)" and lg.actor_kind == "연동"
        assert "120015" in lg.reason and json.loads(lg.after_val) == {"acct_status": "사용"}
        assert s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-11")).one().if_key == "AP-2026-001"
    r = hub("/if/v1/pms/ai/accounts/jung/unlock", account=EXEC, body=_action("jung", "AP-2026-002"))
    assert r.status_code == 409 and r.json()["code"] == "not_locked"
    r = hub("/if/v1/pms/ai/accounts/jung/unlock", account=EXEC, body=_action("other", "AP-2026-003"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"


def test_unlock_admin_refused(hub, db, make_user):
    make_user("boss", groups=["SYSADMIN"])
    _set_status(db, "boss", "잠김", 5)
    _set_status(db, "pmsadmin", "잠김", 5)
    for who in ("boss", "pmsadmin"):
        r = hub(f"/if/v1/pms/ai/accounts/{who}/unlock", account=EXEC, body=_action(who, f"AP-{who}"))
        assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.login_id == "boss")).one().acct_status_cd) == "잠김"


# ---------------- IF-AI-12 ----------------

def test_password_reset_mails_temp_password_not_in_response(hub, db, make_user):
    make_user("yoon", email="yoonsj@example.com")
    _set_status(db, "yoon", "잠김", 5)
    before = len(mailer().sent)
    r = hub("/if/v1/pms/ai/accounts/yoon/password-reset", account=EXEC, body=_action("yoon"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["result"] == "ok" and d["method"] == "임시비밀번호" and d["mailed_to"] == "yo***@example.com"
    sent = mailer().sent[before:]
    assert len(sent) == 1 and sent[0].to == "yoonsj@example.com"
    pw = sent[0].body.split("임시 비밀번호: ")[1].splitlines()[0]
    assert pw and pw not in r.text
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.login_id == "yoon")).one()
        assert code_name(u.acct_status_cd) == "사용" and code_name(u.pw_type_cd) == "임시" and u.fail_count == 0
        audits = list(s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "sy_user",
                                                         SyAuditLog.target_seq == u.user_seq)))
        reset = [a for a in audits if code_name(a.event_cd) == "비밀번호초기화"]
        assert reset and reset[-1].actor_label == "연동:hubx-to-pms(승인 AP-2026-001)" and "120015" in reset[-1].reason
        assert any(code_name(a.event_cd) == "계정상태변경" and a.actor_label.startswith("연동:hubx-to-pms") for a in audits)
        for a in audits:
            assert pw not in f"{a.before_val}{a.after_val}{a.reason}"
        for m in s.scalars(select(NtMail)):
            assert pw not in m.body_html
        for lg in s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-12")):
            assert pw not in (lg.body or "") and pw not in (lg.pms_detail or "")


def test_password_reset_refusals(hub, db, make_user):
    make_user("nomail")
    make_user("stop")
    make_user("root", groups=["SYSADMIN"])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "nomail")).one().email = None
    _set_status(db, "stop", "중지")
    r = hub("/if/v1/pms/ai/accounts/nomail/password-reset", account=EXEC, body=_action("nomail", "AP-1"))
    assert r.status_code == 422 and r.json()["code"] == "메일없음"
    r = hub("/if/v1/pms/ai/accounts/stop/password-reset", account=EXEC, body=_action("stop", "AP-2"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/pms/ai/accounts/root/password-reset", account=EXEC, body=_action("root", "AP-3"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/pms/ai/accounts/NOBODY/password-reset", account=EXEC, body=_action("NOBODY", "AP-4"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/pms/ai/accounts/stop/password-reset", account=EXEC, body=_action("root", "AP-5"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
