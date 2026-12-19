"""게이트웨이 설정: `hub.toml`의 `[lg]`("파일만" 항목, AI 01 4.3절)을 읽고 검사한다.

검사에 걸리면 `ConfigError`(SystemExit)로 **허브가 뜨지 않는다**. 지키는 것(AI 00 3.3절, 03 3.3절):

- 리전은 서울 `ap-northeast-2`만.
- 모델 ID는 **리전 내 기본 모델 ID**만(`anthropic.claude-…`). 교차 리전 추론 프로필(`apac.`·`global.`·`us.` 등 지역 접두어)과
  ARN(추론 프로필·애플리케이션 추론 프로필·기본 모델 ARN 모두)은 받지 않는다. 요청이 다른 리전에서 처리될 길을 설정에서 막는다.
- 엔드포인트 URL은 비우거나(공개 엔드포인트) 그 리전의 `bedrock-runtime` https 주소(VPC 엔드포인트 DNS 이름 포함)만.
- 생각 기능은 끔만(`thinking = false`). 켜면 `maxTokens`가 생각에 쓰일 수 있다.
- 목적별 `max_tokens`는 1 이상 4,000 이하로 반드시 있다(호출마다 `maxTokens`를 명시한다).

시연 전용 예외(2026-12-15 추가):

- `demo_data_only = true`라고 적은 허브만 글로벌 추론 프로필 `global.anthropic.…`을 받는다. 요청은 서울 리전 주소로 가지만 추론은
  AWS가 고르는 리전에서 되므로 00 3.3절의 조건(서울 리전 안 처리)을 만족하지 않는다. 꾸민 자료만 보낸다는 뜻으로 적는 표시이고,
  허브는 자료가 꾸민 것인지 알지 못한다. 그래서 기본은 꺼짐이고, 켜면 시작할 때 경고를 남기고 호출마다 감사 기록에 표시한다.
  다른 지역 접두어(`us.`·`apac.` 등), ARN, 서울이 아닌 리전·엔드포인트는 이 표시가 있어도 받지 않는다.
- `provider = "anthropic"`(2026-12-17 추가, Anthropic API의 Claude Opus 5.5): 개인 계정의 외부 API라 서울 리전 밖에서 처리된다. 그래서
  `demo_data_only = true`일 때만 받고(`cross_region`도 참), `model_id`는 `claude-`로 시작하는 Anthropic API 모델 ID, `endpoint_url`은 비워 둔다.
  키는 허브 프로세스의 환경 변수 `ANTHROPIC_API_KEY`에만 있다. 생각은 끌 수 없어 `thinking = false`는 그대로 두고 깊이를 `effort`
  (low·medium·high·xhigh·max, 기본 low)로 정한다. 생각 토큰도 목적별 `max_tokens`에 들어간다.

사내 모델(AI 04 6.1절, 2026-12-12 추가):

- `[lg.local]`: `base_url`의 호스트는 루프백(127.0.0.0/8, `localhost`)·사설 IPv4(10/8, 172.16/12, 192.168/16)만. 도메인 이름은 받지 않는다
  (DNS가 바뀌면 밖을 가리킬 수 있다). 경로는 `/v1`로 끝나는 꼴만. API 키 값은 `api_key_env`가 가리키는 환경 변수에만 있다.
- `full_text_purposes`: 사내 경로에서 대외비 본문을 허용하는 목적. `helpdesk.reply`는 넣을 수 없다(04 3.2절: 결과가 묻는 직원에게 간다).
- `[lg.routing]`: 목적마다 `external`·`local`·`auto`. 없으면 `external`(지금 동작 그대로).

단계별 조사(AI 06 4.1절, 2026-12-14 추가):

- `[lg.investigate]`: 조사 공급자(`stub`·`gemini`·`bedrock`). `bedrock`은 `[lg]`의 리전·엔드포인트·연결 시간 제한·throttling 재시도를 쓰고,
  `model_id`는 `[lg]`와 같은 규칙(리전 내 기본 모델 ID, 이 표의 `demo_data_only = true`일 때만 `global.` 프로필)으로 검사한다. Gemini 무료 등급은 00 3.3절의 조건(서울 리전 안 처리, 학습 미사용)을 만족하지 않는 시연용이라
  `demo_data_only = true`라고 적어야만 뜬다(꺼 두었어도 검사한다). 횟수·토큰·시간의 상한은 기본값보다 줄일 수만 있다.
  키 값은 `api_key_env`가 가리키는 환경 변수에만 있고, 허브의 다른 비밀을 가리키면 뜨지 않는다(그 값이 밖으로 나간다).
- `provider = "anthropic"`(Anthropic API, Claude Opus 5.5): 개인 계정의 외부 API라 `demo_data_only = true`가 필요하다. `model_id`는 `claude-`로
  시작하는 ID. 키는 허브 프로세스의 환경 변수 `ANTHROPIC_API_KEY`(`api_key_env`와 무관). 생각은 끌 수 없어서 `thinking`에
  effort(low·medium·high·xhigh·max)를 반드시 적는다(`off`는 거부).
"""

