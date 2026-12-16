"""시연 서버의 바로 로그인(web/demo_login.py): 기본은 꺼짐, 적힌 사번만, 밖으로 나가는 주소는 받지 않는다."""

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from plant_common.web.demo_login import LOCKED, add_demo_login, safe_path


def _client(reason=None):
    opened = []

    def open_demo(user_id, request, response):
        opened.append(user_id)
        if reason is None:
            response.set_cookie("sess", "x", httponly=True)
        return reason

    r = APIRouter(prefix="/auth")
    add_demo_login(r, "T_DEMO_LOGIN", open_demo)
    app = FastAPI()
    app.include_router(r)
    return TestClient(app, follow_redirects=False), opened


@pytest.mark.parametrize("value", [None, "", " , "])
def test_off_by_default(monkeypatch, value):
    monkeypatch.delenv("T_DEMO_LOGIN", raising=False)
    if value is not None:
        monkeypatch.setenv("T_DEMO_LOGIN", value)
    c, opened = _client()
    assert c.post("/auth/demo?user=120015").status_code == 404 and opened == []


def test_only_listed_accounts(monkeypatch):
    monkeypatch.setenv("T_DEMO_LOGIN", "120015, 150012")
    c, opened = _client()
    r = c.post("/auth/demo?user=150012&next=/helpdesk")
    assert r.status_code == 303 and r.headers["location"] == "/helpdesk" and "sess=" in r.headers["set-cookie"]
    for bad in ("", "999999", "admin"):
        r = c.post("/auth/demo", params={"user": bad})
        assert r.status_code == 403 and "set-cookie" not in r.headers
    assert opened == ["150012"]
    # 주소를 여는 것(GET)만으로는 로그인되지 않는다. POST를 보내는 페이지만 온다
    r = c.get("/auth/demo?user=150012")
    assert r.status_code == 200 and "method=post" in r.text and "set-cookie" not in r.headers
    assert c.get("/auth/demo?user=999999").status_code == 403
    assert opened == ["150012"]


def test_admin_cannot_be_listed(monkeypatch):
    monkeypatch.setenv("T_DEMO_LOGIN", "120015,hubadmin")
    with pytest.raises(ValueError, match="hubadmin"):
        _client()


def test_refused_account_gets_no_cookie(monkeypatch):
    monkeypatch.setenv("T_DEMO_LOGIN", "150012")
    c, _ = _client(LOCKED)
    r = c.post("/auth/demo?user=150012")
    assert r.status_code == 403 and LOCKED in r.text and "set-cookie" not in r.headers


@pytest.mark.parametrize("raw", ["https://x.example", "//x.example", "/\\x.example", "/a\nb", "", "x"])
def test_next_stays_inside(raw):
    assert safe_path(raw) == "/"
