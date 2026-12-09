"""그룹웨어 결재 앱.

- `/api/v1/health` 상태 확인
- `/api/v1/gw/…` 화면 API (공용 화면 틀 `ScreenApi`, `@screen`)
- `/if/v1/…` 연동 수신 (`@if_endpoint`, 01 9.3절)
- `/` 화면 앱(`plant/gw/frontend/dist`가 있으면 정적 파일로)

로그인(01-01)·메뉴·코드도움 라우터와 화면 권한 판정(`AuthProvider`)은 다음 단계가 붙인다. 지금은 자리표시자
(`_NoSession`·`_NoAuth`)가 들어 있어 화면 API는 항상 401을 돌려준다.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.integration import build_if_router
from plant_common.screen import ScreenApi, autodiscover
from plant_common.screen.auth import NONE, ScreenAuth
from plant_common.web import Principal
from plant_common.web.session_auth import SessionAuth

from .config import BACKEND_DIR, Settings, load_settings
from .system import build_system

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


def _no_principal(_session, _raw_token) -> Principal | None:
    """자리표시자: 세션을 읽는 처리(`sy_session`)는 다음 단계(로그인)가 만든다."""
    return None


class _NoAuth:
    """자리표시자 권한 판정: 아무 권한도 주지 않는다. 다음 단계가 01 7.1절의 판정(`GwAuthProvider`)으로 바꾼다."""

    def screen_auth(self, session, user: Principal, program_id: str) -> ScreenAuth:
        return NONE

    def action_allowed(self, session, user: Principal, action_cd: str) -> bool:
        return False

    def on_screen_event(self, session, user: Principal, program_id: str, action: str, row_count: int) -> None:
        return None


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    # `screens`·`codehelps`·`jobs`·`interfaces`·`approvals` 폴더의 파일을 불러와 등록한다. 폴더가 없는 모듈은 건너뛴다.
    autodiscover("gw.modules")

    sa = SessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                     loader=_no_principal, secure_cookie=settings.secure_cookie)
    api = ScreenApi(database=cfg.database, session_auth=sa, provider=_NoAuth(), prefix="/api/v1/gw")

    app = FastAPI(title="그룹웨어 결재", version="0.1.0")
    install_error_handlers(app)
    app.state.settings = settings
    app.state.system = cfg
    app.state.session_auth = sa

    @app.get("/api/v1/health", tags=["sy"])
    def health():
        return {"status": "ok"}

    # 다음 단계가 붙일 자리:
    #   app.include_router(build_auth_router(cfg.database, sa))      # /api/v1/gw/auth/… 로그인·로그아웃·내 정보(01-01·01-06)
    #   app.include_router(build_sy_router(cfg.database, sa))        # 메뉴·코드·코드도움 등 01 9.5절 화면용 API
    #   app.include_router(api.common_router("/api/v1/gw/sy"))
    app.include_router(api.router())
    app.include_router(build_if_router())  # 연동 수신: `/if/v1/…`
    if Path(FRONTEND_DIST).is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
