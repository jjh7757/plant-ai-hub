"""설정: 환경 변수와 `.env` 파일."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"
log = logging.getLogger("erp.config")

DEV_SECRET = "erp-dev-only-secret-do-not-use-in-production"
DEV_ENC_KEY = "erp-dev-only-enc-key"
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
    gw_mode: str
    secure_cookie: bool
    attach_dir: str
    mail_log: str
    port: int = 8100
    cookie_name: str = "erp_session"


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    url = os.environ.get("ERP_DATABASE_URL") or ""
    if not url:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{(DATA_DIR / 'erp.db').as_posix()}"
    secret = os.environ.get("ERP_SECRET_KEY") or ""
    if not secret or secret == "change-me-long-random-secret":
        log.warning("ERP_SECRET_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        secret = DEV_SECRET
    enc = os.environ.get("ERP_ENC_KEY") or ""
    if not enc:
        log.warning("ERP_ENC_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        enc = DEV_ENC_KEY
    return Settings(
        database_url=url,
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("ERP_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        gw_mode=(os.environ.get("ERP_GW_MODE") or "fake").lower(),
        secure_cookie=(os.environ.get("ERP_SECURE_COOKIE") or "0") in ("1", "true", "True"),
        attach_dir=os.environ.get("ERP_ATTACH_DIR") or str(DATA_DIR / "attach"),
        mail_log=os.environ.get("ERP_MAIL_LOG") or str(DATA_DIR / "mail.log"),
    )
