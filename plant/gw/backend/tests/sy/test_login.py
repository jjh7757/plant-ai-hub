"""로그인·세션·2단계 인증·비밀번호 (01 7.3절, 5.1·5.6절, 4.4절 돌아가기)와 `/auth/me`·메뉴."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock, mail
from plant_common.codes import code, code_name
from plant_common.security import hash_password, verify_password

from gw import core
from gw.modules.sy import services
from gw.modules.sy.models import SyAccountChangeLog, SyLoginLog, SyMfaChallenge, SyPwHistory, SySession, SyUser
from tests.conftest import ADMIN_ID, ADMIN_PASSWORD, PASSWORD, do_login

BASE = "/api/v1/gw/auth"
FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."


def _login(c, user_id, password=PASSWORD):
    return c.post(f"{BASE}/login", json={"user_id": user_id, "password": password})


def _user(s, user_id):
    return s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()


def _results(s):
    return [code_name(r.result) for r in s.scalars(select(SyLoginLog).order_by(SyLoginLog.log_seq))]


T0 = datetime(2026, 12, 9, 10, 0, 0)


# ---------------------------------------------------------------- 7.3 성공 경로


def test_login_success_73(app, db, client, make_user):  # 7.3 7번: 세션, 로그인 기록, 실패 0, last_login_at, 쿠키 속성
    u = make_user("u1")
    with db() as s:
        _user(s, "u1").fail_count = 2
    r = _login(client, "u1")
    assert r.status_code == 200
    d = r.json()
    assert d["next"] == "done" and d["csrf_token"] and d["user"]["user_id"] == "u1" and d["user"]["emp_no"] == "u1"
    assert d["user"]["rank_nm"] == "사원" and d["user"]["dept_cd"] == "TD1" and d["user"]["dept_nm"] == "시험부서 TD1"
    cookie = r.headers["set-cookie"].lower()
    assert "gw_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie  # SameSite=Lax(7.3절)
    with db() as s:
        user = _user(s, "u1")
        assert user.fail_count == 0 and user.last_login_at is not None
        sess = s.scalars(select(SySession)).one()
        assert sess.user_seq == u.user_seq and sess.mfa_at is None and sess.ended_at is None
        raw = client.cookies.get("gw_session")
        assert sess.session_hash != raw and len(sess.session_hash) == 64  # 해시만 둔다
        assert _results(s) == ["성공"]


def test_session_cookie_is_secure_when_configured(tmp_path):  # 7.3: Secure 쿠키는 설정으로(GW_SECURE_COOKIE)
    from plant_common.db import Database
    from gw.config import Settings
    from gw.main import create_app

    app = create_app(Settings(database_url="sqlite://", secret_key="k", enc_key="e", admin_password="x", secure_cookie=True,
                              attach_dir="", mail_log=""), Database("sqlite://"))
    sa = app.state.session_auth
    assert sa.secure_cookie is True and sa.cookie_name == "gw_session"


def test_login_failures_use_one_message_and_log_results_73(app, db, client, make_user):  # 7.3 1~4번 + 5.1: 실패 문구는 하나, 기록은 결과별
    make_user("ok1")
    make_user("stopped", status="영구중지")
    make_user("leave", work_status="휴직")
    make_user("expired", status="기간사용", use_to=clock.today() - timedelta(days=1))
    make_user("ext1", ext=True)
    cases = [("nobody", PASSWORD, "없는사용자"), ("SYSTEM", PASSWORD, "없는사용자"), ("SYSTEM-ERP", "x", "없는사용자"),
             ("stopped", PASSWORD, "사용불가상태"), ("leave", PASSWORD, "사용불가상태"), ("expired", PASSWORD, "사용불가상태"),
             ("ok1", "wrong-password1!", "비밀번호오류")]
    for uid, pw, _ in cases:
        r = _login(client, uid, pw)
        assert r.status_code == 401 and r.json()["message"] == FAIL and r.json()["code"] == "unauthenticated", uid
    assert _login(client, "ext1").status_code == 401  # 외부직원은 계정이 없다
    with db() as s:
        assert _results(s) == [c[2] for c in cases] + ["없는사용자"]
        assert s.scalars(select(SySession)).first() is None  # 세션은 열리지 않았다


def test_password_not_set_gives_code_but_same_message_51_73(app, db, client, make_user):  # 5.1·7.3 2번: 비밀번호미설정 → 같은 문구 + code
    make_user("new1", unset=True)
    r = _login(client, "new1", "anything1!")
    assert r.status_code == 401 and r.json()["message"] == FAIL and r.json()["code"] == "password_not_set"
    with db() as s:
        assert _results(s) == ["비밀번호미설정"]


def test_lock_after_five_failures_73_4(app, db, client, make_user):  # 7.3 4번: 5번 틀리면 잠김, 앞 상태 보관, SY-ACCOUNT-LOCKED
    make_user("u1")
    locked_calls = []
    services.ACCOUNT_LOCKED_LISTENERS.append(lambda s, u: locked_calls.append(u.user_id))
    try:
        for _ in range(4):
            assert _login(client, "u1", "bad-pass-1!").status_code == 401
        with db() as s:
            assert _user(s, "u1").fail_count == 4 and code_name(_user(s, "u1").user_status) == "영구사용"
        assert _login(client, "u1", "bad-pass-1!").status_code == 401  # 5번째
        with db() as s:
            u = _user(s, "u1")
            assert code_name(u.user_status) == "잠김" and code_name(u.prev_status) == "영구사용" and u.fail_count == 5
            assert _results(s)[-1] == "잠김"
            kinds = [code_name(a.work_kind) for a in s.scalars(select(SyAccountChangeLog).order_by(SyAccountChangeLog.log_seq))]
            assert kinds.count("로그인실패") == 5 and kinds[-1] == "상태변경"
        assert locked_calls == ["u1"]
        # 잠긴 뒤에는 올바른 비밀번호도 거절(같은 문구), 실패 횟수는 더 늘지 않는다
        r = _login(client, "u1")
        assert r.status_code == 401 and r.json()["message"] == FAIL
        with db() as s:
            assert _user(s, "u1").fail_count == 5 and _results(s)[-1] == "잠김"
    finally:
        services.ACCOUNT_LOCKED_LISTENERS.clear()


def test_success_resets_fail_count_73(app, db, client, make_user):  # 7.3: 성공하면 실패 횟수 0
    make_user("u1")
    for _ in range(3):
        _login(client, "u1", "bad-pass-1!")
    assert _login(client, "u1").status_code == 200
    with db() as s:
        assert _user(s, "u1").fail_count == 0


def test_period_account_inside_and_outside_range_73_3(app, db, client, make_user):  # 7.3 3번: 기간사용은 기간 안에서만
    today = clock.today()
    make_user("in1", status="기간사용", use_from=today - timedelta(days=5), use_to=today + timedelta(days=5))
    make_user("before", status="기간사용", use_from=today + timedelta(days=1), use_to=today + timedelta(days=9))
    assert _login(client, "in1").status_code == 200
    assert _login(TestClient(app), "before").status_code == 401


def test_admin_login_and_system_accounts_cannot_73(app, client):  # 3.5: gwadmin은 로그인, SYSTEM·SYSTEM-ERP는 거절
    d = do_login(client, ADMIN_ID, ADMIN_PASSWORD)
    assert d["next"] == "done" and d["user"]["name"] == "설치 관리자" and d["user"]["is_admin"] is True
    assert client.get(f"{BASE}/me").json()["user"]["user_id"] == "gwadmin"


# ---------------------------------------------------------------- 7.3 2단계 인증


def test_mfa_required_for_admin_groups_73_5(app, db, client, make_user, mails, mfa_code):  # 7.3 5번: 관리 그룹은 인증번호 6자리를 E-mail로
    make_user("s1", ["SYSADMIN"], email="sysop@example.local")
    r = _login(client, "s1")
    d = r.json()
    assert r.status_code == 200 and d["next"] == "mfa" and d["sent_to"] == "sy***@example.local" and d["csrf_token"] is None
    assert "gw_mfa=" in r.headers["set-cookie"] and "gw_session" not in r.headers["set-cookie"]
    assert client.get(f"{BASE}/me").status_code == 401  # 아직 세션이 없다
    sent = mails("sysop@example.local")
    assert len(sent) == 1 and len(mfa_code("sysop@example.local")) == 6
    with db() as s:
        ch = s.scalars(select(SyMfaChallenge)).one()
        assert ch.code_hash != mfa_code("sysop@example.local") and len(ch.code_hash) == 64  # 해시만
        assert ch.sent_to == "sy***@example.local" and ch.method == code("1505", "E-mail", session=s)
        assert ch.expires_at - ch.created_at == timedelta(minutes=5) and ch.try_count == 0 and ch.purpose == "로그인"
    r = client.post(f"{BASE}/mfa", json={"code": mfa_code()})
    assert r.status_code == 200 and r.json()["next"] == "done" and r.json()["user"]["user_id"] == "s1"
    with db() as s:
        sess = s.scalars(select(SySession)).one()
        assert sess.mfa_at is not None
        assert _user(s, "s1").mfa_enrolled_at is not None
        assert s.scalars(select(SyMfaChallenge)).one().used_at is not None
        assert _results(s) == ["성공"]
        assert s.scalars(select(SyLoginLog)).one().mfa_method == code("1505", "E-mail", session=s)
    # 인증번호는 한 번만 쓸 수 있다
    r = client.post(f"{BASE}/mfa", json={"code": mfa_code()})
    assert r.status_code == 401


def test_mfa_wrong_code_then_invalid_after_limit_73_5(app, db, client, make_user, mfa_code):  # 7.3 5번: 5번 틀리면 그 인증번호는 무효
    make_user("s1", ["SYSADMIN"])
    _login(client, "s1")
    good = mfa_code()
    wrong = "000000" if good != "000000" else "111111"
    for i in range(4):
        r = client.post(f"{BASE}/mfa", json={"code": wrong})
        assert r.status_code == 401 and r.json()["message"] == "인증번호가 맞지 않습니다."
    r = client.post(f"{BASE}/mfa", json={"code": wrong})
    assert r.status_code == 401 and "5회" in r.json()["message"]
    assert client.post(f"{BASE}/mfa", json={"code": good}).status_code == 401  # 맞는 번호도 이제 무효
    with db() as s:
        assert _results(s) == ["2단계인증실패"] * 5
        assert s.scalars(select(SySession)).first() is None


def test_mfa_code_expires_after_five_minutes_73_5(app, db, client, make_user, mfa_code):  # 7.3 5번: 5분 안에 확인
    make_user("s1", ["SYSADMIN"])
    clock.set_frozen(T0)
    _login(client, "s1")
    clock.set_frozen(T0 + timedelta(minutes=6))
    r = client.post(f"{BASE}/mfa", json={"code": mfa_code()})
    assert r.status_code == 401 and "만료" in r.json()["message"]


def test_mfa_without_ticket_or_with_forged_ticket_73_5(app, client, make_user):  # 1단계를 거치지 않은 요청은 2단계를 부를 수 없다
    assert client.post(f"{BASE}/mfa", json={"code": "123456"}).status_code == 401
    client.cookies.set("gw_mfa", "1.deadbeef")
    assert client.post(f"{BASE}/mfa", json={"code": "123456"}).status_code == 401


def test_mfa_resend_after_one_minute_51(app, db, client, make_user, mails, mfa_code):  # 5.1: [다시 보내기](1분 뒤). 앞 인증번호는 무효
    make_user("s1", ["SYSADMIN"], email="sysop@example.local")
    clock.set_frozen(T0)
    _login(client, "s1")
    first = mfa_code()
    clock.set_frozen(T0 + timedelta(seconds=30))
    r = client.post(f"{BASE}/mfa/resend")
    assert r.status_code == 429 and "1분" in r.json()["message"] and len(mails()) == 1
    clock.set_frozen(T0 + timedelta(seconds=61))
    r = client.post(f"{BASE}/mfa/resend")
    assert r.status_code == 200 and r.json()["sent_to"] == "sy***@example.local" and len(mails()) == 2
    second = mfa_code()
    if second != first:
        assert client.post(f"{BASE}/mfa", json={"code": first}).status_code == 401  # 앞 번호는 무효
    assert client.post(f"{BASE}/mfa", json={"code": second}).status_code == 200


def test_mfa_not_required_for_plain_user_and_by_policy_73_5(app, db, client, make_user):  # 일반 사원은 인증번호 없이. 정책을 `전체`로 바꾸면 모두
    make_user("u1")
    assert _login(client, "u1").json()["next"] == "done"
    with db() as s:
        from gw.modules.sy.models import SyLoginPolicy

        s.get(SyLoginPolicy, 1).mfa_target = "all"
    r = _login(TestClient(app), "u1")
    assert r.json()["next"] == "mfa"


def test_mfa_account_without_email_cannot_login_73_5(app, db, client, make_user):  # 받을 메일이 없으면 로그인할 수 없다(2단계인증실패로 기록)
    make_user("s1", ["SYSADMIN"], email="")
    r = _login(client, "s1")
    assert r.status_code == 401 and r.json()["code"] == "mfa_no_email"
    with db() as s:
        assert _results(s) == ["2단계인증실패"]


# ---------------------------------------------------------------- 7.3 비밀번호 변경, 세션


def test_temp_password_forces_change_before_other_apis_73_6(app, db, client, make_user):  # 7.3 6번·5.1: 임시면 바꾸기 전에는 다른 화면을 열 수 없다
    make_user("t1", temp=True)
    d = _login(client, "t1").json()
    assert d["next"] == "password"
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    me = client.get(f"{BASE}/me").json()
    assert me["must_change_password"] is True
    r = client.get("/api/v1/gw/sy/menu")
    assert r.status_code == 403 and r.json()["code"] == "password_change_required"
    # 규칙 위반은 422
    r = client.post(f"{BASE}/password", json={"current_password": PASSWORD, "new_password": "short1!"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "new_password"
    r = client.post(f"{BASE}/password", json={"current_password": "wrong-pass1!", "new_password": "Another!pass2"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "current_password"
    r = client.post(f"{BASE}/password", json={"current_password": PASSWORD, "new_password": "Another!pass2"})
    assert r.status_code == 200 and r.json()["next"] == "done"
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert client.get(f"{BASE}/me").json()["must_change_password"] is False
    assert client.get("/api/v1/gw/sy/menu").status_code == 200
    with db() as s:
        u = _user(s, "t1")
        assert code_name(u.pw_type) == "인증" and verify_password(u.pw_hash, "Another!pass2")
        assert s.scalars(select(SyPwHistory)).one().user_seq == u.user_seq  # 옛 비밀번호는 이력에
        assert "비밀번호변경" in [code_name(a.work_kind) for a in s.scalars(select(SyAccountChangeLog))]
        assert _results(s) == ["성공"]  # 비밀번호 변경이 새 로그인 기록을 더하지 않는다


def test_password_rules_and_reuse_limit_73(app, db, client, make_user):  # 7.3·ERP 01 7.4: 길이·반복·문자 종류·사번 포함·재사용 제한
    make_user("user9", name="김하나")
    c = TestClient(client.app)
    d = _login(c, "user9").json()
    c.headers["X-CSRF-Token"] = d["csrf_token"]
    bad = {"Ab1!": "9자 이상", "aaab1234!x": "연속", "NoDigits!!!": "숫자", "NOLOWER123!": "소문자",
           "NoSpecial123": "특수문자", "xUser9Ab12!": "사용자ID"}
    for pw, hint in bad.items():
        r = c.post(f"{BASE}/password", json={"current_password": PASSWORD, "new_password": pw})
        assert r.status_code == 422, pw
        assert hint in " ".join(e["message"] for e in r.json()["errors"]), pw
    # 현재 비밀번호는 최근 사용 목록에 든다(재사용 금지)
    r = c.post(f"{BASE}/password", json={"current_password": PASSWORD, "new_password": PASSWORD})
    assert r.status_code == 422 and "다시 쓸 수 없습니다" in r.json()["message"]


def test_password_change_ends_all_sessions_and_issues_new_one_73(app, db, make_user):  # 7.3: 비밀번호를 바꾸면 그 사람의 세션을 모두 끝낸다(지금 세션은 새로 발급)
    make_user("u1")
    a, b = TestClient(app), TestClient(app)
    da = do_login(a, "u1", PASSWORD)
    do_login(b, "u1", PASSWORD)
    old_cookie = a.cookies.get("gw_session")
    r = a.post(f"{BASE}/password", json={"current_password": PASSWORD, "new_password": "Brand!new9"})
    assert r.status_code == 200
    assert a.cookies.get("gw_session") != old_cookie  # 새 세션
    a.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert a.get(f"{BASE}/me").status_code == 200
    assert b.get(f"{BASE}/me").status_code == 401  # 다른 PC의 세션은 끝났다
    assert da["csrf_token"] != r.json()["csrf_token"]
    with db() as s:
        sess = list(s.scalars(select(SySession).order_by(SySession.issued_at)))
        assert sum(1 for x in sess if x.ended_at is None) == 1
        assert {code_name(x.end_kind) for x in sess if x.ended_at} == {"계정변경"}


def test_session_timeout_73(app, db, client, make_user):  # 7.3: 마지막 요청 뒤 30분이 지나면 세션이 끝난다
    make_user("u1")
    clock.set_frozen(T0)
    d = _login(client, "u1").json()
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    clock.set_frozen(T0 + timedelta(minutes=29))
    assert client.get(f"{BASE}/me").status_code == 200  # 요청마다 시각이 갱신된다
    clock.set_frozen(T0 + timedelta(minutes=29 + 29))
    assert client.get(f"{BASE}/me").status_code == 200
    clock.set_frozen(T0 + timedelta(minutes=29 + 29 + 31))
    assert client.get(f"{BASE}/me").status_code == 401
    with db() as s:
        sess = s.scalars(select(SySession)).one()
        assert sess.ended_at is not None and code_name(sess.end_kind) == "세션만료"
        log = s.scalars(select(SyLoginLog)).one()
        assert log.logout_at is not None and code_name(log.logout_kind) == "세션만료"


def test_password_expiry_forces_change_73_6(app, db, client, make_user):  # 7.3 6번: 유효일수(90일)가 지난 인증 비밀번호도 로그인 뒤 변경 화면
    make_user("u1")
    clock.set_frozen(clock.now() + timedelta(days=91))
    assert _login(client, "u1").json()["next"] == "password"


def test_logout_ends_session_73(app, db, client, make_user):  # 로그아웃: 세션 종료, 로그인 기록의 로그아웃구분 `사용자`
    make_user("u1")
    d = _login(client, "u1").json()
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    assert client.post(f"{BASE}/logout").status_code == 200
    assert client.get(f"{BASE}/me").status_code == 401
    with db() as s:
        assert code_name(s.scalars(select(SySession)).one().end_kind) == "사용자"
        log = s.scalars(select(SyLoginLog)).one()
        assert code_name(log.logout_kind) == "사용자" and log.logout_at is not None


def test_session_ends_when_account_becomes_unusable_73(app, db, client, make_user):  # 7.3: 사용자상태가 바뀌면(영구중지·휴직 등) 열린 세션은 다음 요청에서 끝난다
    make_user("u1")
    d = _login(client, "u1").json()
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    with db() as s:
        _user(s, "u1").user_status = code("1501", "영구중지", session=s)
    assert client.get(f"{BASE}/me").status_code == 401
    with db() as s:
        assert code_name(s.scalars(select(SySession)).one().end_kind) == "강제"


def test_csrf_required_for_state_changing_requests_73(app, client, make_user):  # 7.3·9.5: 상태를 바꾸는 요청은 CSRF 헤더가 있어야 한다
    make_user("u1")
    _login(client, "u1")  # 쿠키만 있고 헤더는 없다
    assert client.get(f"{BASE}/me").status_code == 200
    r = client.post(f"{BASE}/logout")
    assert r.status_code == 403 and "CSRF" in r.json()["message"]
    r = client.post(f"{BASE}/logout", headers={"X-CSRF-Token": "wrong"})
    assert r.status_code == 403


def test_unlock_screen_lock_73(app, db, client, make_user):  # 7.3: 화면잠금은 비밀번호를 다시 넣어야 풀린다(틀리면 403, 계속 틀리면 잠김)
    make_user("u1")
    d = _login(client, "u1").json()
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    assert client.get(f"{BASE}/me").json()["screen_lock_minutes"] == 15
    assert client.post(f"{BASE}/unlock", json={"password": PASSWORD}).status_code == 200
    r = client.post(f"{BASE}/unlock", json={"password": "wrong-pass1!"})
    assert r.status_code == 403 and r.json()["message"] == "비밀번호가 맞지 않습니다."
    for _ in range(4):
        r = client.post(f"{BASE}/unlock", json={"password": "wrong-pass1!"})
    assert r.status_code == 401  # 5번째: 계정이 잠기고 세션이 끝난다
    with db() as s:
        assert code_name(_user(s, "u1").user_status) == "잠김"


def test_brand_and_password_rules_without_session_51(app, client):  # 백엔드-약속 가정: auth/brand, auth/password-rules(세션 없이)
    assert client.get(f"{BASE}/brand").json() == {"company_name": "(가칭) 발전기자재 주식회사"}
    text = client.get(f"{BASE}/password-rules").json()["text"]
    assert "9자 이상" in text and "90일" in text and "3번 이상 연속" in text and "최근 3번" in text


# ---------------------------------------------------------------- 4.4 / 9.1 돌아가기·auth_current


@pytest.mark.parametrize("nxt,expected", [
    ("/dashboard", "/dashboard"), ("/org?dept=D310", "/org?dept=D310"), ("/approval/docs/GW20261118-000007", "/approval/docs/GW20261118-000007"),
    ("/approval/compose/erp/EX20261118-0001", "/approval/compose/erp/EX20261118-0001"), ("/settings/01-07", "/settings/01-07"),
    ("/me", "/me"), ("/me/inbox", "/me/inbox"),
    (None, None), ("", None), ("dashboard", None), ("//evil.example/x", None), ("/\\evil.example", None),
    ("/dashboard\\x", None), ("https://evil.example/dashboard", None), ("http://evil.example", None), ("javascript:alert(1)", None),
    ("/dashboard\n", None), ("/dash\x00board", None), ("/approval/#token", None), ("/%2F/evil.example", None),
    ("/%5Cevil.example", None), ("/login", None), ("/message", None), ("/mediaX", None), ("/orgchart", None), ("/", None),
    ("/api/v1/gw/auth/me", None),
])
def test_auth_safe_next_44_73(app, db, nxt, expected):  # 4.4·7.3: 그룹웨어 안의 허용 경로만(open redirect 방지)
    with db():
        assert core.auth_safe_next(nxt) == expected


def test_auth_safe_next_follows_env_prefixes_44(app, db):  # 허용 경로 머리는 환경설정 `acct.login_next_prefixes`
    with db():
        assert core.auth_safe_next("/reports/1") is None
        core.env_set("acct.login_next_prefixes", "/reports/, /me")
        assert core.auth_safe_next("/reports/1") == "/reports/1" and core.auth_safe_next("/me") == "/me"
        assert core.auth_safe_next("/dashboard") is None


def test_auth_login_url_44(app, db):  # 4.4·9.1: auth_login_url은 통과한 경로만 담는다
    with db():
        assert core.auth_login_url("/approval/compose/erp/EX20261118-0001") == \
               "/login?next=%2Fapproval%2Fcompose%2Ferp%2FEX20261118-0001"
        assert core.auth_login_url("/dashboard?a=1&b=2") == "/login?next=%2Fdashboard%3Fa%3D1%26b%3D2"
        assert core.auth_login_url("https://evil.example") == "/login" and core.auth_login_url(None) == "/login"
        assert core.auth_login_url("//evil.example") == "/login"


def test_auth_safe_next_endpoint(app, client):  # 화면이 서버 판정을 부를 수 있다(이중 장치)
    assert client.get(f"{BASE}/next", params={"path": "/dashboard"}).json() == {"path": "/dashboard"}
    assert client.get(f"{BASE}/next", params={"path": "//evil.example"}).json() == {"path": None}


def test_auth_current_9_1(app, db, make_user):  # 9.1·7.3: auth_current(요청) = {user_seq, emp_no, name, dept_cd, groups, mfa_done, session_issued_at}
    make_user("s1", ["SYSADMIN"], name="가나다")
    make_user("u1", name="마바사")
    from starlette.requests import Request

    def req_with(c):
        raw = c.cookies.get("gw_session")
        scope = {"type": "http", "headers": [(b"cookie", f"gw_session={raw}".encode())] if raw else [], "method": "GET",
                 "path": "/", "query_string": b""}
        return Request(scope)

    nobody = TestClient(app)
    assert core.auth_current(req_with(nobody)) is None
    c = TestClient(app)
    do_login(c, "u1", PASSWORD)
    me = core.auth_current(req_with(c))
    assert me["user_seq"] and me["emp_no"] == "u1" and me["name"] == "마바사" and me["dept_cd"] == "TD1"
    assert me["groups"] == ["GENERAL"] and me["mfa_done"] is False and isinstance(me["session_issued_at"], datetime)
    admin = TestClient(app)
    do_login(admin, "s1", PASSWORD)
    ad = core.auth_current(req_with(admin))
    assert ad["groups"] == ["GENERAL", "SYSADMIN"] and ad["mfa_done"] is True
    # 세션 시각을 갱신하지 않는다
    with db() as s:
        before = s.scalars(select(SySession).where(SySession.user_seq == me["user_seq"])).one().last_access_at
    clock.set_frozen(clock.now() + timedelta(minutes=10))
    assert core.auth_current(req_with(c)) is not None
    with db() as s:
        assert s.scalars(select(SySession).where(SySession.user_seq == me["user_seq"])).one().last_access_at == before
    # 만료된 세션은 None
    clock.set_frozen(clock.now() + timedelta(minutes=40))
    assert core.auth_current(req_with(c)) is None


# ---------------------------------------------------------------- 메뉴 API (9.5절, 2.1절)


def test_menu_for_super_lists_eight_bundles_in_order_2_1(app, admin):  # 2.1: 묶음 여덟(02~04 화면이 아직 없는 묶음은 빠진다), 화면 노드의 모양
    menu = admin.get("/api/v1/gw/sy/menu").json()
    assert menu["proc_menus"] == []
    ids = [g["id"] for g in menu["menu"]]
    assert ids == ["SY-USER", "SY-ORGFORM", "SY-ERPMAP", "SY-SLIPFLD", "SY-NOTICE", "SY-AUDIT", "SY-IF", "SY-SYS"]  # 04 화면(ex seed)이 들어와 ERPMAP·SLIPFLD도 보인다
    by = {g["id"]: g for g in menu["menu"]}
    assert [n["program_id"] for n in by["SY-USER"]["children"]] == ["01-07", "01-08", "01-09", "01-10", "01-11"]
    assert [n["program_id"] for n in by["SY-AUDIT"]["children"]] == ["01-24", "01-25", "01-18"]  # 2.1절의 순서
    assert [n["program_id"] for n in by["SY-SYS"]["children"]] == ["01-13", "01-14", "01-15", "01-16", "01-23"]
    node = by["SY-USER"]["children"][0]
    assert node == {"id": "01-07", "name": "사용자관리", "program_id": "01-07", "api_prefix": "sy/01-07", "module": "sy",
                    "can_read": True, "implemented": True}  # 01-07 화면 구현(2026-12-09)
    assert by["SY-ORGFORM"]["name"] == "조직도 / 결재양식 설정"
    all_ids = {n["program_id"] for g in menu["menu"] for n in g["children"]}
    assert not all_ids & {"01-01", "01-02", "01-03", "01-04", "01-05", "01-06"}  # 사원 화면은 `설정` 메뉴가 아니다


def test_menu_is_filtered_by_screen_rights_81(app, make_user, login_as):  # 8.1·7.1: 읽을 수 있는 화면만, 없으면 묶음·탭이 보이지 않는다
    make_user("g1")
    make_user("a1", ["AUDIT"])
    make_user("p1", ["APPRADMIN"])
    make_user("s1", ["SYSADMIN"])
    assert login_as("g1").get("/api/v1/gw/sy/menu").json()["menu"] == []  # 일반 사원: 설정 탭 자체가 없다
    menu = lambda uid: {g["id"]: [n["program_id"] for n in g["children"]]  # noqa: E731
                        for g in login_as(uid).get("/api/v1/gw/sy/menu").json()["menu"]}
    audit = menu("a1")
    assert set(audit) == {"SY-USER", "SY-ORGFORM", "SY-ERPMAP", "SY-SLIPFLD", "SY-NOTICE", "SY-AUDIT", "SY-IF", "SY-SYS"}  # 감사는 R/r이라 모두 읽는다
    appr = menu("p1")
    # 결재관리자: 01의 화면은 알림설정(r)만(01-12는 예외로 끔). 02의 양식·결재선 화면은 `SY-ORGFORM`의 RW로 읽는다
    assert set(appr) == {"SY-NOTICE", "SY-ORGFORM", "SY-ERPMAP", "SY-SLIPFLD"} and appr["SY-NOTICE"] == ["01-17"]
    assert appr["SY-ERPMAP"] == ["04-01", "04-04", "04-05"] and appr["SY-SLIPFLD"] == ["04-02"]  # 04 8.1: 결재관리자 RW
    assert "01-12" not in appr["SY-ORGFORM"] and {"02-01", "02-02", "02-03", "02-04", "02-05", "02-08"} <= set(appr["SY-ORGFORM"])
    sysop = menu("s1")
    # 시스템관리자: 01-12(RW 예외)와 02의 결재선 화면(r). 직인관리(02-02)·부재관리(02-05)는 예외로 끈다(02 8.1)
    assert "SY-ORGFORM" in sysop and "01-12" in sysop["SY-ORGFORM"] and "SY-USER" in sysop
    assert "02-02" not in sysop["SY-ORGFORM"] and "02-05" not in sysop["SY-ORGFORM"] and "02-03" in sysop["SY-ORGFORM"]


def test_menu_requires_login(app, client):
    assert client.get("/api/v1/gw/sy/menu").status_code == 401


def test_me_endpoint_shape_for_employee(app, client, make_user):  # 백엔드-약속 1절: /auth/me 응답 모양
    make_user("u1", name="김도윤", grade="대리", duty="팀원")
    d = _login(client, "u1").json()
    client.headers["X-CSRF-Token"] = d["csrf_token"]
    me = client.get(f"{BASE}/me").json()
    assert set(me) == {"user", "csrf_token", "screen_lock_minutes", "must_change_password"}
    assert me["csrf_token"] == d["csrf_token"] and me["screen_lock_minutes"] == 15 and me["must_change_password"] is False
    u = me["user"]
    assert (u["name"], u["emp_nm"], u["rank_nm"], u["duty_nm"], u["emp_no"], u["dept_cd"]) == \
           ("김도윤", "김도윤", "대리", "팀원", "u1", "TD1")
    assert u["biz_unit_cd"] == "TB1" and u["is_admin"] is False


def test_user_today_follows_demo_clock(client, make_user):  # 화면의 "오늘"이 서버를 따른다(시연 기준일 GW_DEMO_TODAY)
    from datetime import date

    make_user("td1")
    try:
        clock.set_today(date(2027, 1, 18))
        r = _login(client, "td1")
        assert r.status_code == 200, r.text
        assert r.json()["user"]["today"] == "2027-01-18"
        assert client.get(f"{BASE}/me").json()["user"]["today"] == "2027-01-18"
    finally:
        clock.set_today(None)
    assert client.get(f"{BASE}/me").json()["user"]["today"] == clock.today().isoformat()
