"""화면 앱 제공(`main.py`): `/api`·`/if` 밖의 모든 경로에 `index.html`(백엔드-약속.md)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from plant_common.db import Database

from gw import main as gw_main
from gw.config import Settings


def _app(tmp_path, monkeypatch, *, with_dist: bool):
    dist = tmp_path / "dist"
    if with_dist:
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text("<html>그룹웨어</html>", encoding="utf-8")
        (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
        (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    monkeypatch.setattr(gw_main, "FRONTEND_DIST", dist)
    return gw_main.create_app(Settings(database_url="sqlite://", secret_key="k", enc_key="e", admin_password="x",
                                       secure_cookie=False, attach_dir="", mail_log=""), Database("sqlite://"))


def test_spa_fallback_serves_index_for_path_style_urls(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, with_dist=True))
    for path in ("/", "/login", "/dashboard", "/approval/docs/GW20261118-000007", "/settings/01-07", "/setup"):
        r = c.get(path)
        assert r.status_code == 200 and "그룹웨어" in r.text, path
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/favicon.svg").text == "<svg/>"
    assert "그룹웨어" in c.get("/..%2f..%2fpyproject.toml").text  # dist 밖 파일은 주지 않고 화면 앱으로


def test_spa_fallback_never_covers_api_and_if(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, with_dist=True))
    assert c.get("/api/v1/health").json() == {"status": "ok"}
    for path in ("/api/v1/gw/nothing", "/api/nothing", "/if/v1/gw/nothing", "/api"):
        r = c.get(path)
        assert r.status_code == 404 and "<html>" not in r.text, path


def test_no_dist_means_no_fallback(tmp_path, monkeypatch):
    c = TestClient(_app(tmp_path, monkeypatch, with_dist=False))
    assert c.get("/dashboard").status_code == 404
    assert c.get("/api/v1/health").status_code == 200