from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

PURPOSES = ("briefing.compose", "helpdesk.reply", "incident.compose")
PROVIDERS = ("stub", "bedrock", "anthropic")
LOCAL_PROVIDERS = ("openai_compat", "stub")
ROUTING_MODES = ("external", "local", "auto")
NO_FULL_TEXT_PURPOSES = ("helpdesk.reply",)  # 04 3.2절: 파일로도 열 수 없다
LOCAL_NETS = tuple(ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_MODEL_CD_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]{1,31}$")  # 승인 인증번호 묶음 키(`lm:a:{model_cd}`, 40자)에 들어가야 한다
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_V1_PATH_RE = re.compile(r"^(?:/[A-Za-z0-9._\-]+)*/v1/?$")
REGION = "ap-northeast-2"
# 교차 리전 추론 프로필의 지역 접두어(AWS 문서의 목록 + 앞으로 생길 것을 막기 위해 "점 앞이 모델 공급자가 아니면 거부"도 한다)
GEO_PREFIXES = ("us", "eu", "apac", "global", "us-gov", "au", "jp", "ca", "kr", "ap")
MODEL_PROVIDERS = ("anthropic",)
DEMO_PROFILE_PREFIX = "global"  # demo_data_only = true일 때만 받는 추론 프로필 접두어(시연 전용)
log = logging.getLogger("hub.lg.config")
_MODEL_RE = re.compile(r"^[a-z0-9]+\.[a-z0-9][a-z0-9.\-:]{1,120}$")
MAX_TOKENS_CAP = 4000

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "provider": "stub",
    "region": REGION,
    "model_id": "anthropic.claude-sonnet-5",
    "endpoint_url": "",
    "demo_data_only": False,
    "thinking": False,
    "effort": "low",
    "timeout_sec": 60,
    "connect_timeout_sec": 5,
    "throttle_retries": 2,
    "body_keep_days": 90,
    "max_tokens": {"briefing.compose": 1500, "helpdesk.reply": 400, "incident.compose": 700},
    "output_chars": {"briefing.compose": 3000, "helpdesk.reply": 600, "incident.compose": 1200},
    "breaker": {"window_min": 5, "min_calls": 10, "fail_ratio": 0.5, "open_min": 10},
}


class ConfigError(SystemExit):
    """설정이 규칙에 맞지 않아 허브를 띄우지 않는다."""

    def __init__(self, message: str):
        super().__init__(f"hub.toml [lg] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class BreakerConfig:
    window_min: int = 5
    min_calls: int = 10
    fail_ratio: float = 0.5
    open_min: int = 10


LOCAL_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "provider": "openai_compat",
    "base_url": "http://127.0.0.1:8600/v1",
    "model_cd": "kanana-2-3b-instruct-q8",
    "api_key_env": "HUB_LOCAL_LLM_KEY",
    "timeout_sec": 120,
    "connect_timeout_sec": 5,
    "full_text_purposes": ["briefing.compose", "incident.compose"],
}


@dataclass(frozen=True)
class LocalConfig:
    """`[lg.local]` 사내 모델(04 6.1절). 키 값은 들고 있지 않다(환경 변수 이름만)."""

    enabled: bool = False
    provider: str = "openai_compat"
    base_url: str = "http://127.0.0.1:8600/v1"
    model_cd: str = "kanana-2-3b-instruct-q8"
    api_key_env: str = "HUB_LOCAL_LLM_KEY"
    timeout_sec: int = 120
    connect_timeout_sec: int = 5
    full_text_purposes: tuple[str, ...] = ("briefing.compose", "incident.compose")


