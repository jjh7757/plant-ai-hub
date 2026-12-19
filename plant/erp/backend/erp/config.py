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


def env_name() -> str:
    """`ERP_ENV`를 `dev`·`prod` 둘 중 하나로 읽는다(모르는 값은 dev)."""
    env = (os.environ.get("ERP_ENV") or "dev").strip().lower()
    return "prod" if env in ("prod", "production") else "dev"


def resolve_admin_password(env: str) -> str:
    """`erp reset`이 만들 관리자 `admin`의 비밀번호.

    개발은 `ERP_ADMIN_PASSWORD`, 없으면 저장소에 공개된 `DEFAULT_ADMIN_PASSWORD`. 운영(`prod`)은 환경 변수가 반드시 있어야 하고
    공개된 값이 아니어야 하며 로그인 정책 기본값(길이·문자 종류·반복)을 통과해야 한다. 어긋나면 `SystemExit`(한국어 문장)로 멈춘다.
    """
    pw = os.environ.get("ERP_ADMIN_PASSWORD") or ""
    if env != "prod":
        return pw or DEFAULT_ADMIN_PASSWORD
    if not pw or pw == DEFAULT_ADMIN_PASSWORD:
        raise SystemExit("ERP_ENV=prod인데 ERP_ADMIN_PASSWORD가 없거나 저장소에 공개된 값입니다. 관리자(admin) 비밀번호를 환경 변수로 넣으십시오.")
    from plant_common.security import PasswordPolicy, check_password

    errs = check_password(pw, PasswordPolicy(), personal=["admin"])
    if errs:
        raise SystemExit("ERP_ADMIN_PASSWORD가 로그인 정책에 맞지 않습니다: " + " ".join(errs))
    return pw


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
    env: str = "dev"  # dev | prod (ERP_ENV)
    docs: bool = False  # /docs·/redoc·/openapi.json을 열지 (ERP_DOCS)
    demo_today: str = ""  # `ERP_DEMO_TODAY=2026-12-18`: 시연 기준일로 "오늘"을 옮긴다(비면 실제 날짜)

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    url = os.environ.get("ERP_DATABASE_URL") or ""
    if not url:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{(DATA_DIR / 'erp.db').as_posix()}"
    env = env_name()
    secret = os.environ.get("ERP_SECRET_KEY") or ""
    if not secret or secret in ("change-me-long-random-secret", DEV_SECRET):
        if env == "prod":
            raise SystemExit("ERP_ENV=prod인데 ERP_SECRET_KEY가 없거나 저장소에 공개된 개발용 값입니다. 길고 무작위인 값을 넣으십시오.")
        log.warning("ERP_SECRET_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        secret = DEV_SECRET
    enc = os.environ.get("ERP_ENC_KEY") or ""
    if not enc or enc == DEV_ENC_KEY:
        if env == "prod":
            raise SystemExit("ERP_ENV=prod인데 ERP_ENC_KEY가 없거나 저장소에 공개된 개발용 값입니다. Fernet 키를 새로 만들어 넣으십시오.")
        log.warning("ERP_ENC_KEY가 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.")
        enc = DEV_ENC_KEY
    secure = (os.environ.get("ERP_SECURE_COOKIE") or "0") in ("1", "true", "True") or env == "prod"
    return Settings(
        database_url=url,
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("ERP_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        gw_mode=(os.environ.get("ERP_GW_MODE") or "fake").lower(),
        secure_cookie=secure,
        attach_dir=os.environ.get("ERP_ATTACH_DIR") or str(DATA_DIR / "attach"),
        mail_log=os.environ.get("ERP_MAIL_LOG") or str(DATA_DIR / "mail.log"),
        env=env,
        docs=(os.environ.get("ERP_DOCS") or "0") in ("1", "true", "True"),
        demo_today=(os.environ.get("ERP_DEMO_TODAY") or "").strip(),
    )
