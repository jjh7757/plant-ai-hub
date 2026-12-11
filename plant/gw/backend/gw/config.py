"""설정: 환경 변수(접두 `GW_`)와 `.env` 파일. 연동 상대는 ERP 하나이고 그 주소는 환경설정 `if.erp_base_url`(01 3.4절)이다."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"
log = logging.getLogger("gw.config")

DEV_SECRET = "gw-dev-only-secret-do-not-use-in-production"
DEV_ENC_KEY = "gw-dev-only-enc-key"
DEFAULT_ADMIN_PASSWORD = "Gw!Admin2026"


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
    demo_today: str = ""  # `GW_DEMO_TODAY=2027-01-18`: 시연 기준일로 "오늘"을 옮긴다(비면 실제 날짜)
    port: int = 8400
    cookie_name: str = "gw_session"


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    url = os.environ.get("GW_DATABASE_URL") or ""
    DATA_DIR.mkdir(parents=True, exist_ok=True)  # `GW_DATABASE_URL=sqlite:///data/gw_demo.db`처럼 data 안의 파일을 가리켜도 폴더가 있어야 한다
    if not url:
        url = f"sqlite:///{(DATA_DIR / 'gw.db').as_posix()}"
    secret = os.environ.get("GW_SECRET_KEY") or ""
    if not secret or secret == "change-me-long-random-secret":
        log.warning("GW_SECRET_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        secret = DEV_SECRET
    enc = os.environ.get("GW_ENC_KEY") or ""
    if not enc:
        log.warning("GW_ENC_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        enc = DEV_ENC_KEY
    return Settings(
        database_url=url,
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("GW_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        secure_cookie=(os.environ.get("GW_SECURE_COOKIE") or "0") in ("1", "true", "True"),
        attach_dir=os.environ.get("GW_ATTACH_DIR") or str(DATA_DIR / "attach"),
        mail_log=os.environ.get("GW_MAIL_LOG") or str(DATA_DIR / "mail.log"),
        demo_today=(os.environ.get("GW_DEMO_TODAY") or "").strip(),
    )
