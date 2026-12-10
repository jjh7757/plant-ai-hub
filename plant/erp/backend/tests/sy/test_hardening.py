"""ERP 01 검토 지적(가) 하: 보안 응답 헤더, API 문서 노출, 운영 설정 거부, 비ASCII CSRF 헤더."""

import pytest
from fastapi.testclient import TestClient

from plant_common.db import Database

from erp.config import DEV_ENC_KEY, DEV_SECRET, load_settings
from erp.main import create_app

from ..conftest import _settings


def test_security_headers_on_every_response(client):
    for url in ("/api/v1/health", "/api/v1/auth/me", "/nowhere"):
        h = client.get(url).headers
        assert h["x-content-type-options"] == "nosniff", url
        assert h["x-frame-options"] == "DENY", url
        assert h["referrer-policy"] == "same-origin", url


def test_api_docs_closed_by_default_open_by_setting(app, client):
    for url in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(url).status_code == 404, url
    assert app.openapi()["info"]["title"] == "ERP"  # 직접 부르는 것은 그대로 된다
    st = _settings()
    st.docs = True
    on = TestClient(create_app(st, Database("sqlite://")))
    assert on.get("/openapi.json").status_code == 200 and on.get("/docs").status_code == 200


def test_non_ascii_csrf_header_is_403_not_500(app, admin):
    r = admin.post("/api/v1/da/FrmWDAWh/query", json={"cond": {}}, headers={"X-CSRF-Token": "토큰".encode("utf-8")})
    assert r.status_code == 403
    from plant_common.security import same

    assert same("é", "abc") is False and same("abc", "abc") is True and same(None, "x") is False


def test_prod_refuses_dev_keys_and_turns_on_secure_cookie(monkeypatch):
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    for k in ("ERP_SECRET_KEY", "ERP_ENC_KEY", "ERP_ENV", "ERP_SECURE_COOKIE", "ERP_DOCS"):
        monkeypatch.delenv(k, raising=False)
    dev = load_settings()  # 기본(개발)은 경고만
    assert dev.env == "dev" and dev.secure_cookie is False and dev.docs is False
    monkeypatch.setenv("ERP_ENV", "prod")
    with pytest.raises(SystemExit):
        load_settings()  # 비밀키가 없다
    monkeypatch.setenv("ERP_SECRET_KEY", DEV_SECRET)
    monkeypatch.setenv("ERP_ENC_KEY", "x" * 32)
    with pytest.raises(SystemExit):
        load_settings()  # 저장소에 공개된 개발용 비밀키
    monkeypatch.setenv("ERP_SECRET_KEY", "a-long-random-secret-for-test-only-123456")
    monkeypatch.setenv("ERP_ENC_KEY", DEV_ENC_KEY)
    with pytest.raises(SystemExit):
        load_settings()  # 저장소에 공개된 개발용 암호화 키
    monkeypatch.setenv("ERP_ENC_KEY", "another-random-enc-key-for-test-only-123")
    prod = load_settings()
    assert prod.is_prod and prod.secure_cookie is True
