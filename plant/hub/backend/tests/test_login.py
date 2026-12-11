"""로그인 (AI 01 2.1절, ERP 로그인 모듈에서 옮긴 규칙)."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common.mail import mailer

from hub.modules.au.models import AuEvent
from hub.modules.sy.login import unlock_user
from hub.modules.sy.models import SyLoginLog, SySession, SyUser
from hub.modules.sy.services import issue_setup_link

from .conftest import ADMIN_PASSWORD, PASSWORD, do_login, last_mail_code


def _events(db, name):
    with db() as s:
        return list(s.scalars(select(AuEvent).where(AuEvent.event == name).order_by(AuEvent.seq)))


def test_hubadmin_always_needs_mfa(client):
    # 01 2.1절 관리자 hubadmin: 2단계 인증 필수
    r = client.post("/api/v1/auth/login", json={"user_id": "hubadmin", "password": ADMIN_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "mfa" and r.json()["csrf_token"] is None
    assert "인증번호" in mailer().sent[-1].subject
    r = client.post("/api/v1/auth/mfa", json={"code": "000000" if last_mail_code() != "000000" else "111111"})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/mfa", json={"code": last_mail_code()})
    assert r.status_code == 200 and r.json()["next"] == "done" and "IT-OPS" in r.json()["user"]["groups"]


def test_itops_needs_mfa_but_emp_does_not(app, make_user):
    # 01 2.1절: IT-OPS는 로그인 때 필수, 다른 그룹은 로그인 때 없음
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    make_user("150012", ["EMP"], name="김도윤")
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"user_id": "120015", "password": PASSWORD})
    assert r.json()["next"] == "mfa"
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/login", json={"user_id": "150012", "password": PASSWORD})
    assert r.json()["next"] == "done" and r.json()["user"]["name"] == "김도윤"
    # 세션의 2단계 인증 시각: IT-OPS 세션에만 남는다
    do_login(c, "120015", PASSWORD)
    with app.state.system.database.session() as s:
        rows = {u.user_id: sess.mfa_at for sess, u in s.execute(select(SySession, SyUser).join(SyUser, SyUser.user_seq == SySession.user_seq))}
    assert rows["120015"] is not None and rows["150012"] is None


def test_lock_after_five_failures_and_same_message(client, make_user, db):
    make_user("150012")
    r_none = client.post("/api/v1/auth/login", json={"user_id": "nobody", "password": "x"})
    msgs = []
    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={"user_id": "150012", "password": "wrong-pass"})
        assert r.status_code == 401
        msgs.append(r.json()["message"])
    # 없는 ID와 틀린 비밀번호는 같은 문구
    assert set(msgs) == {r_none.json()["message"]}
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "150012")).one()
        from plant_common.codes import code_name

        assert code_name(u.login_status) == "잠김"
    # 잠긴 뒤에는 맞는 비밀번호여야 잠김을 알린다
    r = client.post("/api/v1/auth/login", json={"user_id": "150012", "password": "wrong-pass"})
    assert r.json()["message"] == r_none.json()["message"]
    r = client.post("/api/v1/auth/login", json={"user_id": "150012", "password": PASSWORD})
    assert r.status_code == 401 and "잠겼" in r.json()["message"]
    # 서버에서 푼다
    with db() as s:
        assert "잠김 → 사용" in unlock_user(s, "150012")
    assert client.post("/api/v1/auth/login", json={"user_id": "150012", "password": PASSWORD}).status_code == 200
    # 로그인 기록은 사유를 나눠 남기고, 없는 ID의 입력값은 가린다
    with db() as s:
        inputs = [x.input_user_id for x in s.scalars(select(SyLoginLog))]
    assert "no***" in inputs and "nobody" not in inputs
    # 감사 기록: 로그인실패 6건 이상, 로그인 1건
    assert len(_events(db, "로그인실패")) >= 6 and len(_events(db, "로그인")) == 1


def test_wrong_mfa_counts_toward_lock(client, make_user, db):
    make_user("120015", ["EMP", "IT-OPS"])
    for i in range(5):
        r = client.post("/api/v1/auth/login", json={"user_id": "120015", "password": PASSWORD})
        if r.json().get("next") != "mfa":
            break
        client.post("/api/v1/auth/mfa", json={"code": "999999" if last_mail_code() != "999999" else "888888"})
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "120015")).one()
        assert u.fail_count >= 1


def test_setup_link_first_password(app, client, make_user, db):
    # 01 2.1절: 허브는 비밀번호를 만들어 주지 않는다. 설정 링크(일회용, 24시간)를 ERP 메일로 보낸다
    make_user("150012", password=None, email="kdy@example.invalid")
    r = client.post("/api/v1/auth/login", json={"user_id": "150012", "password": "anything"})
    assert r.status_code == 401
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "150012")).one()
        assert issue_setup_link(s, u) == "kd***@example.invalid"
    m = mailer().sent[-1]
    assert m.to == "kdy@example.invalid" and "/setup#" in m.body
    token = re.search(r"/setup#(\S+)", m.body).group(1)
    weak = client.post("/api/v1/auth/setup", json={"token": token, "new_password": "short"})
    assert weak.status_code == 422
    ok = client.post("/api/v1/auth/setup", json={"token": token, "new_password": "New!pass99"})
    assert ok.status_code == 200, ok.text
    again = client.post("/api/v1/auth/setup", json={"token": token, "new_password": "New!pass98"})
    assert again.status_code == 422 and again.json()["code"] == "link_invalid"
    assert client.post("/api/v1/auth/login", json={"user_id": "150012", "password": "New!pass99"}).status_code == 200
    # 토큰 원문은 DB에 없다
    from hub.modules.sy.models import SySetupLink

    with db() as s:
        assert all(token not in (x.token_hash or "") for x in s.scalars(select(SySetupLink)))


def test_reissued_setup_link_invalidates_old(client, make_user, db):
    make_user("150012", password=None)
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "150012")).one()
        issue_setup_link(s, u)
    t1 = re.search(r"/setup#(\S+)", mailer().sent[-1].body).group(1)
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "150012")).one()
        issue_setup_link(s, u)
    assert client.post("/api/v1/auth/setup", json={"token": t1, "new_password": "New!pass99"}).status_code == 422


def test_session_csrf_logout_and_security_headers(login):
    c = login("hubadmin", ADMIN_PASSWORD)
    r = c.get("/api/v1/auth/me")
    assert r.status_code == 200 and r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    tok = c.headers.pop("X-CSRF-Token")
    assert c.post("/api/v1/auth/logout").status_code == 403  # CSRF 없음
    c.headers["X-CSRF-Token"] = tok
    assert c.post("/api/v1/auth/logout").status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 401


def test_stopped_user_cannot_login(client, make_user, db):
    make_user("150012")
    with db() as s:
        from plant_common.codes import code

        s.scalars(select(SyUser).where(SyUser.user_id == "150012")).one().login_status = code("1001", "중지")
    r = client.post("/api/v1/auth/login", json={"user_id": "150012", "password": PASSWORD})
    assert r.status_code == 401 and "사용할 수 없는" in r.json()["message"]
