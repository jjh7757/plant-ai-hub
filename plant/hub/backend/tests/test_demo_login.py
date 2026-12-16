"""시연 서버의 바로 로그인: 로그인 2단계 인증을 건너뛰어도 세션에 인증 시각은 남지 않고, 잠긴 계정은 열리지 않는다."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common.mail import mailer

from hub.modules.au.models import AuEvent
from hub.modules.sy.models import SySession

from .conftest import PASSWORD


def _demo_app(monkeypatch, app):
    from hub.main import create_app

    monkeypatch.setenv("HUB_DEMO_LOGIN", "120015,150012")
    return create_app(app.state.settings, app.state.system.database)


def test_off_unless_configured(client, make_user):
    make_user("120015", ["EMP", "IT-OPS"])
    assert client.post("/api/v1/auth/demo?user=120015").status_code in (404, 405)


def test_opens_session_without_mail_code(monkeypatch, app, make_user, db):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    c = TestClient(_demo_app(monkeypatch, app), follow_redirects=False)
    sent = len(mailer().sent)
    r = c.post("/api/v1/auth/demo?user=120015&next=/investigations")
    assert r.status_code == 303 and r.headers["location"] == "/investigations" and len(mailer().sent) == sent
    me = c.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["user"]["name"] == "서동민"
    with db() as s:
        assert s.scalars(select(SySession)).one().mfa_at is None
        ev = s.scalars(select(AuEvent).where(AuEvent.event == "로그인")).all()[-1]
        assert ev.actor_id == "120015" and "시연 바로 로그인" in str(ev.detail)


def test_locked_account_stays_locked(monkeypatch, app, make_user):
    make_user("150012")
    c = TestClient(_demo_app(monkeypatch, app), follow_redirects=False)
    for _ in range(5):
        c.post("/api/v1/auth/login", json={"user_id": "150012", "password": PASSWORD + "x"})
    r = c.post("/api/v1/auth/demo?user=150012")
    assert r.status_code == 403 and "잠겨" in r.text
    assert c.get("/api/v1/auth/me").status_code == 401
