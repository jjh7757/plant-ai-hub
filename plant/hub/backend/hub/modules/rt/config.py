"""RT 선판독 설정: `hub.toml`의 `[rt]`("파일만" 항목, AI 09 4.2절)을 읽고 검사한다.

규칙에 맞지 않으면 `RtConfigError`(SystemExit)로 **허브가 뜨지 않는다**.

- `base_url`: 사내 판독 서버. 호스트는 루프백(127.0.0.0/8, `localhost`)·사설 IPv4(10/8, 172.16/12, 192.168/16) 숫자 주소만.
  도메인 이름·공인 IP는 받지 않는다(DNS가 바뀌면 밖을 가리킬 수 있다, AI 04 6.1절과 같은 검사). 경로는 두지 않는다.
- 외부 모델로 보내는 경로는 없다. 그런 설정 키도 없다(모르는 키는 기동 거부).
- `api_key_env`: 판독 서버 키를 담은 환경 변수의 **이름**. 키 값은 이 파일·감사·로그에 남기지 않는다. 허브의 다른 비밀을 가리키면 거부한다.
- 기본은 꺼짐. 꺼져 있으면 IF-AI-26은 받되 결과를 `꺼짐`으로 돌려준다.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ..lg.config import LOCAL_NETS, SECRET_ENVS, check_model_cd

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "base_url": "http://127.0.0.1:8610",
    "model_cd": "rt-r50-20261215",
    "threshold_cd": "miss_low",
    "api_key_env": "HUB_RTREAD_KEY",
    "timeout_sec": 60,
    "max_tries": 5,
}
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_THRESHOLD_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
# 판독 서버 키 자리에 적으면 그 값이 사내 서버 머리글로 나가는 이름들(허브의 다른 비밀·다른 공급자 키)
BANNED_KEY_ENVS = tuple(SECRET_ENVS) + ("HUB_GEMINI_KEY",)


class RtConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [rt] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class RtConfig:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:8610"
    model_cd: str = "rt-r50-20261215"
    threshold_cd: str = "miss_low"
    api_key_env: str = "HUB_RTREAD_KEY"
    timeout_sec: int = 60
    max_tries: int = 5


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise RtConfigError(f"{name}은(는) {lo}~{hi} 사이의 정수입니다.")
    return v


def check_base_url(url: Any) -> str:
    if not isinstance(url, str) or not url.strip():
        raise RtConfigError("base_url이 없습니다.")
    u = url.strip()
    if any(ch.isspace() for ch in u) or "\\" in u or "@" in u:
        raise RtConfigError("base_url에 공백·역빗금·사용자 정보를 넣지 않습니다.")
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https"):
        raise RtConfigError("base_url은 http 또는 https 주소입니다.")
    if parts.query or parts.fragment or parts.username or parts.password or parts.path not in ("", "/"):
        raise RtConfigError("base_url에는 경로·쿼리·조각·사용자 정보를 넣지 않습니다(예 http://127.0.0.1:8610).")
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        raise RtConfigError("base_url의 포트가 잘못됐습니다.") from None
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            raise RtConfigError(f"base_url의 호스트 '{host}'은(는) 숫자 IP 주소가 아닙니다. 도메인 이름은 받지 않습니다"
                                "(DNS가 바뀌면 밖을 가리킬 수 있다).") from None
        if ip.version != 4 or not any(ip in n for n in LOCAL_NETS):
            raise RtConfigError(f"base_url의 호스트 {host}은(는) 루프백(127.0.0.0/8)·사설 IP(10/8, 172.16/12, 192.168/16)가 아닙니다. "
                                "영상은 사내 판독 서버로만 보냅니다(AI 09 4.2절).")
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def parse(raw: Any) -> RtConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise RtConfigError("[rt]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise RtConfigError(f"모르는 키: {', '.join(sorted(extra))}(외부 모델 경로를 여는 설정은 없습니다)")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise RtConfigError("enabled는 true 또는 false입니다.")
    try:
        model_cd = check_model_cd(r["model_cd"], "model_cd")
    except SystemExit as e:  # lg.config.ConfigError의 문구에서 접두어를 바꿔 낸다
        raise RtConfigError(getattr(e, "message", str(e.code))) from None
    if not isinstance(r["threshold_cd"], str) or not _THRESHOLD_RE.match(r["threshold_cd"]):
        raise RtConfigError("threshold_cd는 영문 소문자·숫자·_로 된 2~40자입니다(예 miss_low).")
    env = r["api_key_env"]
    if not isinstance(env, str) or not _ENV_NAME_RE.match(env):
        raise RtConfigError("api_key_env는 환경 변수 이름(영문 대문자·숫자·_)입니다. 키 값은 이 파일에 넣지 않습니다.")
    if env in BANNED_KEY_ENVS:
        raise RtConfigError(f"api_key_env에 {env}은(는) 쓸 수 없습니다. 허브의 다른 비밀입니다.")
    return RtConfig(enabled=r["enabled"], base_url=check_base_url(r["base_url"]), model_cd=model_cd,
                    threshold_cd=r["threshold_cd"], api_key_env=env, timeout_sec=_int(r["timeout_sec"], "timeout_sec", 1, 600),
                    max_tries=_int(r["max_tries"], "max_tries", 1, 20))


def from_settings(settings: Any) -> RtConfig:
    return parse((getattr(settings, "toml", None) or {}).get("rt"))


_override: RtConfig | None = None


def set_override(c: RtConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> RtConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_rt_config", None)
    if isinstance(cached, RtConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._rt_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> RtConfig:
    """허브가 뜰 때 `[rt]`를 검사한다. 규칙에 맞지 않으면 `RtConfigError`(SystemExit)로 멈춘다. 네트워크는 쓰지 않는다."""
    c = from_settings(settings)
    try:
        settings._rt_config = c
    except AttributeError:
        pass
    return c
