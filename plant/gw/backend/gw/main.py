"""그룹웨어 결재 앱.

- `/api/v1/health` 상태 확인
- `/api/v1/gw/auth/…` 로그인·2단계 인증·비밀번호·설정 링크(01-01·01-02), `/api/v1/gw/sy/menu` 메뉴, `/api/v1/gw/sy/codes|codehelp/…` 코드·코드도움
- `/api/v1/gw/{약칭}/{화면 ID}/…` 화면 API (공용 화면 틀 `ScreenApi`, `@screen`)
- `/if/v1/…` 연동 수신 (`@if_endpoint`, 01 9.3절)
- `/` 화면 앱(`plant/gw/frontend/dist`가 있으면). 화면 앱이 경로 꼴 주소를 쓰므로 `/api`·`/if` 밖의 모든 경로에 `index.html`을 돌려준다.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from plant_common import mail
from plant_common.db import Database
from plant_common.errors import install_error_handlers
from plant_common.health import db_health_response
from plant_common.integration import build_if_router
from plant_common.screen import ScreenApi, autodiscover

from .config import BACKEND_DIR, Settings, load_settings
from .system import build_system

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or load_settings()
    cfg = build_system(settings, database)
    # `screens`·`codehelps`·`jobs`·`interfaces`·`approvals` 폴더의 파일을 불러와 등록한다. 폴더가 없는 모듈은 건너뛴다.
    autodiscover("gw.modules")
    from .modules.og.api import build_og_router
    from .modules.ifm.inbound import build_gw_if_router
    from .modules.fm.api import build_fm_router
    from .modules.ex.api import build_ex_router
    from .modules.ap.api import build_ap_router
    from .modules.al.api import build_al_router
    from .modules.nt.api import build_nt_router
    from .modules.nt.hooks import install as install_nt_hooks
    from .modules.sy.api import build_sy_router
    from .modules.sy.dashboard_api import build_dashboard_router
    from .modules.sy.me_api import build_me_router
    from .modules.sy.login import GwSessionAuth, build_auth_router, load_principal
    from .modules.sy.services import GwAuthProvider, install_secret_redaction

    # 메일 서버가 없다(1차). 보낸 메일은 기억하고 `GW_MAIL_LOG` 파일에 남긴다. 알림 엔진(nt)의 메일 보내기가 이 메일러에 맡긴다.
    # `GW_SMTP_HOST`가 있으면 그 SMTP(사내 메일 중계)로 보낸다(ERP·허브와 같은 공용 메일러, 시연 서버 plant/showcase).
    mail.set_mailer(mail.mailer_from_env("GW", settings.mail_log or None))
    install_secret_redaction(cfg.database.SessionLocal)
    install_nt_hooks()  # 알림 엔진을 og·ifm·sy의 알림 자리에 잇는다(01 7.12절). 여러 번 불러도 겹쳐 걸리지 않는다

    sa = GwSessionAuth(database=cfg.database, cookie_name=settings.cookie_name, secret=settings.secret_key,
                       loader=load_principal, secure_cookie=settings.secure_cookie)
    api = ScreenApi(database=cfg.database, session_auth=sa, provider=GwAuthProvider(), prefix="/api/v1/gw")

    app = FastAPI(title="그룹웨어 결재", version="0.1.0")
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

    app.include_router(build_auth_router(cfg.database, sa, settings.secret_key))
    app.include_router(build_sy_router(cfg.database, sa))
    app.include_router(build_dashboard_router(cfg.database, sa))  # 대시보드 `/api/v1/gw/dashboard` (01-03)
    app.include_router(build_me_router(cfg.database, sa))  # 내 정보 `/api/v1/gw/me/…` (01-06)
    app.include_router(build_og_router(cfg.database, sa))
    app.include_router(build_fm_router(cfg.database, sa))  # 직인 이미지 올리기 `/api/v1/gw/fm/seals/…` (02-02. 내려받기 주소는 없다)
    app.include_router(build_ex_router(cfg.database, sa))  # 연동 작성 화면 열기 `/api/v1/gw/ex/compose/…/open`, 화면 껍데기 `/approval/compose/erp/…` (04-03)
    app.include_router(build_ap_router(cfg.database, sa))  # 결재 화면용 API `/api/v1/gw/ap/…` (03 9.3절. 03-01~03-12)
    app.include_router(build_al_router(cfg.database, sa))  # 부재설정·결재선 지정 창 `/api/v1/gw/al/…` (02-06·02-07, 02 9.3절)
    app.include_router(build_nt_router(cfg.database, sa))  # 알림함 `/api/v1/gw/nt/inbox` (01-05)
    app.include_router(api.common_router("/api/v1/gw/sy"))
    app.include_router(api.router())
    app.include_router(build_if_router())  # 연동 수신: `/if/v1/…`
    app.include_router(build_gw_if_router())  # 그룹웨어의 `@if_endpoint`(ifm/inbound.py). 앱을 만든 뒤 등록한 주소도 받는다
    dist = Path(FRONTEND_DIST)
    if dist.is_dir():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
        index = dist / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            """`/api`·`/if` 밖의 모든 경로에 화면 앱을 준다(경로 꼴 주소, 백엔드-약속.md). dist의 실제 파일이면 그 파일을 준다."""
            if path.startswith(("api/", "if/")) or path in ("api", "if"):
                raise HTTPException(404, "찾을 수 없습니다.")
            f = (dist / path).resolve()
            if path and f.is_file() and dist.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(index)
    return app
