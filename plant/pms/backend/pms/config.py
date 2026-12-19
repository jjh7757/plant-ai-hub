"""설정: 환경 변수(머리 `PMS_`)와 `.env` 파일."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"
log = logging.getLogger("pms.config")

DEV_SECRET = "pms-dev-only-secret-do-not-use-in-production"
DEV_ENC_KEY = "pms-dev-only-enc-key"
DEFAULT_ADMIN_PASSWORD = "Admin!2026"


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
    mail_log: str
    port: int = 8200
    cookie_name: str = "pms_session"
    demo_today: str = ""  # `PMS_DEMO_TODAY=2026-12-18`: 시연 기준일로 "오늘"을 옮긴다(비면 실제 날짜)


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    url = os.environ.get("PMS_DATABASE_URL") or ""
    if not url:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{(DATA_DIR / 'pms.db').as_posix()}"
    secret = os.environ.get("PMS_SECRET_KEY") or ""
    if not secret or secret == "change-me-long-random-secret":
        log.warning("PMS_SECRET_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        secret = DEV_SECRET
    enc = os.environ.get("PMS_ENC_KEY") or ""
    if not enc:
        log.warning("PMS_ENC_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        enc = DEV_ENC_KEY
    return Settings(
        database_url=url,
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("PMS_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        secure_cookie=(os.environ.get("PMS_SECURE_COOKIE") or "0") in ("1", "true", "True"),
        mail_log=os.environ.get("PMS_MAIL_LOG") or str(DATA_DIR / "mail.log"),
        demo_today=(os.environ.get("PMS_DEMO_TODAY") or "").strip(),
    )
