"""설정: 환경 변수(접두 `MES_`)와 `.env` 파일. 그룹웨어 관련 설정은 없다(MES는 ERP와만 연동한다)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"
log = logging.getLogger("mes.config")

DEV_SECRET = "mes-dev-only-secret-do-not-use-in-production"
DEV_ENC_KEY = "mes-dev-only-enc-key"
DEFAULT_ADMIN_PASSWORD = "Mes!Admin2026"


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


@dataclass
class Settings:
    database_url: str
    secret_key: str
    enc_key: str
    admin_password: str
    secure_cookie: bool
    attach_dir: str
    mail_log: str
    demo_today: str = ""  # `MES_DEMO_TODAY=2026-12-18`: 시연 기준일로 "오늘"을 옮긴다(비면 실제 날짜)
    port: int = 8300
    cookie_name: str = "mes_session"


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    url = os.environ.get("MES_DATABASE_URL") or ""
    if not url:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{(DATA_DIR / 'mes.db').as_posix()}"
    secret = os.environ.get("MES_SECRET_KEY") or ""
    if not secret or secret == "change-me-long-random-secret":
        log.warning("MES_SECRET_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        secret = DEV_SECRET
    enc = os.environ.get("MES_ENC_KEY") or ""
    if not enc:
        log.warning("MES_ENC_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        enc = DEV_ENC_KEY
    return Settings(
        database_url=url,
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("MES_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        # 7.3·7.4절: 세션 쿠키·`pop_term`·`pop_sess`는 `Secure`다. 기본 켜짐(브라우저는 http://127.0.0.1·localhost도 안전한
        # 출처로 본다). `MES_SECURE_COOKIE=0`으로 끌 수 있지만 앱이 뜰 때 경고한다.
        secure_cookie=(os.environ.get("MES_SECURE_COOKIE") or "1").strip().lower() not in ("0", "false", "no", "off"),
        attach_dir=os.environ.get("MES_ATTACH_DIR") or str(DATA_DIR / "attach"),
        mail_log=os.environ.get("MES_MAIL_LOG") or str(DATA_DIR / "mail.log"),
        demo_today=(os.environ.get("MES_DEMO_TODAY") or "").strip(),
    )
