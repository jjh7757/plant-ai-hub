"""설정: 환경 변수(접두 `HUB_`)와 `.env` 파일, 그리고 "파일만" 설정 `hub.toml`(AI 01 4.3절).

비밀값은 셋이다(AI 00 4절 "비밀값").

| 환경 변수 | 누가 받나 | 쓰는 곳 |
|---|---|---|
| `HUB_SECRET_KEY` | 서버·작업자 | 세션·CSRF·2단계 인증 표 |
| `HUB_ENC_KEY` | 서버·작업자 | 읽기 계정(`hub-to-*`)·받음 계정의 서명 키, 에이전트 서명 키, 자료 보관함 원값 암호화 |
| `HUB_EXEC_ENC_KEY` | **승인 실행기와 `hub ifkey input hubx-to-*`만** | 실행 계정(`hubx-to-*`) 서명 키(01 5.3절). `Settings`에 넣지 않는다 |

DB 로그인도 둘로 나눈다(01 6.2절): 서버·작업자는 `HUB_DATABASE_URL`(SQL Server에서는 `hub_app`), `hub reset`만
`HUB_OWNER_DATABASE_URL`(`hub_owner`, db_owner)을 쓴다. 서버 실행 환경에는 소유자 비밀번호를 두지 않는다.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"
TOML_PATH = BACKEND_DIR / "hub.toml"  # 환경 변수 `HUB_TOML`이 있으면 그 경로를 읽는다(`toml_path()`)
log = logging.getLogger("hub.config")

DEV_SECRET = "hub-dev-only-secret-do-not-use-in-production"
DEV_ENC_KEY = "hub-dev-only-enc-key"
DEFAULT_ADMIN_PASSWORD = "Hub!Admin2026"
EXEC_KEY_ENV = "HUB_EXEC_ENC_KEY"

# hub.toml이 없을 때의 값(01 4.3절 "파일만" 항목). 검사와 나머지 기본값은 hub/modules/lg/config.py(LgConfig)가 맡는다.
TOML_DEFAULTS: dict[str, Any] = {
    "lg": {
        "enabled": True,
        "provider": "stub",
        "region": "ap-northeast-2",
        "model_id": "anthropic.claude-sonnet-5",
        "endpoint_url": "",
        "thinking": False,
        "body_keep_days": 90,
    }
}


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
    env = (os.environ.get("HUB_ENV") or "dev").strip().lower()
    return "prod" if env in ("prod", "production") else "dev"


def toml_path() -> Path:
    """`HUB_TOML`이 있으면 그 파일, 없으면 저장소의 `hub.toml`(점검이 임시 설정을 쓰는 길)."""
    env = (os.environ.get("HUB_TOML") or "").strip()
    if env and not Path(env).is_file():
        raise SystemExit(f"HUB_TOML이 가리키는 파일이 없습니다: {env}")
    return Path(env) if env else TOML_PATH


def load_toml(path: Path | None = None) -> tuple[dict[str, Any], str]:
    """`hub.toml`을 읽어 (값, 파일 해시)를 돌려준다. 없으면 기본값과 해시 `없음`.
    시작 때마다 이 해시를 감사 기록 `설정변경`(행위자 허브)에 남긴다(01 4.3절)."""
    merged = {k: dict(v) for k, v in TOML_DEFAULTS.items()}
    path = path or toml_path()
    if not path.is_file():
        return merged, "없음"
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    for section, values in data.items():
        if isinstance(values, dict):
            merged.setdefault(section, {}).update(values)
    return merged, hashlib.sha256(raw).hexdigest()


@dataclass
class Settings:
    database_url: str
    secret_key: str
    enc_key: str
    admin_password: str
    secure_cookie: bool
    mail_log: str
    owner_database_url: str = ""  # reset만 쓴다. 비면 database_url
    admin_email: str = "hubadmin@example.invalid"
    public_url: str = "http://127.0.0.1:8500"  # 설정 링크 주소의 앞부분
    port: int = 8500
    cookie_name: str = "hub_session"
    env: str = "dev"
    docs: bool = False
    demo_today: str = ""  # `HUB_DEMO_TODAY=2027-01-18`
    toml: dict[str, Any] = field(default_factory=lambda: {k: dict(v) for k, v in TOML_DEFAULTS.items()})
    toml_hash: str = "없음"

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


def _secret(name: str, dev_value: str, env: str, what: str) -> str:
    v = os.environ.get(name) or ""
    if not v or v in ("change-me-long-random-secret", dev_value):
        if env == "prod":
            raise SystemExit(f"HUB_ENV=prod인데 {name}이(가) 없거나 저장소에 공개된 개발용 값입니다. {what}")
        log.warning("%s이(가) 없어 개발용 값을 씁니다. 운영에서는 반드시 넣으십시오.", name)
        return dev_value
    return v


def load_settings() -> Settings:
    _load_dotenv(BACKEND_DIR / ".env")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    url = os.environ.get("HUB_DATABASE_URL") or f"sqlite:///{(DATA_DIR / 'hub.db').as_posix()}"
    env = env_name()
    secret = _secret("HUB_SECRET_KEY", DEV_SECRET, env, "길고 무작위인 값을 넣으십시오.")
    enc = _secret("HUB_ENC_KEY", DEV_ENC_KEY, env, "Fernet 키를 새로 만들어 넣으십시오.")
    exec_key = os.environ.get(EXEC_KEY_ENV) or ""
    if exec_key and exec_key == enc:
        raise SystemExit(f"{EXEC_KEY_ENV}가 HUB_ENC_KEY와 같습니다. 실행 계정 키는 다른 암호화 키로 묶어야 합니다(01 5.3절).")
    toml, toml_hash = load_toml()
    return Settings(
        database_url=url,
        owner_database_url=os.environ.get("HUB_OWNER_DATABASE_URL") or "",
        secret_key=secret,
        enc_key=enc,
        admin_password=os.environ.get("HUB_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        admin_email=os.environ.get("HUB_ADMIN_EMAIL") or "hubadmin@example.invalid",
        secure_cookie=(os.environ.get("HUB_SECURE_COOKIE") or "0") in ("1", "true", "True") or env == "prod",
        mail_log=os.environ.get("HUB_MAIL_LOG") or str(DATA_DIR / "mail.log"),
        public_url=(os.environ.get("HUB_PUBLIC_URL") or "http://127.0.0.1:8500").rstrip("/"),
        env=env,
        docs=(os.environ.get("HUB_DOCS") or "0") in ("1", "true", "True"),
        demo_today=(os.environ.get("HUB_DEMO_TODAY") or "").strip(),
        toml=toml,
        toml_hash=toml_hash,
    )


def resolve_admin_password(env: str) -> str:
    """`hub reset`이 만들 관리자 `hubadmin`의 비밀번호. 운영은 환경 변수가 반드시 있어야 하고 공개된 값이 아니어야 한다."""
    pw = os.environ.get("HUB_ADMIN_PASSWORD") or ""
    if env != "prod":
        return pw or DEFAULT_ADMIN_PASSWORD
    if not pw or pw == DEFAULT_ADMIN_PASSWORD:
        raise SystemExit("HUB_ENV=prod인데 HUB_ADMIN_PASSWORD가 없거나 저장소에 공개된 값입니다.")
    from plant_common.security import PasswordPolicy, check_password

    errs = check_password(pw, PasswordPolicy(), personal=["hubadmin"])
    if errs:
        raise SystemExit("HUB_ADMIN_PASSWORD가 로그인 정책에 맞지 않습니다: " + " ".join(errs))
    return pw


def exec_enc_key() -> str:
    """실행 계정 키를 묶는 암호화 키. 승인 실행기와 `hub ifkey input hubx-to-*`만 부른다. 없으면 `SystemExit`."""
    _load_dotenv(BACKEND_DIR / ".env")
    v = os.environ.get(EXEC_KEY_ENV) or ""
    if not v:
        raise SystemExit(f"환경 변수 {EXEC_KEY_ENV}가 없습니다. 실행 계정(hubx-to-*)의 키는 이 키로만 암호화합니다(01 5.3절).")
    enc = os.environ.get("HUB_ENC_KEY") or DEV_ENC_KEY
    if v == enc:
        raise SystemExit(f"{EXEC_KEY_ENV}가 HUB_ENC_KEY와 같습니다. 다른 키를 넣으십시오.")
    return v
