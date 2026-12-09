"""MES 앱.

- `/api/v1/health` 상태 확인
- `/api/v1/mes/{약칭}/{화면 ID}/…` 관리 화면 API (공용 화면 틀, 다음 단계에서 붙인다)
- `/api/v1/pop/…` POP API (03 이후)
- `/if/v1/mes/…` 연동 수신 (`@if_endpoint`, 01 9.3절)
- `/` 화면 앱(`plant/mes/frontend/dist`가 있으면 정적 파일로)
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.integration import build_if_router
from plant_common.screen import autodiscover

from .config import BACKEND_DIR, Settings, load_settings
from .system import build_system

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    # `screens`·`codehelps`·`jobs`·`interfaces` 폴더의 파일을 불러와 @screen·@job·@if_endpoint를 등록한다.
    # 아직 폴더가 없는 모듈은 건너뛴다.
    autodiscover("mes.modules")

    app = FastAPI(title="MES", version="0.1.0")
    install_error_handlers(app)
    app.state.settings = settings
    app.state.system = cfg

    @app.get("/api/v1/health", tags=["sy"])
    def health():
        return {"status": "ok"}

    # TODO(다음 단계: 로그인·메뉴): 아래를 ERP `erp/main.py`처럼 붙인다.
    #   - `SessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
    #                  loader=load_principal, secure_cookie=settings.secure_cookie)`  (쿠키 `mes_session`)
    #   - 로그인·로그아웃 라우터(`/api/v1/auth/…`, 01-01), 메뉴·코드·코드도움·첨부 라우터(`/api/v1/mes/sy/…`)
    #   - `ScreenApi(database=…, session_auth=sa, provider=MesAuthProvider())`의 `common_router()`와 `router()`
    #     (화면 API 접두 `/api/v1/mes`)
    #   - POP 라우터(`/api/v1/pop/…`, 등록된 단말 + 로그인한 작업자만)
    app.include_router(build_if_router())  # 연동 수신: `/if/v1/…`
    if Path(FRONTEND_DIST).is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
