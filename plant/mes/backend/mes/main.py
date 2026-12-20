"""MES 앱.

- `/api/v1/health` 상태 확인
- `/api/v1/mes/auth/…` 관리 화면 로그인(01-01), `/api/v1/mes/sy/menu` 메뉴, `/api/v1/mes/sy/codes|codehelp/…` 코드·코드도움
- `/api/v1/mes/{약칭}/{화면 ID}/…` 관리 화면 API (공용 화면 틀, `@screen`)
- `/api/v1/pop/…` POP API: 각 `mes/modules/{약칭}/pop/*.py`가 모듈 수준 `router: APIRouter`를 내보내면 여기서 모아 붙인다
- `/if/v1/mes/…` 연동 수신 (`@if_endpoint`, 01 9.3절)
- `/` 관리 화면 앱, `/pop/` POP 앱(`plant/mes/frontend/dist`가 있으면 정적 파일로)
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles

from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.health import db_health_response
from plant_common.integration import build_if_router
from plant_common.screen import ScreenApi, autodiscover
from plant_common.screen.base import DISCOVER_SUBPACKAGES

from .config import BACKEND_DIR, Settings, load_settings
from .system import build_system

log = logging.getLogger(__name__)

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"
# 공용 autodiscover의 하위 폴더에 POP 라우터 폴더를 더한다(`modules/{약칭}/pop/`)
MES_SUBPACKAGES = (*DISCOVER_SUBPACKAGES, "pop")


def pop_routers() -> list[APIRouter]:
    """`mes.modules.{약칭}.pop.{이름}`의 모듈 수준 `router`를 모은다(이름 순). 주소는 라우터가 정한다(`/api/v1/pop/…`)."""
    import mes.modules as root

    out = []
    for m in pkgutil.iter_modules(root.__path__):
        name = f"mes.modules.{m.name}.pop"
        try:
            pkg = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name == name:
                continue
            raise
        for leaf in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda x: x.name):
            mod = importlib.import_module(f"{name}.{leaf.name}")
            r = getattr(mod, "router", None)
            if isinstance(r, APIRouter):
                out.append(r)
    return out


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    if not settings.secure_cookie:
        log.warning("MES_SECURE_COOKIE가 꺼져 있어 세션·POP 쿠키에 Secure가 붙지 않습니다(7.3·7.4절). 운영에서는 켜십시오.")
    # `screens`·`codehelps`·`jobs`·`interfaces`·`approvals`·`pop` 폴더의 파일을 불러와 등록한다. 폴더가 없는 모듈은 건너뛴다.
    autodiscover("mes.modules", MES_SUBPACKAGES)
    from . import lookups  # noqa: F401  기본 코드도움 종류 등록
    from .modules.sy.api import build_sy_router
    from .modules.sy.login import MesSessionAuth, build_auth_router, load_principal
    from .modules.sy.services import MesAuthProvider

    sa = MesSessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                        loader=load_principal, secure_cookie=settings.secure_cookie)
    api = ScreenApi(database=cfg.database, session_auth=sa, provider=MesAuthProvider(), prefix="/api/v1/mes")

    app = FastAPI(title="MES", version="0.1.0")
    install_error_handlers(app)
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

    app.include_router(build_auth_router(cfg.database, sa))
    app.include_router(build_sy_router(cfg.database, sa))
    app.include_router(importlib.import_module("mes.modules.sy.attach_api").build_attach_router(cfg.database, sa))  # 첨부 부품(01 7.11절)
    app.include_router(importlib.import_module("mes.modules.mt.print_api").build_print_router(cfg.database, sa))  # 03-11 식별표라벨 PDF(03 5.23절)
    app.include_router(importlib.import_module("mes.modules.wo.print_api").router)  # 02-08 작업지시목록 PDF(02 5.8절)
    app.include_router(importlib.import_module("mes.modules.qi.print_api").router)  # 05-03 공정이동표 PDF(05 5.11절)
    app.include_router(importlib.import_module("mes.modules.wd.print_api").router)  # 04-18 이음 일람표·꼬리표 PDF(04 5.26절)
    app.include_router(importlib.import_module("mes.modules.nc.print_api").router)  # 05-12 부적합보고서 PDF(05 5.20절)
    app.include_router(importlib.import_module("mes.modules.tr.print_api").router)  # 06-05 추적결과 PDF(06 5.5절)
    app.include_router(importlib.import_module("mes.modules.tr.graph_api").router)  # 06-03 계보도 REST(06 9.2절)
    app.include_router(importlib.import_module("mes.modules.book.print_api").router)  # 06-10 목차 PDF·06-08 파일·반출(06 9.2절)
    app.include_router(api.common_router("/api/v1/mes/sy"))
    app.include_router(api.router())
    for r in pop_routers():
        app.include_router(r)
    from .modules.ifm.services import build_mes_if_router

    app.include_router(build_mes_if_router())  # 연동 수신: `/if/v1/mes/…` (MES `@if_endpoint`, 01 7.13절)
    app.include_router(build_if_router())  # 공용 `@if_endpoint`로 등록된 것(MES는 쓰지 않는다)
    importlib.import_module("mes.modules.pp.services").check_panel_registry(cfg.database)  # 03 7.19절: 등록 안 된 패널코드를 로그에 남긴다
    if Path(FRONTEND_DIST).is_dir():
        if (Path(FRONTEND_DIST) / "pop").is_dir():
            app.mount("/pop", StaticFiles(directory=Path(FRONTEND_DIST) / "pop", html=True), name="pop")
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
    return app
