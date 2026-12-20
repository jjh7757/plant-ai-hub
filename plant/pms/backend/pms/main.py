"""PMS 앱.

- `/api/v1/pms/auth/…` 로그인, `/api/v1/pms/sy/…` 메뉴·코드·코드도움
- `/api/v1/pms/{모듈}/{화면 ID}/…` 화면 API (등록된 화면마다 공용 라우터가 만든다)
- `/if/v1/pms/…` 연동 수신 (`@if_endpoint`)
- `/` 화면 앱(`plant/pms/frontend/dist`가 있으면 정적 파일로)
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.health import db_health_response
from plant_common.integration import build_if_router
from plant_common.screen import autodiscover
from plant_common.web import SessionAuth

from .config import BACKEND_DIR, Settings, load_settings
from .screenbase import PmsScreenApi
from .system import build_system

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    autodiscover("pms.modules")
    from .modules.sy.api import build_sy_router
    from .modules.sy.login import build_auth_router, load_principal
    from .modules.sy.nt_api import build_nt_router

    sa = SessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                     loader=load_principal, secure_cookie=settings.secure_cookie)
    api = PmsScreenApi(database=cfg.database, session_auth=sa)

    app = FastAPI(title="PMS", version="0.1.0")
    install_error_handlers(app)
    app.state.settings = settings
    app.state.system = cfg
    app.state.session_auth = sa

    @app.get("/api/v1/pms/health", tags=["sy"])
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/pms/health/db", tags=["sy"])
    def health_db():
        """DB까지 보는 생존 확인. 로그인·기록 없이 `SELECT 1`만 묻는다(AI 25 2.3절)."""
        return db_health_response(cfg.database)

    app.include_router(build_auth_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_sy_router(cfg.database, sa))
    app.include_router(build_nt_router(cfg.database, sa))
    app.include_router(api.common_router())
    app.include_router(api.router())
    app.include_router(build_if_router())
    if Path(FRONTEND_DIST).is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
