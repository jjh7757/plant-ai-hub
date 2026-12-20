"""ERP 앱.

- `/api/v1/auth/…` 로그인, `/api/v1/sy/…` 메뉴·코드·코드도움·변경내역·결재·첨부
- `/api/v1/{모듈}/{프로그램ID}/…` 화면 API (등록된 화면마다 공용 라우터가 만든다)
- `/if/v1/…` 연동 수신 (`@if_endpoint`)
- `/` 화면 앱(`plant/erp/frontend/dist`가 있으면 정적 파일로)
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.health import db_health_response
from plant_common.integration import build_if_router
from plant_common.screen import ScreenApi, autodiscover
from plant_common.web import SessionAuth

from .config import BACKEND_DIR, Settings, load_settings
from .system import build_system

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"

SECURITY_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"same-origin")]


class SecurityHeaders:
    """모든 응답에 보안 헤더를 단다(ASGI 미들웨어: 요청 문맥을 건드리지 않는다). 이미 있는 헤더는 덮지 않는다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                have = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in SECURITY_HEADERS if k not in have]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    autodiscover("erp.modules")
    from .modules.sy.api import build_sy_router
    from .modules.sy.login import build_auth_router, load_principal
    from .modules.sy.services import ErpAuthProvider

    sa = SessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                     loader=load_principal, secure_cookie=settings.secure_cookie)
    api = ScreenApi(database=cfg.database, session_auth=sa, provider=ErpAuthProvider())

    # API 문서(/docs·/redoc·/openapi.json)는 설정(ERP_DOCS)이 켜졌을 때만 연다. `app.openapi()`를 직접 부르는 것은 그대로 된다.
    docs_on = bool(getattr(settings, "docs", False))
    app = FastAPI(title="ERP", version="0.1.0", docs_url="/docs" if docs_on else None,
                  redoc_url="/redoc" if docs_on else None, openapi_url="/openapi.json" if docs_on else None)
    install_error_handlers(app)

    app.add_middleware(SecurityHeaders)

    app.state.settings = settings
    app.state.system = cfg
    app.state.session_auth = sa

    @app.get("/api/v1/health", tags=["sy"])
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/health/db", tags=["sy"])
    def health_db():
        """DB까지 보는 생존 확인. 로그인·기록 없이 `SELECT 1`만 묻는다(AI 25 2.3절)."""
        return db_health_response(cfg.database)

    app.include_router(build_auth_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_sy_router(cfg.database, sa))
    app.include_router(api.common_router())
    app.include_router(api.router())
    app.include_router(build_if_router())
    if Path(FRONTEND_DIST).is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
