"""로그인 (01 4.5절 검사 순서, 5.1절 문구, 7.1절 세션·임시 비밀번호, 7.5절 비밀번호·잠김·세션·2단계 인증)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.mail import mailer

from pms.modules.sy.login import EXPIRED_TEMP, GENERIC_FAIL, UNUSABLE
from pms.modules.sy.models import NtItem, NtRule, SyAuditLog, SyLoginLog, SySession, SyUser
from pms.modules.sy.services import config, set_config

from ..conftest import ADMIN_PASSWORD, LOGIN_URL, MFA_URL, PASSWORD

P = "/api/v1/pms/auth"


def _login(c, user_id, password=PASSWORD):
    return c.post(LOGIN_URL, json={"user_id": user_id, "password": password})


def _logs(db, login_id):
    with db() as s:
        rows = s.scalars(select(SyLoginLog).where(SyLoginLog.login_id == login_id).order_by(SyLoginLog.login_seq)).all()
        return [code_name(r.result_cd) for r in rows]


def _user(db, login_id) -> SyUser:
    with db() as s:
        return s.scalars(select(SyUser).where(SyUser.login_id == login_id)).one()


# ---------------------------------------------------------------- 4.5절 검사 순서


def test_login_ok_response_shape(make_user, make_dept, client, db):
    dept = make_dept("TSTD1", "시험팀")
    make_user("lg1", ["GENERAL"], dept_seq=dept)
    r = _login(client, "lg1")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["next"] == "done" and d["csrf_token"]
    u = d["user"]
    assert u["user_id"] == "lg1" and u["name"] == "lg1님" and u["emp_no"] == "lg1"
    assert u["dept_seq"] == dept and u["dept_cd"] == "TSTD1" and u["dept_nm"] == "시험팀"
    assert u["biz_unit_cd"] == "T1" and u["biz_unit_nm"] == "시험사업부" and u["biz_unit_seq"]
    assert _logs(db, "lg1") == ["성공"]
    assert _user(db, "lg1").last_login_at is not None


def test_4_5_1_unknown_user_generic_message_and_logged(client, db):
    r = _login(client, "nobody")
    assert r.status_code == 401 and r.json()["message"] == GENERIC_FAIL
    assert _logs(db, "nobody") == ["없는사용자"]  # 입력한 ID가 없는 사용자여도 그대로 기록


def test_4_5_1_system_accounts_cannot_login(client, db):
    for login_id in ("SYSTEM", "SYSTEM-ERP"):
        r = _login(client, login_id, "아무거나1!a")
        assert r.status_code == 401 and r.json()["message"] == GENERIC_FAIL
        assert _logs(db, login_id) == ["없는사용자"]


def test_5_1_wrong_password_and_unknown_user_same_message(make_user, client):
    make_user("lg2", ["GENERAL"])
    a = _login(client, "lg2", "Wrong!pass1").json()["message"]
    b = _login(client, "nobody2").json()["message"]
    assert a == b == GENERIC_FAIL


def test_4_5_2_stopped_and_locked_accounts(make_user, client, db):
    make_user("lg3", ["GENERAL"])
    make_user("lg4", ["GENERAL"])
    with db() as s:
        for lid, st in (("lg3", "중지"), ("lg4", "잠김")):
            s.scalars(select(SyUser).where(SyUser.login_id == lid)).one().acct_status_cd = code("1006", st, session=s)
    r = _login(client, "lg3")
    assert r.status_code == 401 and r.json()["message"] == UNUSABLE
    assert _login(client, "lg4").json()["message"] == UNUSABLE
    assert _logs(db, "lg3") == ["사용불가상태"] and _logs(db, "lg4") == ["잠김"]


def test_4_5_3_wrong_password_counts_and_logs(make_user, client, db):
    make_user("lg5", ["GENERAL"])
    assert _login(client, "lg5", "Wrong!pass1").status_code == 401
    assert _login(client, "lg5", "Wrong!pass2").status_code == 401
    assert _user(db, "lg5").fail_count == 2 and _logs(db, "lg5") == ["비밀번호오류", "비밀번호오류"]
    assert _login(client, "lg5").status_code == 200
    assert _user(db, "lg5").fail_count == 0  # 4.5절 6: 성공하면 0


# ---------------------------------------------------------------- 7.5절 잠김


def test_7_5_lock_after_five_failures(make_user, login_as, client, db):
    make_user("lk1", ["GENERAL"])
    old = login_as("lk1")  # 이미 열려 있는 세션
    for _ in range(4):
        assert _login(client, "lk1", "Wrong!pass1").json()["message"] == GENERIC_FAIL
    assert _user(db, "lk1").acct_status_cd == code("1006", "사용")
    assert _login(client, "lk1", "Wrong!pass1").status_code == 401  # 5번째
    u = _user(db, "lk1")
    assert u.acct_status_cd == code("1006", "잠김") and u.fail_count == 5
    # 맞는 비밀번호도 이제 막힌다
    r = _login(client, "lk1")
    assert r.status_code == 401 and r.json()["message"] == UNUSABLE and _logs(db, "lk1")[-1] == "잠김"
    # 7.1절 5: 계정이 사용이 아니게 되면 열려 있던 세션도 끝난다
    assert old.get(f"{P}/me").status_code == 401
    with db() as s:
        assert s.scalars(select(SySession).where(SySession.user_seq == u.user_seq)).one().end_reason == "계정중지"
        ev = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label == "lk1")).one()
        assert code_name(ev.event_cd) == "계정상태변경" and "잠김" in ev.after_val
        # 알림 SY-ACCOUNT-LOCKED가 시스템 관리자에게 화면 알림으로
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-LOCKED")).one()
        # 시연 seed가 있어 시스템 관리자 그룹에 사람이 여럿이다: 이 사용자에 대한 알림만 걸러 본다
        items = [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)) if "lk1" in i.message]
        assert len(items) >= 1 and all(i.screen_yn for i in items)


def test_7_5_fail_limit_read_from_config(make_user, client, db):
    make_user("lk2", ["GENERAL"])
    with db() as s:
        set_config("01.login.fail_limit", 3, session=s)
    for _ in range(3):
        _login(client, "lk2", "Wrong!pass1")
    assert _user(db, "lk2").acct_status_cd == code("1006", "잠김")


# ---------------------------------------------------------------- 7.5절 2단계 인증


def test_mfa_for_sysadmin_sends_mail_and_masks_address(app, client):
    r = _login(client, "pmsadmin", ADMIN_PASSWORD)
    assert r.status_code == 200
    d = r.json()
    assert d["next"] == "mfa" and d["csrf_token"] is None and d["sent_to"] == "p***@example.invalid"
    mail = mailer().sent[-1]
    assert mail.to == "pmsadmin@example.invalid" and "인증번호" in mail.subject
    assert client.get(f"{P}/me").status_code == 401  # 인증번호 전에는 세션이 없다
    digits = mail.body.split("인증번호: ")[1][:6]
    ok = client.post(MFA_URL, json={"code": digits})
    assert ok.status_code == 200 and ok.json()["next"] == "done"
    assert client.get(f"{P}/me").status_code == 200


def test_mfa_for_partner_group(make_user, client):
    make_user("pt1", ["PARTNER"], kind="협력업체")
    assert _login(client, "pt1").json()["next"] == "mfa"


def test_mfa_not_required_for_general(make_user, client):
    make_user("lg6", ["GENERAL"])
    assert _login(client, "lg6").json()["next"] == "done"


def test_mfa_groups_setting_changes_target(make_user, client, db):
    with db() as s:
        set_config("01.login.mfa_groups", "PARTNER", session=s)
    assert _login(client, "pmsadmin", ADMIN_PASSWORD).json()["next"] == "done"


def test_mfa_five_wrong_codes_invalidate_the_code(client, db):
    assert _login(client, "pmsadmin", ADMIN_PASSWORD).json()["next"] == "mfa"
    good = mailer().sent[-1].body.split("인증번호: ")[1][:6]
    bad = "000000" if good != "000000" else "111111"
    for i in range(4):
        r = client.post(MFA_URL, json={"code": bad})
        assert r.status_code == 401 and r.json()["message"] == "인증번호가 맞지 않습니다."
    r = client.post(MFA_URL, json={"code": bad})
    assert r.status_code == 401 and "5회" in r.json()["message"]
    # 5회를 넘기면 맞는 번호도 무효
    r = client.post(MFA_URL, json={"code": good})
    assert r.status_code == 401
    assert _logs(db, "pmsadmin").count("2단계인증실패") == 6
    # 다시 로그인하면 새 인증번호가 간다
    assert _login(client, "pmsadmin", ADMIN_PASSWORD).json()["next"] == "mfa"
    fresh = mailer().sent[-1].body.split("인증번호: ")[1][:6]
    assert client.post(MFA_URL, json={"code": fresh}).status_code == 200


def test_mfa_code_expires_in_five_minutes(client):
    t0 = clock.now()
    with clock.freeze(t0):
        _login(client, "pmsadmin", ADMIN_PASSWORD)
        good = mailer().sent[-1].body.split("인증번호: ")[1][:6]
    with clock.freeze(t0 + timedelta(minutes=5, seconds=1)):
        r = client.post(MFA_URL, json={"code": good})
    assert r.status_code == 401 and "만료" in r.json()["message"]


def test_mfa_without_ticket_cookie_is_refused(client):
    r = client.post(MFA_URL, json={"code": "123456"})
    assert r.status_code == 401


def test_mfa_needs_registered_email(make_user, client, db):
    make_user("pt2", ["PARTNER"], kind="협력업체", email="")
    r = _login(client, "pt2")
    assert r.status_code == 401 and "이메일" in r.json()["message"]
    assert _logs(db, "pt2") == ["2단계인증실패"]


# ---------------------------------------------------------------- 임시 비밀번호·유효일수 (4.5절 5, 7.1절 1, 7.5절)


def test_temp_password_forces_change_before_anything_else(make_user, client, db):
    make_user("tp1", ["GENERAL"], temp=True)
    d = _login(client, "tp1").json()
    assert d["next"] == "password"
    assert client.get(f"{P}/me").json()["must_change_password"] is True
    h = {"X-CSRF-Token": d["csrf_token"]}
    r = client.get("/api/v1/pms/sy/menu")
    assert r.status_code == 403 and r.json()["code"] == "password_change_required"
    r = client.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": "Brand!new77x"}, headers=h)
    assert r.status_code == 200 and r.json()["next"] == "done"
    assert client.get("/api/v1/pms/sy/menu").status_code == 200
    u = _user(db, "tp1")
    assert code_name(u.pw_type_cd) == "정상"


def test_temp_password_expires_after_72_hours(make_user, client, db):
    make_user("tp2", ["GENERAL"], temp=True)
    t0 = clock.now()
    with clock.freeze(t0 + timedelta(hours=71)):
        assert _login(client, "tp2").json()["next"] == "password"
    with clock.freeze(t0 + timedelta(hours=73)):
        r = _login(client, "tp2")
    assert r.status_code == 401 and r.json()["message"] == EXPIRED_TEMP


def test_password_valid_days_force_change(make_user, client):
    make_user("tp3", ["GENERAL"])
    with clock.freeze(clock.now() + timedelta(days=89)):
        assert _login(client, "tp3").json()["next"] == "done"
    with clock.freeze(clock.now() + timedelta(days=91)):
        assert _login(client, "tp3").json()["next"] == "password"


# ---------------------------------------------------------------- 7.5절 비밀번호 정책


@pytest.mark.parametrize("new, expect", [
    ("Ab1!", "9자 이상"),
    ("Abcdefgh1", "특수문자"),
    ("Abcdefgh!", "숫자"),
    ("123456789!", "영문"),
    ("Abbb1!cdef", "연속"),
    ("Xpwuser1!zq", "사번·이름"),  # 사용자ID
    ("Zz홍길동1!abc", "사번·이름"),  # 이름
    (PASSWORD, "직전"),
])
def test_7_5_password_policy_items(make_user, login_as, new, expect):
    make_user("pwuser", ["GENERAL"], name="홍길동")
    c = login_as("pwuser")
    r = c.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": new})
    assert r.status_code == 422, r.text
    assert any(expect in e["message"] for e in r.json()["errors"]), r.json()


def test_7_5_min_length_follows_config(make_user, login_as, db):
    make_user("pw2", ["GENERAL"])
    with db() as s:
        set_config("01.login.pw_min_len", 12, session=s)
    c = login_as("pw2")
    r = c.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": "Short!pass9"})
    assert r.status_code == 422 and any("12자" in e["message"] for e in r.json()["errors"])
    r = c.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": "Long!enough99"})
    assert r.status_code == 200


def test_7_5_change_password_flow_prev_hash_and_audit(make_user, login_as, client, db):
    make_user("pw3", ["GENERAL"])
    c = login_as("pw3")
    old_hash = _user(db, "pw3").pw_hash
    assert c.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": "Second!pass22"}).status_code == 200
    u = _user(db, "pw3")
    assert u.pw_prev_hash == old_hash and u.pw_hash != old_hash and code_name(u.pw_type_cd) == "정상"
    assert _login(client, "pw3", PASSWORD).status_code == 401
    assert _login(client, "pw3", "Second!pass22").status_code == 200
    # 직전(이전) 비밀번호로 되돌릴 수 없다
    r = c.post(f"{P}/password", json={"current_password": "Second!pass22", "new_password": PASSWORD})
    assert r.status_code == 422 and any("직전" in e["message"] for e in r.json()["errors"])
    with db() as s:
        ev = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label == "pw3")).all()
        assert [code_name(e.event_cd) for e in ev] == ["비밀번호변경"]
        assert all("Second" not in (e.after_val or "") for e in ev)  # 비밀번호는 기록에 넣지 않는다


def test_7_5_wrong_current_password_is_refused(make_user, login_as):
    make_user("pw4", ["GENERAL"])
    c = login_as("pw4")
    r = c.post(f"{P}/password", json={"current_password": "Wrong!pass1", "new_password": "Second!pass22"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "current_password"


# ---------------------------------------------------------------- 7.5절 세션


def test_7_5_session_30_minutes_sliding(make_user, client, db):
    make_user("ss1", ["GENERAL"])
    t0 = clock.now()
    with clock.freeze(t0):
        _login(client, "ss1")
    with clock.freeze(t0 + timedelta(minutes=20)):
        assert client.get(f"{P}/me").status_code == 200  # 마지막 요청 뒤 30분이 기준이다
    with clock.freeze(t0 + timedelta(minutes=40)):
        assert client.get(f"{P}/me").status_code == 200
    with clock.freeze(t0 + timedelta(minutes=71)):
        assert client.get(f"{P}/me").status_code == 401
    with db() as s:
        assert s.scalars(select(SySession)).one().end_reason == "시간초과"


def test_7_5_session_minutes_follow_config(make_user, client, db):
    make_user("ss2", ["GENERAL"])
    with db() as s:
        set_config("01.login.session_min", 10, session=s)
    t0 = clock.now()
    with clock.freeze(t0):
        _login(client, "ss2")
    with clock.freeze(t0 + timedelta(minutes=11)):
        assert client.get(f"{P}/me").status_code == 401


def test_7_5_session_stores_only_hash(make_user, client, db):
    make_user("ss3", ["GENERAL"])
    _login(client, "ss3")
    raw = client.cookies.get("pms_session")
    with db() as s:
        row = s.scalars(select(SySession)).one()
        assert row.session_hash != raw and len(row.session_hash) == 64 and raw not in row.session_hash


def test_7_1_5_account_not_active_ends_sessions(make_user, login_as, db):
    make_user("ss4", ["GENERAL"])
    c = login_as("ss4")
    assert c.get(f"{P}/me").status_code == 200
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "ss4")).one().acct_status_cd = code("1006", "중지", session=s)
    assert c.get(f"{P}/me").status_code == 401
    with db() as s:
        assert s.scalars(select(SySession)).one().end_reason == "계정중지"


def test_logout_ends_session(make_user, login_as, db):
    make_user("ss5", ["GENERAL"])
    c = login_as("ss5")
    assert c.post(f"{P}/logout").status_code == 200
    assert c.get(f"{P}/me").status_code == 401
    with db() as s:
        assert s.scalars(select(SySession)).one().end_reason == "로그아웃"


def test_csrf_required_on_post(make_user, client):
    make_user("ss6", ["GENERAL"])
    assert _login(client, "ss6").status_code == 200  # client에는 CSRF 헤더를 달지 않았다
    r = client.post(f"{P}/password", json={"current_password": PASSWORD, "new_password": "Second!pass22"})
    assert r.status_code == 403


def test_unlock_checks_password_and_counts_failures(make_user, login_as, db):
    make_user("ul1", ["GENERAL"])
    c = login_as("ul1")
    assert c.post(f"{P}/unlock", json={"password": "Wrong!pass1"}).status_code == 403
    assert _user(db, "ul1").fail_count == 1
    r = c.post(f"{P}/unlock", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["csrf_token"] and _user(db, "ul1").fail_count == 0


def test_me_shape(make_user, login_as):
    make_user("me1", ["GENERAL"])
    d = login_as("me1").get(f"{P}/me").json()
    assert d["user"]["user_id"] == "me1" and d["csrf_token"] and d["must_change_password"] is False
    assert d["screen_lock_minutes"] == 0 and d["user"]["groups"] == ["GENERAL"]


def test_config_defaults_match_design(app, db):
    with db() as s:
        assert config("01.login.pw_min_len", session=s) == 9 and config("01.login.fail_limit", session=s) == 5
        assert config("01.login.session_min", session=s) == 30 and config("01.login.pw_valid_days", session=s) == 90



def test_user_today_follows_demo_clock(make_user, client):
    """로그인 응답·`/auth/me`의 `user.today`는 서버의 오늘이다. 시연 기준일로 옮기면 옮겨진 날짜가 나온다(화면의 "오늘"이 따른다)."""
    from datetime import date

    make_user("td1", ["GENERAL"])
    try:
        clock.set_today(date(2027, 1, 18))
        r = _login(client, "td1")
        assert r.status_code == 200, r.text
        assert r.json()["user"]["today"] == "2027-01-18"
        assert client.get(f"{P}/me").json()["user"]["today"] == "2027-01-18"
    finally:
        clock.set_today(None)
    assert client.get(f"{P}/me").json()["user"]["today"] == clock.today().isoformat()
