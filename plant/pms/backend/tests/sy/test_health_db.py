"""DB까지 보는 생존 확인 `/api/v1/pms/health/db`(AI 25 2.3절)."""

from __future__ import annotations

SECRET = "비밀접속정보-xyz"


class _BrokenEngine:
    def connect(self):
        raise RuntimeError(f"connection refused password={SECRET}")


def test_health_db_ok_without_login(client):
    r = client.get("/api/v1/pms/health/db")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok"}
    assert "set-cookie" not in r.headers  # 세션을 만들지 않는다
    assert client.get("/api/v1/pms/health").json() == {"status": "ok"}  # 기존 health는 그대로


def test_health_db_fails_with_503_and_no_error_text(app, client):
    database = app.state.system.database
    real = database.engine
    database.engine = _BrokenEngine()
    try:
        r = client.get("/api/v1/pms/health/db")
        assert client.get("/api/v1/pms/health").status_code == 200  # 웹은 살아 있고 DB만 실패
    finally:
        database.engine = real
    assert r.status_code == 503
    assert r.json() == {"status": "fail", "db": "fail"}
    assert SECRET not in r.text