INVESTIGATE_PROVIDERS = ("stub", "gemini", "bedrock", "anthropic")
# 기본값이 곧 상한이다(06 4.1절). 파일로는 줄일 수만 있다
INVESTIGATE_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "provider": "stub",
    "model_id": "gemini-3.8-flash",
    "api_key_env": "HUB_GEMINI_KEY",
    "demo_data_only": False,
    "max_turns": 12,
    "max_tool_calls": 30,
    "max_tokens": 8000,
    "timeout_sec": 120,
    "thinking": "off",
    "findings": False,
    "change_check": "off",
    "change_window_min": 30,
    "prior_cases": False,
    "extra_rules": False,
    "approved_work": True,
    "program_check": True,
    "hypotheses": "off",
    "hypo_min_calls": 2,
    "hypo_max_rounds": 2,
    "link_check": "off",
    "link_window_min": 120,
    "link_max": 3,
}
CHANGE_CHECKS = ("off", "mark", "reask")
HYPOTHESES = ("off", "mark", "reask")  # AI 19 4.7절
HYPO_MIN_CALLS_MAX, HYPO_MAX_ROUNDS_MAX = 10, 2
LINK_CHECKS = ("off", "mark", "reask")  # AI 20 4.6절
LINK_WINDOW_MAX, LINK_MAX_MAX = 720, 3
# bedrock 조사의 생각 수준. off는 끔(THINKING_OFF), 나머지는 adaptive + effort. 출력 토큰(max_tokens)에 생각도 들어간다
INVESTIGATE_THINKING = ("off", "low", "medium", "high", "xhigh", "max")
BEDROCK_THINKING = ("off", "low", "medium", "high", "max")  # bedrock(Sonnet 4.6)은 xhigh를 받지 않는다
ANTHROPIC_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # anthropic(Opus 5.5)은 생각을 끌 수 없다
ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"  # anthropic 공급자의 키 자리. 설정으로 바꾸지 못한다
_INVESTIGATE_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,63}$")
# 조사 공급자의 키 자리에 적으면 그 값이 외부 요청 머리글로 나가는 이름들
SECRET_ENVS = ("HUB_SECRET_KEY", "HUB_ENC_KEY", "HUB_EXEC_ENC_KEY", "HUB_ADMIN_PASSWORD", "HUB_DATABASE_URL", "HUB_OWNER_DATABASE_URL",
               "HUB_LOCAL_LLM_KEY")


@dataclass(frozen=True)
class InvestigateConfig:
    """`[lg.investigate]` 단계별 조사(06 4.1절). 키 값은 들고 있지 않다(환경 변수 이름만)."""

    enabled: bool = False
    provider: str = "stub"
    model_id: str = "gemini-3.8-flash"
    api_key_env: str = "HUB_GEMINI_KEY"
    demo_data_only: bool = False
    max_turns: int = 12
    max_tool_calls: int = 30
    max_tokens: int = 8000
    timeout_sec: int = 120
    thinking: str = "off"
    # AI 12 5.8절: 조사 오답 보완 장치. 기본은 모두 꺼짐(켜야만 응답·지침이 바뀐다). 파일로만 바꾼다
    findings: bool = False  # D1 결론의 "원인과 별개로 확인할 것"
    change_check: str = "off"  # D2 변경 처분 검사: off · mark · reask
    change_window_min: int = 30  # D2 시각 창(경보 첫 시각 전 분)
    prior_cases: bool = False  # D3 ops.alerts에 앞 조사의 상태(inv_*)
    extra_rules: bool = False  # D4·D5 지침 문구. findings가 켜져 있어야 한다
    # AI 17: 승인된 작업 목록(첫 글의 [승인된 작업] 구역, 지침 한 줄, conclude의 nature, 허브의 주장 판정). 기본 켬. 끄면 모델에 보이는 글이 이 장치 전과 같다
    approved_work: bool = True
    # AI 18: 프로그램 대조(첫 글의 [프로그램 대조] 구역, 지침 한 줄, 허브의 강제). 기본 켬. 끄면 모델에 보이는 글이 approved_work만 켠 것과 같다
    program_check: bool = True
    # AI 19: 가설 중심 조사(도구 hypothesize, 허브가 만드는 확인 목록, 결론의 hypotheses 칸). 기본 끔. 끄면 모델에 보이는 글·응답이 이 장치 전과 같다
    hypotheses: str = "off"  # off · mark(목록과 표기, 낮추기) · reask(되묻기까지)
    hypo_min_calls: int = 2  # 첫 가설 전에 끝나야 하는 기록 조회 수
    hypo_max_rounds: int = 2  # 조사 한 건의 hypothesize 횟수
    # AI 20: 잇는 길 확인(첫 글의 [앞 경보] 구역, 지침 한 줄, 결론의 relations 칸, 허브가 그래프로 센 길 위의 기록). 기본 끔. 끄면 모델에 보이는 글·응답이 이 장치 전과 같다
    link_check: str = "off"  # off · mark(후보·결론 칸·목록·표기) · reask(되묻기까지)
    link_window_min: int = 120  # 앞 경보 후보의 시각 창(이번 경보 첫 시각 전 분)
    link_max: int = 3  # 앞 경보 후보 수


