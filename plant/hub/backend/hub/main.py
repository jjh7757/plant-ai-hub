"""AI 허브 앱 (포트 8500).

- `/api/v1/auth/…` 로그인(ERP에서 옮김), `/api/v1/ag/…`·`/api/v1/hd/…`·`/api/v1/au/…`·`/api/v1/lg/…` 사람이 부르는 허브 API
- `/agent/v1/…` 에이전트 API(01 3.4절)
- `/if/v1/hub/…` 연동 수신 IF-AI-21~24(공용 `@if_endpoint`)
- `/api/v1/{sy,bf,op,au,lg,ag,hd}/…` 화면용 읽기 API(`hub/modules/*/screen_api.py`)
- `/` 화면 앱(`plant/hub/frontend/dist`가 있으면). 화면 주소가 경로 꼴이라 `/api`·`/agent`·`/if` 밖의 모든 경로에 `index.html`을 준다.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.health import db_health_response
from plant_common.integration import build_if_router
from plant_common.screen.base import autodiscover
from plant_common.web import SessionAuth

from .config import Settings, load_settings
from .system import build_system

BACKEND_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"
API_PREFIXES = ("api/", "agent/", "if/")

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
    from .modules.rt.config import startup_check as rt_startup_check

    rt_startup_check(settings)  # hub.toml [rt] 검사: 판독 서버 주소가 사내(루프백·사설 숫자 IP)가 아니면 여기서 멈춘다
    from .modules.sg.config import startup_check as sg_startup_check

    sg_startup_check(settings)  # hub.toml [sg] 검사: 모르는 키·틀린 값이면 여기서 멈춘다
    from .modules.kb.config import startup_check as kb_startup_check

    kb_startup_check(settings)  # hub.toml [kb] 검사: 모르는 키·만들지 않은 검색 방식(mode)이면 여기서 멈춘다
    from .modules.op.watch import startup_check as watch_startup_check

    watch_startup_check(settings)  # hub.toml [op.watch] 검사: 모르는 키·틀린 값이면 여기서 멈춘다
    from .modules.op.accounts import startup_check as accounts_startup_check

    accounts_startup_check(settings)  # hub.toml [op.accounts] 검사: 모르는 키·틀린 값이면 여기서 멈춘다
    from .modules.op.recon import startup_check as recon_startup_check

    recon_startup_check(settings)  # hub.toml [op.recon] 검사: 모르는 키·틀린 흐름·범위 밖 값이면 여기서 멈춘다
    from .modules.op.renotify import startup_check as renotify_startup_check

    renotify_startup_check(settings)  # hub.toml [op.notify] 검사: 모르는 키·틀린 값이면 여기서 멈춘다
    from .modules.op.storm import startup_check as storm_startup_check

    storm_startup_check(settings)  # hub.toml [op.storm] 검사: 모르는 키·틀린 이름·자기 자신에게 기대기·두 공용 기반에 든 자산이면 여기서 멈춘다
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

    @app.get("/api/v1/health/db", tags=["sy"])
    def health_db():
        """DB까지 보는 생존 확인(AI 25 2.3절). 로그인이 필요 없고 기록을 남기지 않으며 오류 글을 싣지 않는다. 기존 `/health`는 바꾸지 않는다."""
        return db_health_response(cfg.database)

    app.include_router(build_auth_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_admin_router(cfg.database, sa))
    app.include_router(build_ap_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_lg_router(cfg.database, sa))
    app.include_router(build_agent_router(cfg.database))
    app.include_router(build_if_router())
    # 화면용 읽기 API(목록·상세). 위 API의 동작은 바꾸지 않는다
    from .modules.ag.screen_api import build_ag_screen_router
    from .modules.au.screen_api import build_au_screen_router
    from .modules.bf.screen_api import build_bf_screen_router
    from .modules.kb.screen_api import build_kb_screen_router
    from .modules.lg.screen_api import build_lg_screen_router
    from .modules.op.screen_api import build_op_screen_router
    from .modules.sy.screen_api import build_sy_screen_router

    for build in (build_sy_screen_router, build_bf_screen_router, build_op_screen_router, build_au_screen_router,
                  build_lg_screen_router, build_ag_screen_router, build_kb_screen_router):
        app.include_router(build(cfg.database, sa))
    mount_frontend(app, FRONTEND_DIST)
    return app


def mount_frontend(app: FastAPI, dist: Path) -> None:
    """화면 앱 빌드 결과를 `/`에서 준다(그룹웨어 `gw/main.py`와 같은 방식). 빌드하지 않았으면 아무것도 하지 않는다."""
    if not dist.is_dir():
        return
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    index = dist / "index.html"
    root = dist.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(API_PREFIXES) or path in ("api", "agent", "if"):
            raise HTTPException(404, "찾을 수 없습니다.")
        f = (dist / path).resolve()
        if path and f.is_file() and root in f.parents:
            return FileResponse(f)
        return FileResponse(index)
