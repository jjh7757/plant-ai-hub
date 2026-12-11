"""ERP 01 4.3·4.4·7.4절: 로그인 절차, 비밀번호 정책, 잠김, 2단계 인증, 세션, CSRF."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.sy.models import SyAccountChangeLog, SyLoginLog, SySession, SyUser

from ..conftest import ADMIN_PASSWORD, PASSWORD, do_login, last_mfa_code


def _results(db):
    with db() as s:
        return [r.result for r in s.scalars(select(SyLoginLog).order_by(SyLoginLog.log_seq))]


def test_admin_login_requires_mfa_and_me(client, db):
    # 7.4 2단계 인증: Administrator 구성원은 대상(5.33 seed). 인증번호는 해시로만 저장
    r = client.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})
    assert r.json()["next"] == "mfa" and r.json()["csrf_token"] is None
    assert client.get("/api/v1/auth/me").status_code == 401
    bad = client.post("/api/v1/auth/mfa", json={"code": "000000" if last_mfa_code() != "000000" else "111111"})
    assert bad.status_code == 401
    ok = client.post("/api/v1/auth/mfa", json={"code": last_mfa_code()})
    assert ok.status_code == 200 and ok.json()["next"] == "done"
    client.headers["X-CSRF-Token"] = ok.json()["csrf_token"]
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["user_id"] == "admin" and me["user"]["is_admin"] is True
    assert me["screen_lock_minutes"] == 15 and me["csrf_token"] == ok.json()["csrf_token"]
    assert "(가칭)" in me["user"]["company_name"]
    assert _results(db)[-2:] == [code("1022", "2단계인증실패"), code("1022", "성공")]


def test_mfa_five_failures_invalidate(client):
    client.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})
    good = last_mfa_code()
    wrong = "123456" if good != "123456" else "654321"
    for _ in range(5):
        assert client.post("/api/v1/auth/mfa", json={"code": wrong}).status_code == 401
    assert client.post("/api/v1/auth/mfa", json={"code": good}).status_code == 401  # 5회 틀리면 무효


def test_wrong_password_locks_after_fail_limit(app, client, make_user, db):
    make_user("kim", ["구매/수입"])
    for i in range(4):
        r = client.post("/api/v1/auth/login", json={"user_id": "kim", "password": "Wrong!pass1"})
        assert r.status_code == 401
    r = client.post("/api/v1/auth/login", json={"user_id": "kim", "password": "Wrong!pass1"})
    assert r.status_code == 401 and "잠겼" not in r.json()["message"]  # 비밀번호가 맞기 전에는 잠김을 알리지 않는다
    # 잠긴 뒤에는 맞는 비밀번호도 안 된다(맞은 뒤에만 잠겼다고 알려 준다)
    r = client.post("/api/v1/auth/login", json={"user_id": "kim", "password": PASSWORD})
    assert r.status_code == 401 and "잠겼" in r.json()["message"]
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one()
        assert u.login_status == code("1001", "잠김") and u.fail_count == 5
        kinds = [x.work_kind for x in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == u.user_seq))]
        assert kinds.count(code("1006", "로그인실패")) == 5 and code("1006", "로그인상태변경") in kinds
    assert _results(db)[-2:] == [code("1022", "잠김"), code("1022", "잠김")]


def test_unknown_user_and_period_status(client, make_user, db):
    r = client.post("/api/v1/auth/login", json={"user_id": "nobody", "password": "x"})
    assert r.status_code == 401
    make_user("temp1", ["생산"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "temp1")).one()
        u.login_status = code("1001", "기간사용")
        u.use_to = clock.today() - timedelta(days=1)
    assert client.post("/api/v1/auth/login", json={"user_id": "temp1", "password": PASSWORD}).status_code == 401
    assert _results(db) == [code("1022", "없는사용자"), code("1022", "사용불가상태")]


def test_temp_password_forces_change(app, make_user):
    make_user("lee", ["구매/수입"], temp=True)
    c = TestClient(app)
    data = do_login(c, "lee", PASSWORD)
    assert data["next"] == "password"
    # 변경 전에는 다른 화면을 열 수 없다
    r = c.get("/api/v1/sy/menu")
    assert r.status_code == 403 and r.json()["code"] == "password_change_required"
    # 7.4 정책: 길이·문자 종류·개인정보·재사용
    for bad, word in [("short1!", "9자"), ("abcdefghij", "숫자"), ("lee123456!", "사용자ID"), (PASSWORD, "최근")]:
        r = c.post("/api/v1/auth/password", json={"current_password": PASSWORD, "new_password": bad})
        assert r.status_code == 422 and any(word in e["message"] for e in r.json()["errors"]), (bad, r.json())
    r = c.post("/api/v1/auth/password", json={"current_password": PASSWORD, "new_password": "New!pass99"})
    assert r.status_code == 200 and r.json()["next"] == "done"
    assert c.get("/api/v1/sy/menu").status_code == 200


def test_password_expiry_forces_change(app, make_user, db):
    make_user("old", ["생산"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "old")).one()
        u.pw_changed_at = clock.now() - timedelta(days=91)  # 유효일수 90일
    data = do_login(TestClient(app), "old", PASSWORD)
    assert data["next"] == "password"


def test_csrf_and_session_timeout_and_logout(app, make_user, db):
    make_user("park", ["생산"])
    c = TestClient(app)
    do_login(c, "park", PASSWORD)
    token = c.headers.pop("X-CSRF-Token")
    r = c.post("/api/v1/da/FrmWDAWh/query", json={"cond": {}})
    assert r.status_code == 403  # CSRF 헤더 없음
    c.headers["X-CSRF-Token"] = token
    assert c.post("/api/v1/da/FrmWDAWh/query", json={"cond": {}}).status_code == 200
    # 세션종료 기준시간(30분) 지남
    with db() as s:
        sess = s.scalars(select(SySession)).all()[-1]
        sess.last_access_at = clock.now() - timedelta(minutes=31)
    assert c.get("/api/v1/auth/me").status_code == 401
    c2 = TestClient(app)
    do_login(c2, "park", PASSWORD)
    assert c2.post("/api/v1/auth/logout").status_code == 200
    assert c2.get("/api/v1/auth/me").status_code == 401


def test_unlock(app, make_user):
    make_user("cho", ["생산"])
    c = TestClient(app)
    do_login(c, "cho", PASSWORD)
    assert c.post("/api/v1/auth/unlock", json={"password": "Wrong!pw11"}).status_code == 403
    r = c.post("/api/v1/auth/unlock", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["csrf_token"]


# ---------------------------------------------------------------- 검토 지적(01 가): 로그인 응답·2단계 인증·세션 폐기


def _fail_msgs(client, user_id, password):
    r = client.post("/api/v1/auth/login", json={"user_id": user_id, "password": password})
    return r.status_code, r.json()["message"]


def test_login_failures_look_alike_until_password_is_right(app, client, make_user, db):
    """없는 ID·잠김·사용불가·비밀번호 틀림은 비밀번호가 맞기 전에는 같은 문구·같은 401. 맞은 뒤에만 사유를 알려 준다."""
    from erp.modules.sy.login import GENERIC_FAIL

    make_user("locked1", ["생산"])
    make_user("off1", ["생산"])
    make_user("ok1", ["생산"])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "locked1")).one().login_status = code("1001", "잠김")
        s.scalars(select(SyUser).where(SyUser.user_id == "off1")).one().login_status = code("1001", "영구중지")
    wrong = "Wrong!pass1"
    got = {_fail_msgs(client, u, wrong) for u in ("nobody1", "locked1", "off1", "ok1")}
    assert got == {(401, GENERIC_FAIL)}
    # 5번째 틀림으로 잠기는 순간도 같은 문구다
    for _ in range(5):
        assert _fail_msgs(client, "ok1", wrong) == (401, GENERIC_FAIL)
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "ok1")).one().login_status == code("1001", "잠김")
    # 비밀번호가 맞은 뒤에만 알려 준다
    assert "잠겼" in _fail_msgs(client, "locked1", PASSWORD)[1]
    assert "사용할 수 없는" in _fail_msgs(client, "off1", PASSWORD)[1]
    # 기록의 사유는 구분해 남긴다
    r = _results(db)
    assert r[:4] == [code("1022", "없는사용자"), code("1022", "잠김"), code("1022", "사용불가상태"), code("1022", "비밀번호오류")]


def test_unknown_user_still_verifies_a_hash_and_masks_input(app, client, monkeypatch, db):
    from erp.modules.sy import login as lg

    calls = []
    real = lg.verify_password
    monkeypatch.setattr(lg, "verify_password", lambda h, raw: calls.append(h) or real(h, raw))
    client.post("/api/v1/auth/login", json={"user_id": "Secret!pass99", "password": "x"})
    assert len(calls) == 1 and calls[0]  # 없는 ID도 더미 해시 검증을 한 번 돌린다
    with db() as s:
        row = s.scalars(select(SyLoginLog).order_by(SyLoginLog.log_seq.desc())).first()
        assert row.input_user_id == "Se***" and "Secret" not in row.input_user_id


def test_mfa_failures_add_to_fail_count_and_lock(app, client, db):
    """인증번호를 틀린 횟수도 계정의 실패 횟수에 합산된다. 다시 로그인해 인증번호를 새로 받아도 되돌아가지 않는다."""
    with db() as s:
        from erp.modules.sy.models import SyLoginPolicy

        s.get(SyLoginPolicy, 1).fail_limit = 3
    client.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})
    wrong = "123456" if last_mfa_code() != "123456" else "654321"
    assert client.post("/api/v1/auth/mfa", json={"code": wrong}).status_code == 401
    client.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})  # 다시 로그인해도
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().fail_count == 1
    assert client.post("/api/v1/auth/mfa", json={"code": wrong}).status_code == 401
    r = client.post("/api/v1/auth/mfa", json={"code": wrong})
    assert r.status_code == 401 and "잠겼" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().login_status == code("1001", "잠김")


def test_mfa_mail_not_resent_within_window(app, client):
    from datetime import timedelta

    from plant_common.mail import mailer

    ok = lambda: client.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})  # noqa: E731
    r = ok()
    assert r.json()["next"] == "mfa"
    n = len(mailer().sent)
    r2 = ok()  # 직전 발송 뒤 60초 안: 메일을 또 보내지 않고 앞 인증번호로 이어 간다
    assert r2.status_code == 200 and r2.json()["next"] == "mfa" and len(mailer().sent) == n
    assert client.post("/api/v1/auth/mfa", json={"code": last_mfa_code()}).status_code == 200  # 앞 번호가 그대로 쓰인다
    with clock.freeze(clock.now() + timedelta(seconds=61)):
        c2 = TestClient(app)
        assert c2.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD}).json()["next"] == "mfa"
        assert len(mailer().sent) == n + 1
        c3 = TestClient(app)
        c3.post("/api/v1/auth/login", json={"user_id": "admin", "password": ADMIN_PASSWORD})
        assert len(mailer().sent) == n + 1  # 새로 보낸 번호가 쓰이기 전에 또 로그인하면 다시 막힌다


def test_change_password_wrong_current_counts_and_locks(app, make_user, db):
    make_user("pwc", ["생산"])
    c = TestClient(app)
    do_login(c, "pwc", PASSWORD)
    for i in range(4):
        r = c.post("/api/v1/auth/password", json={"current_password": "Wrong!pass1", "new_password": "New!pass99"})
        assert r.status_code == 422
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "pwc")).one().fail_count == 4
    r = c.post("/api/v1/auth/password", json={"current_password": "Wrong!pass1", "new_password": "New!pass99"})
    assert r.status_code == 401 and "잠겼" in r.json()["message"]
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pwc")).one()
        assert u.login_status == code("1001", "잠김")
    assert c.get("/api/v1/auth/me").status_code == 401  # 세션도 끝났다


def test_password_change_revokes_other_sessions(app, make_user, db):
    make_user("pws", ["생산"])
    a, b = TestClient(app), TestClient(app)
    do_login(a, "pws", PASSWORD)
    do_login(b, "pws", PASSWORD)
    assert b.get("/api/v1/auth/me").status_code == 200
    r = a.post("/api/v1/auth/password", json={"current_password": PASSWORD, "new_password": "New!pass99"})
    assert r.status_code == 200
    assert a.get("/api/v1/auth/me").status_code == 200  # 본인 변경이면 지금 세션은 남는다
    assert b.get("/api/v1/auth/me").status_code == 401  # 다른 세션은 끝났다
    with db() as s:
        kinds = [x.revoke_kind for x in s.scalars(select(SySession).order_by(SySession.issued_at)) if x.revoked_at]
        assert kinds == ["강제"]


def test_cli_unlock_user(app, db):
    from erp.cli import unlock_user

    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one()
        u.login_status, u.fail_count = code("1001", "잠김"), 5
    with db() as s:
        msg = unlock_user(s, "admin")
        assert "잠김" in msg
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one()
        assert u.login_status == code("1001", "영구사용") and u.fail_count == 0
        log = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == u.user_seq)
                        .order_by(SyAccountChangeLog.log_seq.desc())).first()
        assert log.worker_user_seq is None and "시스템/CLI" in log.detail
    import pytest

    with db() as s, pytest.raises(LookupError):
        unlock_user(s, "nobody")


def test_user_today_follows_demo_clock(client, make_user):  # 화면의 "오늘"이 서버를 따른다(시연 기준일 ERP_DEMO_TODAY)
    from datetime import date

    make_user("td1")
    try:
        clock.set_today(date(2027, 1, 18))
        r = do_login(client, "td1", PASSWORD)
        assert r["user"]["today"] == "2027-01-18"
        assert client.get("/api/v1/auth/me").json()["user"]["today"] == "2027-01-18"
    finally:
        clock.set_today(None)
    assert client.get("/api/v1/auth/me").json()["user"]["today"] == clock.today().isoformat()