@dataclass(frozen=True)
class LgConfig:
    enabled: bool = True
    provider: str = "stub"
    region: str = REGION
    model_id: str = "anthropic.claude-sonnet-5"
    endpoint_url: str = ""
    demo_data_only: bool = False  # 시연 전용 표시. 켜야만 글로벌 추론 프로필을 받는다
    thinking: bool = False
    effort: str = "low"  # provider = "anthropic"만 쓴다(생각을 끌 수 없어 깊이만 정한다)
    timeout_sec: int = 60
    connect_timeout_sec: int = 5
    throttle_retries: int = 2
    body_keep_days: int = 90
    max_tokens: dict[str, int] = field(default_factory=lambda: dict(DEFAULTS["max_tokens"]))
    output_chars: dict[str, int] = field(default_factory=lambda: dict(DEFAULTS["output_chars"]))
    breaker: BreakerConfig = field(default_factory=BreakerConfig)
    route_rules: dict[str, Any] | None = None  # [lg.route_rules] — 없으면 코드의 ROUTE_RULES
    local: LocalConfig = field(default_factory=LocalConfig)
    routing: dict[str, str] = field(default_factory=lambda: {p: "external" for p in PURPOSES})
    investigate: InvestigateConfig = field(default_factory=InvestigateConfig)

    @property
    def cross_region(self) -> bool:
        """외부 모델의 추론이 서울 밖에서 될 수 있는 설정인가(시연 전용 글로벌 프로필, Anthropic API)."""
        return self.provider == "anthropic" or self.model_id.split(".", 1)[0].lower() == DEMO_PROFILE_PREFIX

    def routing_for(self, purpose: str) -> str:
        return self.routing.get(purpose, "external")

    def max_tokens_for(self, purpose: str) -> int:
        return int(self.max_tokens[purpose])

    def output_chars_for(self, purpose: str) -> int:
        return int(self.output_chars.get(purpose) or 2000)


def check_model_id(model_id: Any, *, demo_data_only: bool = False) -> str:
    """리전 내 기본 모델 ID만 받는다. 맞지 않으면 `ConfigError`.

    `demo_data_only`면 글로벌 추론 프로필(`global.` + 기본 모델 ID)도 받는다(시연 전용, 모듈 설명 참고).
    """
    if not isinstance(model_id, str) or not model_id.strip():
        raise ConfigError("model_id가 없습니다.")
    m = model_id.strip()
    if m.lower().startswith("arn:"):
        raise ConfigError(f"model_id에 ARN({m[:60]})은 쓸 수 없습니다. 리전 내 기본 모델 ID(예 anthropic.claude-sonnet-5)를 넣으십시오.")
    if "inference-profile" in m.lower():
        raise ConfigError("model_id에 추론 프로필은 쓸 수 없습니다(AI 00 3.3절).")
    head = m.split(".", 1)[0].lower()
    if head in GEO_PREFIXES:
        base = m.split(".", 1)[1] if "." in m else ""
        if demo_data_only and head == DEMO_PROFILE_PREFIX:
            if not _MODEL_RE.match(base) or base.split(".", 1)[0].lower() not in MODEL_PROVIDERS:
                raise ConfigError(f"model_id '{m}'은(는) 글로벌 추론 프로필 꼴({DEMO_PROFILE_PREFIX}.anthropic.…)이 아닙니다.")
            return m
        raise ConfigError(f"model_id '{m}'은(는) 교차 리전 추론 프로필({head}.)입니다. 요청이 서울 밖에서 처리될 수 있어 쓰지 않습니다(AI 00 3.3절). "
                          f"시연에서 꾸민 자료만 보낼 때에 한해 demo_data_only = true와 함께 {DEMO_PROFILE_PREFIX}. 프로필만 받습니다.")
    if not _MODEL_RE.match(m) or head not in MODEL_PROVIDERS:
        raise ConfigError(f"model_id '{m}'은(는) 리전 내 기본 모델 ID 꼴({'·'.join(p + '.…' for p in MODEL_PROVIDERS)})이 아닙니다.")
    return m


def check_endpoint(url: Any, region: str) -> str:
    if url in (None, ""):
        return ""
    if not isinstance(url, str):
        raise ConfigError("endpoint_url은 글이어야 합니다.")
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        raise ConfigError("endpoint_url은 https 주소여야 합니다.")
    if not host.endswith(".amazonaws.com") or "bedrock-runtime" not in host or region not in host:
        raise ConfigError(f"endpoint_url은 {region}의 bedrock-runtime 엔드포인트(공개 또는 VPC 엔드포인트 DNS 이름)여야 합니다.")
    if parts.path not in ("", "/") or parts.query or parts.username or parts.password:
        raise ConfigError("endpoint_url에는 경로·쿼리·사용자 정보를 넣지 않습니다.")
    return f"https://{host}" + (f":{parts.port}" if parts.port else "")


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ConfigError(f"{name}은(는) {lo}~{hi} 사이의 정수입니다.")
    return v


