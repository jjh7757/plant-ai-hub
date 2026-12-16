"""시연 서버의 바로 로그인(plant_common.web.demo_login): 설정이 없으면 없는 주소, 켜면 적힌 사번만 세션이 열린다."""

import pytest
from fastapi.testclient import TestClient

P = "/api/v1/pms/auth"


@pytest.fixture()
def demo(monkeypatch, app):
    from pms.main import create_app

    monkeypatch.setenv("PMS_DEMO_LOGIN", "150012")
    return TestClient(create_app(app.state.settings, app.state.system.database), follow_redirects=False)


def test_off_unless_configured(app):
    assert TestClient(app).post(f"{P}/demo?user=150012").status_code in (404, 405)


def test_listed_account_gets_session(demo):
    r = demo.post(f"{P}/demo?user=150012&next=//evil.example")
    assert r.status_code == 303 and r.headers["location"] == "/"
    me = demo.get(f"{P}/me")
    assert me.status_code == 200 and me.json()["user"]["user_id"] == "150012"


def test_other_account_refused(demo):
    assert demo.post(f"{P}/demo?user=admin").status_code == 403
    assert demo.get(f"{P}/me").status_code == 401
