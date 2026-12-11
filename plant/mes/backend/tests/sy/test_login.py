"""01 7.3절 관리 화면 로그인: 순서별 실패, 잠김, 임시 비밀번호 강제, 세션 만료, CSRF, 비밀번호 정책, 쿠키."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.sy.models import SyAccountChangeLog, SyLoginLog, SyPwHistory, SySession, SyUser

from .. import conftest as cf
from ..conftest import ADMIN_PASSWORD, PASSWORD, do_login

A = "/api/v1/mes/auth"
GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."


def _last_result(db) -> str:
    with db() as s:
        return s.scalars(select(SyLoginLog).order_by(SyLoginLog.log_seq.desc())).first().result


def _login(c, uid, pw=PASSWORD):
    return c.post(f"{A}/login", json={"user_id": uid, "password": pw})


def test_admin_login_and_me(client, db):  # 01 7.3 5, 백엔드 약속 1절
    r = _login(client, "mesadmin", ADMIN_PASSWORD)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["next"] == "done" and body["csrf_token"] and body["user"]["user_id"] == "mesadmin"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie  # 7.3 5
    me = client.get(f"{A}/me").json()
    assert me["user"]["is_admin"] is True and me["screen_lock_minutes"] == 15 and me["must_change_password"] is False
    assert me["csrf_token"] == body["csrf_token"]
    assert _last_result(db) == code("1502", "성공")
    with db() as s:  # 서버에는 토큰의 해시만(6.0)
        sess = s.scalars(select(SySession)).first()
        assert len(sess.session_hash) == 64 and client.cookies.get("mes_session") != sess.session_hash


def test_me_biz_unit_is_workers_plant(make_user, login_as):  # 백엔드 약속 1절: biz_unit_* = 공장
    make_user("tkim", ["VIEWER"], plant="TP1")
    c = login_as("tkim")
    u = c.get(f"{A}/me").json()["user"]
    assert u["biz_unit_cd"] == "TP1" and u["biz_unit_seq"] and u["emp_no"] == "Ttkim" and u["emp_seq"]


def test_step1_unknown_and_system_accounts(client, db):  # 01 7.3 1: 없는사용자, 로그인 불가 계정
    r = _login(client, "no-such-user")
    assert r.status_code == 401 and r.json()["message"] == "사용자ID 또는 비밀번호가 맞지 않습니다."
    assert _last_result(db) == code("1502", "없는사용자")
    assert _login(client, "SYSTEM").status_code == 401
    assert _last_result(db) == code("1502", "없는사용자")


def test_step2_status_and_worker(client, make_user, db):  # 01 7.3 2: 사용자상태·기간·재직
    make_user("tstop", status="영구중지")
    make_user("tperiod", status="기간사용", use_from=date(2000, 1, 1), use_to=date(2000, 12, 31))
    make_user("tleave", work_status="휴직")
    for uid in ("tstop", "tperiod", "tleave"):
        r = _login(client, uid)
        assert r.status_code == 401 and r.json()["message"] == "사용자ID 또는 비밀번호가 맞지 않습니다."
        assert _last_result(db) == code("1502", "사용불가상태"), uid
    make_user("tinper", status="기간사용", use_from=date(2000, 1, 1), use_to=date(2999, 12, 31))
    assert _login(client, "tinper").status_code == 200


def test_step3_wrong_password_locks(client, make_user, db):  # 01 7.3 3: 실패 5회 → 잠김
    u = make_user("tlock")
    for _ in range(4):
        assert _login(client, "tlock", "Wrong!pass9").status_code == 401
        assert _last_result(db) == code("1502", "비밀번호오류")
    assert _login(client, "tlock", "Wrong!pass9").status_code == 401
    assert _last_result(db) == code("1502", "잠김")
    assert _login(client, "tlock", PASSWORD).status_code == 401  # 잠긴 뒤에는 맞는 비밀번호도 안 된다
    assert _last_result(db) == code("1502", "잠김")
    with db() as s:
        row = s.get(SyUser, u.user_seq)
        assert row.user_status == code("1501", "잠김") and row.fail_count == 5
        kinds = [x.work_kind for x in s.scalars(select(SyAccountChangeLog)
                                                 .where(SyAccountChangeLog.target_seq == u.user_seq))]
        assert kinds.count(code("1530", "로그인실패")) == 5 and code("1530", "상태변경") in kinds


def test_success_resets_fail_count(client, make_user, db):  # 01 7.3 5: 실패 횟수 0
    u = make_user("treset")
    _login(client, "treset", "Wrong!pass9")
    assert _login(client, "treset").status_code == 200
    with db() as s:
        assert s.get(SyUser, u.user_seq).fail_count == 0


def test_step4_temp_password_forces_change(client, make_user):  # 01 7.3 4, 5.1 비밀번호 변경 창
    make_user("ttemp", ["VIEWER"], temp=True)
    data = do_login(client, "ttemp", PASSWORD)
    assert data["next"] == "password"
    assert client.get(f"{A}/me").json()["must_change_password"] is True
    r = client.get("/api/v1/mes/sy/menu")
    assert r.status_code == 403 and r.json()["code"] == "password_change_required"  # 바꾸기 전에는 다른 화면 불가
    bad = client.post(f"{A}/password", json={"current_password": PASSWORD, "new_password": "short"})
    assert bad.status_code == 422
    ok = client.post(f"{A}/password", json={"current_password": PASSWORD, "new_password": "New!pass22"})
    assert ok.status_code == 200 and ok.json()["next"] == "done"
    assert client.get("/api/v1/mes/sy/menu").status_code == 200


def test_step4_expired_password(client, make_user, db):  # 01 7.3 4: 유효일수(90일) 지남
    u = make_user("texp")
    with db() as s:
        s.get(SyUser, u.user_seq).pw_changed_at = clock.now() - timedelta(days=91)
    assert do_login(client, "texp", PASSWORD)["next"] == "password"


def test_password_policy(client, make_user, db):  # 01 7.3 끝: 길이·반복·문자 종류·재사용·사번 포함 (ERP 01 7.4)
    u = make_user("tpol", emp_no="T77123")
    do_login(client, "tpol", PASSWORD)

    def chg(cur, new):
        return client.post(f"{A}/password", json={"current_password": cur, "new_password": new})

    assert chg("Wrong!pass9", "Good!pass77").status_code == 422  # 현재 비밀번호 틀림
    for bad in ("Ab!1", "Aaaa!pass1", "nodigit!pw", "nospecial12", "x!T77123abc", PASSWORD):
        r = chg(PASSWORD, bad)
        assert r.status_code == 422, bad
    assert chg(PASSWORD, "Good!pass77").status_code == 200
    with db() as s:
        assert s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)).first() is not None
        assert s.get(SyUser, u.user_seq).pw_type == code("1535", "인증")
    assert chg("Good!pass77", PASSWORD).status_code == 422  # 최근 3회 재사용 금지


def test_session_timeout(client, make_user, db):  # 01 7.3: 마지막 요청 뒤 30분 → 세션만료
    make_user("tsess", ["VIEWER"])
    do_login(client, "tsess", PASSWORD)
    t0 = clock.now()
    with clock.freeze(t0 + timedelta(minutes=29)):
        assert client.get(f"{A}/me").status_code == 200  # 마지막 접근이 갱신된다
    with clock.freeze(t0 + timedelta(minutes=58)):
        assert client.get(f"{A}/me").status_code == 200
    with clock.freeze(t0 + timedelta(minutes=89)):
        assert client.get(f"{A}/me").status_code == 401
    with db() as s:
        sess = s.scalars(select(SySession)).first()
        assert sess.end_kind == code("1504", "세션만료")
        log = s.scalars(select(SyLoginLog).where(SyLoginLog.session_hash == sess.session_hash)).one()
        assert log.logout_kind == code("1504", "세션만료")


def test_csrf_required(app, make_user):  # 01 7.3 세션: GET이 아닌 요청은 CSRF 헤더
    make_user("tcsrf", ["VIEWER"])
    c = TestClient(app)
    do_login(c, "tcsrf", PASSWORD)
    token = c.headers.pop("X-CSRF-Token")
    r = c.post(f"{A}/logout")
    assert r.status_code == 403
    c.headers["X-CSRF-Token"] = token
    assert c.post(f"{A}/logout").status_code == 200
    assert c.get(f"{A}/me").status_code == 401  # 로그아웃 뒤 세션 없음


def test_logout_records(client, make_user, db):  # 01 7.15 로그아웃 기록
    make_user("tout", ["VIEWER"])
    do_login(client, "tout", PASSWORD)
    client.post(f"{A}/logout")
    with db() as s:
        log = s.scalars(select(SyLoginLog).where(SyLoginLog.input_user_id == "tout")).one()
        assert log.logout_kind == code("1504", "사용자") and log.logout_at is not None


def test_unlock(client, make_user):  # 01 7.3 화면잠금: 비밀번호를 다시 넣어야 풀린다
    make_user("tunl", ["VIEWER"])
    do_login(client, "tunl", PASSWORD)
    assert client.post(f"{A}/unlock", json={"password": "Wrong!pass9"}).status_code == 403
    r = client.post(f"{A}/unlock", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["csrf_token"]


def test_locked_session_ends_when_status_changes(client, make_user, db):  # 계정을 쓸 수 없게 되면 세션도 끝
    u = make_user("tkick", ["VIEWER"])
    do_login(client, "tkick", PASSWORD)
    with db() as s:
        s.get(SyUser, u.user_seq).user_status = code("1501", "영구중지")
    assert client.get(f"{A}/me").status_code == 401


def test_integration_account_cannot_login_to_admin_screen(client, db):  # 01 5.1·5.30·8.6: 연동 계정 ID로 관리 화면 로그인은 거절된다
    r = _login(client, "erp-to-mes", "아무비밀번호1!")
    assert r.status_code == 401 and r.json()["message"] == GENERIC_FAIL
    assert "mes_session" not in client.cookies
    with db() as s:
        lg = s.scalars(select(SyLoginLog).order_by(SyLoginLog.log_seq.desc())).first()
        assert lg.input_user_id == "erp-to-mes" and lg.result == code("1502", "없는사용자", session=s)
        assert s.scalars(select(SyUser).where(SyUser.user_id == "erp-to-mes")).first() is None  # 사용자 표에 없는 별도 계정


def test_secure_cookie_default_on_and_all_three_cookies_secure(tmp_path, monkeypatch):  # 01 7.3·7.4: 세션·pop_term·pop_sess는 Secure
    from types import SimpleNamespace

    from fastapi import Response

    from plant_common.db import Database

    from mes.config import load_settings
    from mes.db import Base
    from mes.main import create_app
    from mes.modules.sy import pop_services
    from mes.seed import run_all

    monkeypatch.delenv("MES_SECURE_COOKIE", raising=False)
    assert load_settings().secure_cookie is True  # 기본 켜짐
    monkeypatch.setenv("MES_SECURE_COOKIE", "0")
    assert load_settings().secure_cookie is False  # 끌 수 있다
    st = cf._settings()
    st.secure_cookie = True
    st.attach_dir = str(tmp_path / "attach")
    database = Database("sqlite://")
    app = create_app(st, database)
    Base.metadata.create_all(database.engine)
    with database.session() as s:
        run_all(s)
    try:
        c = TestClient(app, base_url="https://testserver")
        r = _login(c, "mesadmin", ADMIN_PASSWORD)
        assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()  # 세션 쿠키
        req = SimpleNamespace(app=app)
        for name in ("pop_term", "pop_sess"):  # POP 쿠키도 같은 설정을 따른다
            resp = Response()
            pop_services._set_cookie(req, resp, name, "x")
            assert "secure" in resp.headers["set-cookie"].lower(), name
    finally:
        database.dispose()


def test_login_head_info_is_public_and_only_company_name(client, db):  # 01 5.1 머리: 회사 표시 이름(로그인 전에 읽는다)
    r = client.get(f"{A}/info")  # 로그인하지 않은 채로
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"company_name", "system_name"} and body["system_name"] == "MES"
    from mes.modules.sy.seed.s140_env import COMPANY_NAME

    assert body["company_name"] == COMPANY_NAME


def test_user_today_follows_demo_clock(client):  # 화면의 "오늘"이 서버를 따른다(시연 기준일 MES_DEMO_TODAY)
    try:
        clock.set_today(date(2027, 1, 18))
        r = _login(client, "mesadmin", ADMIN_PASSWORD)
        assert r.status_code == 200, r.text
        assert r.json()["user"]["today"] == "2027-01-18"
        assert client.get(f"{A}/me").json()["user"]["today"] == "2027-01-18"
    finally:
        clock.set_today(None)
    assert client.get(f"{A}/me").json()["user"]["today"] == clock.today().isoformat()