def check_route_rules(raw: Any) -> dict[str, Any] | None:
    """`[lg.route_rules]`: 코드의 기본값(tl/route.py `ROUTE_RULES`)을 덮는다. 완화도 할 수 있으므로 파일로만 받는다(00 3.2절)."""
    if raw in (None, {}):
        return None
    from ..tl.route import ROUTE_RULES

    if not isinstance(raw, dict):
        raise ConfigError("[lg.route_rules]는 표여야 합니다.")
    extra = set(raw) - set(ROUTE_RULES)
    if extra:
        raise ConfigError(f"[lg.route_rules]에 모르는 키: {', '.join(sorted(extra))}")
    out = dict(ROUTE_RULES)
    if "exclude_origins" in raw:
        v = raw["exclude_origins"]
        if not isinstance(v, list) or any(not isinstance(x, int) or not 1 <= x <= 3 for x in v):
            raise ConfigError("exclude_origins는 출처 번호(1~3) 목록입니다.")
        out["exclude_origins"] = tuple(v)
    for k, lo, hi in (("exclude_grade_min", 1, 5), ("meta_only_grade_min", 1, 5), ("unknown_grade_as", 1, 4),
                      ("unknown_origin_as", 1, 3), ("local_full_text_grade_max", 1, 3)):
        # local_full_text_grade_max는 3(대외비)까지만: 통제기술(4)은 사내 모델에도 파일로도 열 수 없다(04 2절)
        if k in raw:
            out[k] = _int(raw[k], k, lo, hi)
    return out


def check_model_cd(v: Any, name: str = "model_cd") -> str:
    if not isinstance(v, str) or not _MODEL_CD_RE.match(v):
        raise ConfigError(f"{name}은(는) 영문 소문자·숫자·.-_로 된 2~32자입니다(추론 서버의 alias와 같아야 한다).")
    return v


def check_base_url(url: Any) -> str:
    """사내 추론 서버 주소. 호스트는 루프백·사설 IPv4 숫자 주소만(도메인 이름 거부), 경로는 `/v1`로 끝나는 꼴만."""
    if not isinstance(url, str) or not url.strip():
        raise ConfigError("[lg.local] base_url이 없습니다.")
    u = url.strip()
    if any(ch.isspace() for ch in u) or "\\" in u or "@" in u:
        raise ConfigError("[lg.local] base_url에 공백·역빗금·사용자 정보를 넣지 않습니다.")
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https"):
        raise ConfigError("[lg.local] base_url은 http 또는 https 주소입니다.")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ConfigError("[lg.local] base_url에는 쿼리·조각·사용자 정보를 넣지 않습니다.")
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        raise ConfigError("[lg.local] base_url의 포트가 잘못됐습니다.") from None
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            raise ConfigError(f"[lg.local] base_url의 호스트 '{host}'은(는) 숫자 IP 주소가 아닙니다. 도메인 이름은 받지 않습니다"
                              "(DNS가 바뀌면 밖을 가리킬 수 있다, 04 6.1절).") from None
        if ip.version != 4 or not any(ip in n for n in LOCAL_NETS):
            raise ConfigError(f"[lg.local] base_url의 호스트 {host}은(는) 루프백(127.0.0.0/8)·사설 IP(10/8, 172.16/12, 192.168/16)가 "
                              "아닙니다. 사내 모델이라는 이름으로 외부 API를 붙이지 않습니다(04 6.1절).")
    if not _V1_PATH_RE.match(parts.path or ""):
        raise ConfigError("[lg.local] base_url의 경로는 /v1로 끝나야 합니다(예 http://127.0.0.1:8600/v1).")
    path = parts.path.rstrip("/")
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "") + path


