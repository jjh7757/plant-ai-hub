"""AI 허브 앱 (포트 8500).

- `/api/v1/auth/…` 로그인(ERP에서 옮김), `/api/v1/ag/…`·`/api/v1/hd/…`·`/api/v1/au/…`·`/api/v1/lg/…` 사람이 부르는 허브 API
- `/agent/v1/…` 에이전트 API(01 3.4절)
- `/if/v1/hub/…` 연동 수신 IF-AI-21·22·23(공용 `@if_endpoint`)
- 화면(React)은 다음 단계다.
"""

from __future__ import annotations

from fastapi import FastAPI

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.integration import build_if_router
from plant_common.screen.base import autodiscover
from plant_common.web import SessionAuth

from .config import Settings, load_settings
from .system import build_system

SECURITY_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"same-origin"),
                    (b"cache-control", b"no-store")]


class SecurityHeaders:
    """모든 응답에 보안 헤더를 단다(ERP `main.py`에서 옮김. ASGI 미들웨어). 이미 있는 헤더는 덮지 않는다.
    허브는 토큰·비밀을 응답에 싣는 일이 있어 `Cache-Control: no-store`를 더했다."""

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


def discover() -> list[str]:
    return autodiscover("hub.modules", ("jobs", "interfaces"))


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    from .modules.lg.gateway import startup_check

    startup_check(settings)  # hub.toml [lg] 검사: 추론 프로필·다른 리전·생각 켬이면 여기서 멈춘다(네트워크 없음)
    discover()
    from .modules.ag.admin_api import build_admin_router
    from .modules.ag.api import build_agent_router
    from .modules.ap.api import build_ap_router
    from .modules.lg.api import build_lg_router
    from .modules.sy.login import build_auth_router, load_principal

    sa = SessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                     loader=load_principal, secure_cookie=settings.secure_cookie)
    docs_on = bool(settings.docs)
    app = FastAPI(title="AI 허브", version="0.1.0", docs_url="/docs" if docs_on else None,
                  redoc_url="/redoc" if docs_on else None, openapi_url="/openapi.json" if docs_on else None)
    install_error_handlers(app)
    app.add_middleware(SecurityHeaders)
    app.state.settings = settings
    app.state.system = cfg
    app.state.session_auth = sa

    @app.get("/api/v1/health", tags=["sy"])
    def health():
        return {"status": "ok"}

    app.include_router(build_auth_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_admin_router(cfg.database, sa))
    app.include_router(build_ap_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_lg_router(cfg.database, sa))
    app.include_router(build_agent_router(cfg.database))
    app.include_router(build_if_router())
    return app
