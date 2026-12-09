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
    assert r.status_code == 401 and "잠겼" in r.json()["message"]
    # 잠긴 뒤에는 맞는 비밀번호도 안 된다
    r = client.post("/api/v1/auth/login", json={"user_id": "kim", "password": PASSWORD})
    assert r.status_code == 401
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