def check_local(raw: Any) -> LocalConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("[lg.local]은 표여야 합니다.")
    extra = set(raw) - set(LOCAL_DEFAULTS)
    if extra:
        raise ConfigError(f"[lg.local]에 모르는 키: {', '.join(sorted(extra))}")
    r = {**LOCAL_DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise ConfigError("[lg.local] enabled는 true 또는 false입니다.")
    if r["provider"] not in LOCAL_PROVIDERS:
        raise ConfigError(f"[lg.local] provider는 {', '.join(LOCAL_PROVIDERS)} 중 하나입니다.")
    env = r["api_key_env"]
    if not isinstance(env, str) or not _ENV_NAME_RE.match(env):
        raise ConfigError("[lg.local] api_key_env는 환경 변수 이름(영문 대문자·숫자·_)입니다. 키 값은 이 파일에 넣지 않습니다.")
    ftp = r["full_text_purposes"]
    if not isinstance(ftp, list) or any(not isinstance(x, str) for x in ftp):
        raise ConfigError("[lg.local] full_text_purposes는 목적 이름 목록입니다.")
    unknown = [x for x in ftp if x not in PURPOSES]
    if unknown:
        raise ConfigError(f"[lg.local] full_text_purposes에 모르는 목적: {', '.join(unknown)}")
    banned = [x for x in ftp if x in NO_FULL_TEXT_PURPOSES]
    if banned:
        raise ConfigError(f"[lg.local] full_text_purposes에 {', '.join(banned)}을(를) 넣을 수 없습니다. 결과가 묻는 직원에게 가고, "
                          "그 직원이 대외비를 볼 권한이 있는지 허브가 판단하지 않습니다(04 3.2절).")
    return LocalConfig(enabled=r["enabled"], provider=r["provider"], base_url=check_base_url(r["base_url"]),
                       model_cd=check_model_cd(r["model_cd"], "[lg.local] model_cd"), api_key_env=env,
                       timeout_sec=_int(r["timeout_sec"], "[lg.local] timeout_sec", 1, 600),
                       connect_timeout_sec=_int(r["connect_timeout_sec"], "[lg.local] connect_timeout_sec", 1, 60),
                       full_text_purposes=tuple(dict.fromkeys(ftp)))


def check_routing(raw: Any) -> dict[str, str]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("[lg.routing]은 표여야 합니다.")
    extra = set(raw) - set(PURPOSES)
    if extra:
        raise ConfigError(f"[lg.routing]에 모르는 목적: {', '.join(sorted(extra))}")
    out = {p: "external" for p in PURPOSES}
    for p, mode in raw.items():
        if mode not in ROUTING_MODES:
            raise ConfigError(f"[lg.routing] {p}는 {', '.join(ROUTING_MODES)} 중 하나입니다.")
        out[p] = mode
    return out


def check_investigate(raw: Any) -> InvestigateConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("[lg.investigate]는 표여야 합니다.")
    extra = set(raw) - set(INVESTIGATE_DEFAULTS)
    if extra:
        raise ConfigError(f"[lg.investigate]에 모르는 키: {', '.join(sorted(extra))}")
    r = {**INVESTIGATE_DEFAULTS, **raw}
    for k in ("enabled", "demo_data_only", "findings", "prior_cases", "extra_rules", "approved_work", "program_check"):
        if not isinstance(r[k], bool):
            raise ConfigError(f"[lg.investigate] {k}는 true 또는 false입니다.")
    if r["change_check"] not in CHANGE_CHECKS:
        raise ConfigError(f"[lg.investigate] change_check는 {'·'.join(CHANGE_CHECKS)} 중 하나입니다.")
    if r["extra_rules"] and not r["findings"]:
        raise ConfigError("[lg.investigate] extra_rules는 findings가 켜져 있어야 켤 수 있습니다(지침 10이 findings 칸을 말한다).")
    if r["hypotheses"] not in HYPOTHESES:
        raise ConfigError(f"[lg.investigate] hypotheses는 {'·'.join(HYPOTHESES)} 중 하나입니다.")
    for k, hi in (("hypo_min_calls", HYPO_MIN_CALLS_MAX), ("hypo_max_rounds", HYPO_MAX_ROUNDS_MAX)):
        v = r[k]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi:
            raise ConfigError(f"[lg.investigate] {k}는 1~{hi} 사이의 정수입니다.")
    if r["link_check"] not in LINK_CHECKS:
        raise ConfigError(f"[lg.investigate] link_check는 {'·'.join(LINK_CHECKS)} 중 하나입니다.")
    for k, hi in (("link_window_min", LINK_WINDOW_MAX), ("link_max", LINK_MAX_MAX)):
        v = r[k]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi:
            raise ConfigError(f"[lg.investigate] {k}는 1~{hi} 사이의 정수입니다.")
    win = r["change_window_min"]
    if isinstance(win, bool) or not isinstance(win, int) or not 1 <= win <= 720:
        raise ConfigError("[lg.investigate] change_window_min은 1~720 사이의 정수(분)입니다.")
    if r["provider"] not in INVESTIGATE_PROVIDERS:
        raise ConfigError(f"[lg.investigate] provider는 {', '.join(INVESTIGATE_PROVIDERS)} 중 하나입니다.")
    if r["provider"] == "gemini" and not r["demo_data_only"]:
        raise ConfigError("[lg.investigate] provider = \"gemini\"는 시연용입니다(무료 등급의 입력은 구글의 제품 개선에 쓰인다, 06 4.1절). "
                          "꾸민 자료와 실습망 기록만 보낸다는 뜻으로 demo_data_only = true를 적어야 허브가 뜹니다.")
    if not isinstance(r["model_id"], str) or not _INVESTIGATE_MODEL_RE.match(r["model_id"]):
        raise ConfigError("[lg.investigate] model_id는 영문 소문자·숫자·.-로 된 2~64자입니다.")
    if r["provider"] == "anthropic":
        if not r["demo_data_only"]:
            raise ConfigError("[lg.investigate] provider = \"anthropic\"는 시연용입니다(개인 계정의 외부 API라 서울 리전 밖에서 처리된다). "
                              "꾸민 자료와 실습망 기록만 보낸다는 뜻으로 demo_data_only = true를 적어야 허브가 뜹니다.")
        if not r["model_id"].startswith("claude-"):
            raise ConfigError("[lg.investigate] provider = \"anthropic\"의 model_id는 claude-로 시작하는 Anthropic API 모델 ID입니다(예 claude-opus-5-5).")
    if r["provider"] == "bedrock":  # [lg]와 같은 규칙: 리전 내 기본 모델 ID, demo_data_only일 때만 global. 프로필
        try:
            check_model_id(r["model_id"], demo_data_only=r["demo_data_only"])
        except ConfigError as e:
            raise ConfigError(f"[lg.investigate] {e.message}") from None
    env = r["api_key_env"]
    if not isinstance(env, str) or not _ENV_NAME_RE.match(env):
        raise ConfigError("[lg.investigate] api_key_env는 환경 변수 이름(영문 대문자·숫자·_)입니다. 키 값은 이 파일에 넣지 않습니다.")
    if env in SECRET_ENVS:
        raise ConfigError(f"[lg.investigate] api_key_env에 {env}은(는) 쓸 수 없습니다. 그 값이 외부 공급자에게 나갑니다.")
    if r["thinking"] not in INVESTIGATE_THINKING:
        raise ConfigError(f"[lg.investigate] thinking은 {'·'.join(INVESTIGATE_THINKING)} 중 하나입니다.")
    if r["provider"] == "anthropic":
        if r["thinking"] not in ANTHROPIC_EFFORTS:
            raise ConfigError(f"[lg.investigate] provider = \"anthropic\"는 생각을 끌 수 없습니다. thinking에 {'·'.join(ANTHROPIC_EFFORTS)} 중 하나를 정하십시오.")
    elif r["thinking"] != "off" and r["provider"] != "bedrock":
        raise ConfigError("[lg.investigate] thinking은 provider = \"bedrock\" 또는 \"anthropic\"에서만 켤 수 있습니다.")
    elif r["thinking"] not in BEDROCK_THINKING:
        raise ConfigError(f"[lg.investigate] provider = \"bedrock\"의 thinking은 {'·'.join(BEDROCK_THINKING)} 중 하나입니다.")
    caps = {k: _int(r[k], f"[lg.investigate] {k}", 1, INVESTIGATE_DEFAULTS[k])
            for k in ("max_turns", "max_tool_calls", "max_tokens", "timeout_sec")}
    return InvestigateConfig(enabled=r["enabled"], provider=r["provider"], model_id=r["model_id"], api_key_env=env,
                             demo_data_only=r["demo_data_only"], thinking=r["thinking"], findings=r["findings"],
                             change_check=r["change_check"], change_window_min=win, prior_cases=r["prior_cases"],
                             extra_rules=r["extra_rules"], approved_work=r["approved_work"],
                             program_check=r["program_check"], hypotheses=r["hypotheses"], hypo_min_calls=r["hypo_min_calls"],
                             hypo_max_rounds=r["hypo_max_rounds"], link_check=r["link_check"], link_window_min=r["link_window_min"],
                             link_max=r["link_max"], **caps)


def parse(raw: dict[str, Any] | None) -> LgConfig:
    """`settings.toml["lg"]` → `LgConfig`. 규칙에 맞지 않으면 `ConfigError`."""
    r = dict(DEFAULTS)
    r.update(raw or {})
    provider = r.get("provider")
    if provider not in PROVIDERS:
        raise ConfigError(f"provider는 {', '.join(PROVIDERS)} 중 하나입니다.")
    region = r.get("region")
    if region != REGION:
        raise ConfigError(f"region은 {REGION}(서울)만 씁니다. 지금 값: {region!r}")
    demo = r.get("demo_data_only")
    if not isinstance(demo, bool):
        raise ConfigError("demo_data_only는 true 또는 false입니다.")
    effort = r.get("effort")
    if effort not in ANTHROPIC_EFFORTS:
        raise ConfigError(f"effort는 {'·'.join(ANTHROPIC_EFFORTS)} 중 하나입니다(provider = \"anthropic\"만 쓴다).")
    if provider == "anthropic":
        # Anthropic API: 개인 계정의 외부 API라 서울 리전 밖에서 처리된다(조사 공급자 anthropic과 같은 규칙)
        if not demo:
            raise ConfigError("provider = \"anthropic\"는 시연용입니다(개인 계정의 외부 API라 서울 리전 밖에서 처리된다). "
                              "꾸민 자료만 보낸다는 뜻으로 demo_data_only = true를 적어야 허브가 뜹니다.")
        model_id = r.get("model_id")
        if not isinstance(model_id, str) or not _INVESTIGATE_MODEL_RE.match(model_id) or not model_id.startswith("claude-"):
            raise ConfigError("provider = \"anthropic\"의 model_id는 claude-로 시작하는 Anthropic API 모델 ID입니다(예 claude-opus-5-5).")
        if r.get("endpoint_url") not in (None, ""):
            raise ConfigError("provider = \"anthropic\"는 endpoint_url을 쓰지 않습니다(주소는 코드에 고정한다). 비워 두십시오.")
        endpoint = ""
        log.warning("시연 전용 설정입니다: 외부 모델 %s(Anthropic API)은(는) 서울 밖에서 처리됩니다. 꾸민 자료만 보내십시오(demo_data_only = true).",
                    model_id)
    else:
        model_id = check_model_id(r.get("model_id"), demo_data_only=demo)
        endpoint = check_endpoint(r.get("endpoint_url"), region)
    if model_id.split(".", 1)[0].lower() == DEMO_PROFILE_PREFIX and provider == "bedrock":
        log.warning("시연 전용 설정입니다: 외부 모델 %s은(는) 글로벌 추론 프로필이라 추론이 서울 밖에서 처리될 수 있습니다. "
                    "꾸민 자료만 보내십시오(demo_data_only = true).", model_id)
    if r.get("thinking") not in (False, None):
        raise ConfigError("thinking은 끔(false)만 씁니다(AI 00 3.3절. 켜면 maxTokens가 생각에 쓰일 수 있다).")
    if not isinstance(r.get("enabled"), bool):
        raise ConfigError("enabled는 true 또는 false입니다.")
    mt_raw = {**DEFAULTS["max_tokens"], **(r.get("max_tokens") or {})}
    max_tokens = {}
    for p in PURPOSES:
        max_tokens[p] = _int(mt_raw.get(p), f"max_tokens.{p}", 1, MAX_TOKENS_CAP)
    oc_raw = {**DEFAULTS["output_chars"], **(r.get("output_chars") or {})}
    output_chars = {p: _int(oc_raw.get(p), f"output_chars.{p}", 50, 20000) for p in PURPOSES}
    b = {**DEFAULTS["breaker"], **(r.get("breaker") or {})}
    fail_ratio = b.get("fail_ratio")
    if not isinstance(fail_ratio, (int, float)) or isinstance(fail_ratio, bool) or not 0 < fail_ratio <= 1:
        raise ConfigError("breaker.fail_ratio는 0보다 크고 1 이하입니다.")
    breaker = BreakerConfig(window_min=_int(b.get("window_min"), "breaker.window_min", 1, 120),
                            min_calls=_int(b.get("min_calls"), "breaker.min_calls", 1, 1000),
                            fail_ratio=float(fail_ratio), open_min=_int(b.get("open_min"), "breaker.open_min", 1, 1440))
    return LgConfig(enabled=r["enabled"], provider=provider, region=region, model_id=model_id, endpoint_url=endpoint,
                    demo_data_only=demo, thinking=False, effort=effort, timeout_sec=_int(r.get("timeout_sec"), "timeout_sec", 1, 300),
                    connect_timeout_sec=_int(r.get("connect_timeout_sec"), "connect_timeout_sec", 1, 60),
                    throttle_retries=_int(r.get("throttle_retries"), "throttle_retries", 0, 5),
                    body_keep_days=_int(r.get("body_keep_days"), "body_keep_days", 1, 3650),
                    max_tokens=max_tokens, output_chars=output_chars, breaker=breaker,
                    route_rules=check_route_rules(r.get("route_rules")), local=check_local(r.get("local")),
                    routing=check_routing(r.get("routing")), investigate=check_investigate(r.get("investigate")))


def from_settings(settings: Any) -> LgConfig:
    return parse((getattr(settings, "toml", None) or {}).get("lg"))


_override: LgConfig | None = None


def set_override(c: LgConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> LgConfig:
    """지금 허브 설정의 `[lg]`(시작 때 읽은 값)."""
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_lg_config", None)
    if isinstance(cached, LgConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._lg_config = c
    except AttributeError:
        pass
    return c
