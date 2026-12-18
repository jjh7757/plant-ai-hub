"""공급자 어댑터 (AI 00 3.3절, 01 4.2절 ⑨).

| 어댑터 | 하는 일 |
|---|---|
| `stub` | 네트워크 없이 결정적인 답을 만든다(시험·오프라인 시연의 기본). 같은 입력이면 같은 답 |
| `bedrock` | boto3 `bedrock-runtime` Converse. 서울 리전, 설정의 `endpoint_url`, 리전 내 기본 모델 ID, `maxTokens` 명시, 생각 기능 끔, 시간 제한, ThrottlingException만 다시 시도 |
| `anthropic` | Anthropic API(Claude Opus 5.5) 단발 대화, 공식 SDK `anthropic`. 시연 전용(`demo_data_only`). 키·주소·오류 처리는 조사 어댑터와 같은 함수 |
| `openai_compat` | 사내 추론 서버(AI 04). 이름(차단기 키)은 `local`. 사내 `stub`도 이름 `local`로 만든다(`build_local`) |

단계별 조사(AI 06 4절)는 단계 호출용 인터페이스 `Investigator`를 쓴다(맨 아래): `stub`, `gemini`(Interactions API, 시연용),
`bedrock`(Converse 도구 사용), `anthropic`(Anthropic API의 Claude Opus 5.5, 공식 SDK `anthropic`).

어댑터는 `ProviderResult` 또는 `ProviderError`를 낸다. `ProviderError.transient`가 참인 것(시간 초과·5xx·throttling 재시도 소진)만
회로 차단기의 실패로 센다(01 4.5절). 설정 오류(권한·모델 접근·검증 실패)는 차단기를 열지 않는다.

**생각 기능 끄기**: Claude Sonnet 5는 `thinking`을 빼면 적응형 생각이 켜진 채로 돈다. 그래서 빼지 않고
`additionalModelRequestFields = {"thinking": {"type": "disabled"}}`를 **명시해 보낸다**(Sonnet 5는 disabled를 받는다).
`temperature`·`top_p`는 Sonnet 5에서 받지 않으므로 보내지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import LgConfig

THINKING_OFF = {"thinking": {"type": "disabled"}}
TRANSIENT_CODES = {"ModelTimeoutException", "ServiceUnavailableException", "InternalServerException",
                   "ModelNotReadyException", "ServiceException"}


@dataclass
class ProviderResult:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str | None = None
    attempts: int = 1
    meta: dict[str, Any] = field(default_factory=dict)  # 감사에 더 남길 값(anthropic: 실제 답한 모델·거절 대체 여부·effort)


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, *, transient: bool, attempts: int = 1, usage: tuple[int, int] = (0, 0)):
        super().__init__(message)
        self.kind, self.message, self.transient, self.attempts = kind, message, transient, attempts
        self.usage = usage  # 쓸 수 없는 답에도 든 토큰(입력, 출력). 한도에 센다


@dataclass
class Prompt:
    """⑦에서 만든 프롬프트. `system`은 허브 머리말(목적별 고정), `user`는 문장틀 + 데이터 구획 + 에이전트 글."""

    purpose: str
    system: str
    user: str
    max_tokens: int
    refs: list[str] = field(default_factory=list)
    titles: list[tuple[str, str]] = field(default_factory=list)  # stub이 쓰는 (ref, 한 줄)

    def as_dict(self) -> dict:
        return {"purpose": self.purpose, "system": self.system, "user": self.user, "max_tokens": self.max_tokens}


class Provider(Protocol):
    name: str
    model_id: str

    def converse(self, prompt: Prompt) -> ProviderResult: ...


# ---------------------------------------------------------------- stub


class StubProvider:
    """정해진 규칙으로 답을 만든다. 자료의 앞 세 건을 한 줄씩 옮겨 쓴다(경보 문구에 든 주소가 출력 정리에서 지워지는 것을 보이려고
    일부러 자료 글을 그대로 옮긴다). 토큰 수는 글자 수로 어림한다."""

    name = "stub"
    tier = "사외"

    def __init__(self, model_id: str = "stub.deterministic-1", *, name: str = "stub", tier: str = "사외"):
        # 사내 stub(04 6.1절 `provider = "stub"`)은 이름 `local`로 만든다: 차단기 키가 외부 공급자(stub·bedrock)와 겹치지 않게
        self.model_id = model_id
        self.name = name
        self.tier = tier
        self.calls: list[Prompt] = []

    def converse(self, prompt: Prompt) -> ProviderResult:
        self.calls.append(prompt)
        digest = hashlib.sha256((prompt.system + "\n" + prompt.user).encode("utf-8")).hexdigest()[:8]
        if prompt.purpose == "briefing.compose":
            lines = [f"[시험 응답 {digest}] 먼저 볼 것:"]
            for i, (ref, title) in enumerate(prompt.titles[:3], start=1):
                lines.append(f"{i}. {title} ({ref})")
            if len(lines) == 1:
                lines.append("자료가 없어 우선순위를 정하지 않았습니다.")
        else:
            first = prompt.titles[0][1] if prompt.titles else "확인한 자료가 없습니다."
            lines = [f"[시험 응답 {digest}] {first}"]
        text = "\n".join(lines)
        return ProviderResult(text=text, input_tokens=max(1, (len(prompt.system) + len(prompt.user)) // 4),
                              output_tokens=min(prompt.max_tokens, max(1, len(text) // 4)), stop_reason="end_turn")


# ---------------------------------------------------------------- bedrock


class BedrockProvider:
    """boto3 `bedrock-runtime` Converse. 클라이언트는 처음 부를 때 만든다(만들 때 네트워크를 쓰지 않는다).

    - 자격 증명은 기본 체인(사내 서버: IAM Roles Anywhere의 credential_process, 개발 PC: `aws login`의 단기 자격 증명)이다.
      허브 설정에 키를 넣는 곳이 없다.
    - botocore의 자체 재시도는 끈다(`total_max_attempts = 1`). ThrottlingException만 이 어댑터가 `throttle_retries`번 다시 시도한다
      (01 4.2절 ⑨). 5xx·시간 초과는 다시 시도하지 않고 차단기에 실패로 센다.
    """

    name = "bedrock"
    tier = "사외"

    def __init__(self, c: LgConfig, *, client: Any = None, sleep: Callable[[float], None] = time.sleep):
        self.model_id = c.model_id
        self.region = c.region
        self.endpoint_url = c.endpoint_url or None
        self.timeout_sec = c.timeout_sec
        self.connect_timeout_sec = c.connect_timeout_sec
        self.throttle_retries = c.throttle_retries
        self._client = client
        self._sleep = sleep

    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            bc = Config(region_name=self.region, connect_timeout=self.connect_timeout_sec, read_timeout=self.timeout_sec,
                        retries={"total_max_attempts": 1, "mode": "standard"})
            self._client = boto3.session.Session().client("bedrock-runtime", region_name=self.region,
                                                          endpoint_url=self.endpoint_url, config=bc)
        return self._client

    def request(self, prompt: Prompt) -> dict:
        """Converse 요청 본문. 시험이 요청 모양(모델 ID·maxTokens·생각 끔)을 이 함수와 Stubber로 확인한다."""
        return {
            "modelId": self.model_id,
            "system": [{"text": prompt.system}],
            "messages": [{"role": "user", "content": [{"text": prompt.user}]}],
            "inferenceConfig": {"maxTokens": int(prompt.max_tokens)},
            "additionalModelRequestFields": THINKING_OFF,
        }

    def converse(self, prompt: Prompt) -> ProviderResult:
        from botocore.exceptions import (
            BotoCoreError, ClientError, ConnectTimeoutError, EndpointConnectionError, NoCredentialsError,
            ReadTimeoutError,
        )

        req = self.request(prompt)
        attempts = 0
        while True:
            attempts += 1
            try:
                resp = self.client().converse(**req)
                break
            except ClientError as e:
                code = (e.response.get("Error") or {}).get("Code") or "ClientError"
                status = int((e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode") or 0)
                if code == "ThrottlingException":
                    if attempts <= self.throttle_retries:
                        self._sleep(min(8.0, 1.0 * (2 ** (attempts - 1))))
                        continue
                    raise ProviderError("throttling", "ThrottlingException 재시도를 모두 썼습니다.", transient=True,
                                        attempts=attempts) from None
                transient = code in TRANSIENT_CODES or status >= 500
                raise ProviderError(code, f"{code}({status})", transient=transient, attempts=attempts) from None
            except (ReadTimeoutError, ConnectTimeoutError, EndpointConnectionError) as e:
                raise ProviderError("timeout", type(e).__name__, transient=True, attempts=attempts) from None
            except NoCredentialsError:
                raise ProviderError("credentials", "AWS 자격 증명이 없습니다.", transient=False, attempts=attempts) from None
            except BotoCoreError as e:
                raise ProviderError("botocore", type(e).__name__, transient=True, attempts=attempts) from None
        content = ((resp.get("output") or {}).get("message") or {}).get("content") or []
        text = "".join(b.get("text", "") for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
        usage = resp.get("usage") or {}
        return ProviderResult(text=text, input_tokens=int(usage.get("inputTokens") or 0),
                              output_tokens=int(usage.get("outputTokens") or 0), stop_reason=resp.get("stopReason"),
                              attempts=attempts)


def build(c: LgConfig) -> Provider:
    if c.provider == "bedrock":
        return BedrockProvider(c)
    if c.provider == "anthropic":
        return AnthropicProvider(c)
    return StubProvider()


# ---------------------------------------------------------------- anthropic (단발 대화와 단계별 조사가 같이 쓰는 부분)

ANTHROPIC_URL = "https://api.anthropic.com"
ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"
ANTHROPIC_MAX_RETRIES = 2
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def anthropic_client(timeout_sec: int) -> Any:
    """공식 SDK 클라이언트. 키는 환경 변수 `ANTHROPIC_API_KEY`에서만 읽고, 없거나 머리글에 실을 수 없는 값이면 `ProviderError`.
    주소는 코드에 고정한다(SDK가 읽는 `ANTHROPIC_BASE_URL`로 키가 다른 곳에 가지 않게). 프록시는 SDK(httpx)가 `HTTPS_PROXY`를 따른다."""
    import os

    key = (os.environ.get(ANTHROPIC_KEY_ENV) or "").strip()
    if not key or not key.isascii() or not key.isprintable():  # 머리글에 실을 수 없는 값은 HTTP 라이브러리 오류 글에 그대로 실린다
        raise ProviderError("api_key_missing", f"환경 변수 {ANTHROPIC_KEY_ENV}에 쓸 수 있는 API 키가 없습니다.", transient=False)
    import anthropic

    return anthropic.Anthropic(api_key=key, base_url=ANTHROPIC_URL, timeout=float(timeout_sec), max_retries=ANTHROPIC_MAX_RETRIES)


def anthropic_create(client: Any, body: dict, timeout: float) -> Any:
    """`client.beta.messages.create`. SDK 오류를 `ProviderError`로 바꾼다(상태 숫자와 종류만, 키·응답 글은 옮기지 않는다)."""
    import anthropic

    try:
        return client.beta.messages.create(**body, timeout=max(1.0, timeout))
    except anthropic.APITimeoutError as e:
        raise ProviderError("timeout", type(e).__name__, transient=True, attempts=1 + ANTHROPIC_MAX_RETRIES) from None
    except anthropic.APIConnectionError as e:
        raise ProviderError("connect", type(e).__name__, transient=True, attempts=1 + ANTHROPIC_MAX_RETRIES) from None
    except anthropic.APIStatusError as e:
        st = int(getattr(e, "status_code", 0) or 0)
        transient = st in (408, 409, 429) or st >= 500
        raise ProviderError("throttling" if st == 429 else f"http_{st}", f"Anthropic {st}", transient=transient) from None


def anthropic_used(resp: Any) -> tuple[int, int]:
    """(입력, 출력) 토큰. 입력에는 캐시 쓰기·읽기도 넣는다."""
    u = getattr(resp, "usage", None)
    if u is None:
        return 0, 0
    n = lambda v: int(v or 0)  # noqa: E731
    return (n(u.input_tokens) + n(getattr(u, "cache_creation_input_tokens", 0)) + n(getattr(u, "cache_read_input_tokens", 0)),
            n(u.output_tokens))


def anthropic_meta(resp: Any) -> dict:
    """실제 답한 모델과 거절 대체 여부(다른 모델이 답했는데 요청한 모델로 오해하지 않게), 버려진 생각 블록 수."""
    its = getattr(getattr(resp, "usage", None), "iterations", None) or []
    return {"served_model": str(getattr(resp, "model", "") or ""), "fallback": any(getattr(i, "type", None) == "fallback_message" for i in its),
            "thinking_dropped": sum(getattr(t, "type", None) == "thinking_dropped" for t in (getattr(resp, "input_transformations", None) or []))}


def anthropic_stop(resp: Any, used: tuple[int, int], ok: tuple[str, ...]) -> None:
    """쓸 수 없는 종료(출력 한도·거절·모르는 사유)는 `ProviderError`(쓴 토큰 포함, 한도에 센다)."""
    stop = getattr(resp, "stop_reason", None)
    if stop == "max_tokens":
        raise ProviderError("max_tokens", "응답이 출력 한도에 걸려 잘렸습니다.", transient=False, usage=used)
    if stop == "refusal":
        cat = getattr(getattr(resp, "stop_details", None), "category", None)
        raise ProviderError("refusal", "모델이 답을 거절했습니다" + (f"(분류 {cat})." if cat else "."), transient=False, usage=used)
    if stop not in ok:
        raise ProviderError(f"stop_{stop}"[:40], f"예상하지 못한 종료 사유({stop}).", transient=False, usage=used)


class AnthropicProvider:
    """Anthropic API(Claude Opus 5.5)의 단발 대화(`briefing.compose` 등 `llm.converse`). 공식 SDK `anthropic`의 `client.beta.messages.create`.

    - 키·주소·재시도(SDK `max_retries=2`)·오류 처리는 단계별 조사의 `AnthropicInvestigator`와 같은 함수(`anthropic_*`)를 쓴다.
      클라이언트는 처음 부를 때 만든다. 키가 없으면 그때 `ProviderError("api_key_missing")`이고 게이트웨이는 503 `llm_unavailable`
      (fallback)을 돌려준다(에이전트는 "모델 의견을 생략했습니다"로 쓴다).
    - 생각은 끌 수 없다. `thinking = adaptive` + `output_config.effort`(`[lg] effort`)를 보낸다. 생각 토큰도 `max_tokens`(목적별 상한)에 든다.
      응답에서는 글 블록만 쓴다(생각 블록은 버린다. 단발이라 되돌릴 일이 없다).
    - 거절 대비 자동 대체(beta `server-side-fallback-2026-07-01`, `fallbacks = "default"`)를 켠다. 실제 답한 모델·대체 여부는 `meta`로 감사에 남긴다.
    - 출력 한도·거절은 `ProviderError`(transient 아님, 쓴 토큰은 `usage`로 한도에 센다). 시간 초과·연결 실패·429·5xx는 transient(차단기에 센다).
    - 프롬프트 캐시는 쓰지 않는다(하루 한 번 부르는 목적이라 이득이 없다).
    """

    name = "anthropic"
    tier = "사외"

    def __init__(self, c: LgConfig, *, client: Any = None):
        self.model_id = c.model_id
        self.effort = c.effort
        self.timeout_sec = c.timeout_sec
        self._client = client

    def client(self) -> Any:
        if self._client is None:
            self._client = anthropic_client(self.timeout_sec)
        return self._client

    def request(self, prompt: Prompt) -> dict:
        """`client.beta.messages.create`에 줄 인자(키는 들어가지 않는다). 시험이 모양을 이 함수로 확인한다."""
        return {"model": self.model_id, "max_tokens": int(prompt.max_tokens), "system": prompt.system,
                "messages": [{"role": "user", "content": prompt.user}],
                "thinking": {"type": "adaptive"}, "output_config": {"effort": self.effort},
                "fallbacks": "default", "betas": [FALLBACK_BETA]}

    def converse(self, prompt: Prompt) -> ProviderResult:
        resp = anthropic_create(self.client(), self.request(prompt), float(self.timeout_sec))
        used = anthropic_used(resp)
        anthropic_stop(resp, used, ("end_turn", "stop_sequence"))
        text = "".join(str(getattr(b, "text", "") or "") for b in (getattr(resp, "content", None) or []) if getattr(b, "type", None) == "text")
        meta = anthropic_meta(resp)
        meta.pop("thinking_dropped", None)  # 단발 대화에는 되돌리는 생각 블록이 없다
        meta["effort"] = self.effort
        return ProviderResult(text=text.strip(), input_tokens=used[0], output_tokens=used[1], stop_reason=getattr(resp, "stop_reason", None),
                              meta=meta)


# ---------------------------------------------------------------- 사내 모델: OpenAI 호환 chat/completions (04 5.2절·6.2절 ⑨)

LOCAL_NAME = "local"  # 사내 공급자의 차단기 키(외부 stub·bedrock과 겹치지 않는다)
_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.S | re.I)


class OpenAICompatProvider:
    """사내 추론 서버(llama.cpp `llama-server`, vLLM)의 OpenAI 호환 `POST {base_url}/chat/completions`.

    - `max_tokens` 명시, `temperature: 0`, `stream: false`. 다시 시도하지 않는다.
    - 생각 기능은 `chat_template_kwargs: {"enable_thinking": false}`로 끈다(Qwen3 계열 문장틀이 읽는 값. 모르는 서버는 무시한다).
      그래도 답에 `<think>…</think>`가 붙어 오면 떼어 낸다.
    - 응답의 `model`이 있고 `model_cd`와 다르면 `ProviderError("model_mismatch")`(차단기에 세지 않는다). 누가 추론 서버의 모델을 바꿔
      끼우면 첫 호출에서 드러난다(04 5.2절).
    - 시간 초과·연결 실패·5xx는 `transient`(차단기에 센다), 4xx는 아니다.
    - API 키는 `api_key_env`의 환경 변수에서 부를 때마다 읽는다. 설정·감사·로그에 남기지 않는다.
    - 프록시 환경 변수는 따르지 않는다(`trust_env=False`): 사내 주소로 가는 요청이 프록시를 거쳐 밖으로 나가지 않게.
    """

    name = LOCAL_NAME
    tier = "사내"

    def __init__(self, base_url: str, model_cd: str, *, api_key_env: str, timeout_sec: int = 120,
                 connect_timeout_sec: int = 5, transport: Any = None):
        self.base_url = base_url.rstrip("/")
        self.model_id = model_cd
        self.api_key_env = api_key_env
        self.timeout_sec = timeout_sec
        self.connect_timeout_sec = connect_timeout_sec
        self._transport = transport

    def request(self, prompt: Prompt) -> dict:
        """요청 본문. 시험이 모양(모델 이름·max_tokens·생각 끔)을 이 함수로 확인한다."""
        return {
            "model": self.model_id,
            "messages": [{"role": "system", "content": prompt.system}, {"role": "user", "content": prompt.user}],
            "max_tokens": int(prompt.max_tokens),
            "temperature": 0,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }

    def _client(self):
        import httpx

        return httpx.Client(timeout=httpx.Timeout(float(self.timeout_sec), connect=float(self.connect_timeout_sec)),
                            transport=self._transport, trust_env=False, follow_redirects=False)

    def converse(self, prompt: Prompt) -> ProviderResult:
        import os

        import httpx

        key = os.environ.get(self.api_key_env) or ""
        if not key:
            raise ProviderError("api_key_missing", f"환경 변수 {self.api_key_env}에 사내 추론 서버 API 키가 없습니다.",
                                transient=False)
        try:
            with self._client() as cl:
                resp = cl.post(f"{self.base_url}/chat/completions", json=self.request(prompt),
                               headers={"Authorization": f"Bearer {key}"})
        except httpx.TimeoutException as e:
            raise ProviderError("timeout", type(e).__name__, transient=True) from None
        except httpx.TransportError as e:
            raise ProviderError("connect", type(e).__name__, transient=True) from None
        if resp.status_code >= 500:
            raise ProviderError(f"http_{resp.status_code}", f"추론 서버 {resp.status_code}", transient=True)
        if resp.status_code >= 400 or resp.status_code < 200:
            raise ProviderError(f"http_{resp.status_code}", f"추론 서버 {resp.status_code}", transient=False)
        try:
            data = resp.json()
            choice = (data.get("choices") or [])[0]
            content = (choice.get("message") or {}).get("content")
        except (ValueError, IndexError, AttributeError, TypeError):
            raise ProviderError("bad_response", "추론 서버 응답 모양이 OpenAI 호환이 아닙니다.", transient=True) from None
        served = data.get("model")
        if served not in (None, "") and served != self.model_id:
            raise ProviderError("model_mismatch", f"추론 서버의 모델({str(served)[:60]})이 승인한 {self.model_id}가 아닙니다.",
                                transient=False)
        text = _THINK_BLOCK.sub("", content if isinstance(content, str) else "")
        usage = data.get("usage") or {}
        return ProviderResult(text=text.strip(), input_tokens=int(usage.get("prompt_tokens") or 0),
                              output_tokens=int(usage.get("completion_tokens") or 0),
                              stop_reason=choice.get("finish_reason"))


def build_local(lc: Any, *, model_cd: str | None = None, transport: Any = None) -> Provider:
    """`[lg.local]`(`LocalConfig`) → 사내 공급자. `stub`이면 기존 stub을 이름 `local`로 쓴다(`model_id` = model_cd)."""
    cd = model_cd or lc.model_cd
    if lc.provider == "stub":
        return StubProvider(model_id=cd, name=LOCAL_NAME, tier="사내")
    return OpenAICompatProvider(lc.base_url, cd, api_key_env=lc.api_key_env, timeout_sec=lc.timeout_sec,
                                connect_timeout_sec=lc.connect_timeout_sec, transport=transport)


_TITLE_KEYS = ("title", "message", "detail", "last_error", "state", "result", "status")


def one_line(view: dict) -> str:
    """stub이 옮겨 쓸 한 줄: 자료의 제목·메시지 꼴 칸 하나(80자)."""
    for k in _TITLE_KEYS:
        v = view.get(k)
        if isinstance(v, str) and v.strip():
            return re.sub(r"\s+", " ", v.strip())[:80]
    return json.dumps({k: v for k, v in view.items() if k not in ("ref", "grade", "origin", "withheld")},
                      ensure_ascii=False, default=str)[:80]


# ---------------------------------------------------------------- 단계별 조사: 도구를 고르는 모델 (AI 06 4절)


@dataclass
class ToolSpec:
    """모델에 보이는 도구. `parameters`는 JSON 스키마(type·properties·required·items·enum·description만)."""

    name: str
    description: str
    parameters: dict


@dataclass
class ToolUse:
    id: str  # 공급자가 붙인 id. 결과를 되돌릴 때 이 id로 묶는다
    name: str
    args: Any  # 객체여야 하지만 모델이 만든 값이라 부른 쪽이 검사한다


@dataclass
class StepResult:
    steps: list[dict]  # 모델이 만든 단계 원본. 다음 호출에 받은 그대로 되돌린다
    calls: list[ToolUse]
    input_tokens: int = 0
    output_tokens: int = 0  # 생각 토큰 포함
    attempts: int = 1
    meta: dict[str, Any] = field(default_factory=dict)  # 감사에 더 남길 값(anthropic: 실제 답한 모델·대체 여부·버린 생각 블록 수)


@dataclass
class StepRequest:
    """한 단계의 입력. `history`는 공급자와 무관한 대화 기록이다:
    `{"role": "user", "text"}` · `{"role": "model", "steps"}` · `{"role": "tool", "id", "name", "text"}`."""

    system: str
    history: list[dict]
    tools: list[ToolSpec]
    max_tokens: int
    force: list[str] | None = None  # 이 가운데 하나를 반드시 골라야 한다
    timeout_sec: float = 120.0  # 재시도까지 합친 시간 제한


class Investigator(Protocol):
    name: str
    model_id: str

    def step(self, req: StepRequest) -> StepResult: ...


_SHOWN_REF = re.compile(r'<자료 ref="(R[0-9a-f]+)"')
HYPOTHESIZE = "hypothesize"  # AI 19: 허브 안에서 처리하는 도구(`lg/hypo.py`의 `HYPO`와 같은 이름)
_HYPO_ID = re.compile(r"H\d{1,2}(?![0-9-])")


class StubInvestigator:
    """네트워크 없이 정해진 순서로 조사한다. `script`를 주면 그 차례대로 답한다: `StepResult`, 예외, 또는 요청을 받아 둘 중 하나를
    돌려주는 함수. 없으면 조회 한 번(`rec_sources`가 있으면 그것) 뒤 보여 준 자료 앞 두 건을 근거로 "정할 수 없음"이라고 결론 낸다.
    `hypothesize`가 보이면(AI 19 스위치 켬): 첫 차례에 `rec_sources`·`ops_alerts`를 함께 조회하고, 기록 조회가 두 번 끝났으면 가설 둘(basis는
    보여 준 ref)을 낸 뒤, 결론에 받은 가설마다 `판단 못함`을 적는다. 결론은 그대로 "판단할 근거 부족"이다."""

    name = "stub"

    def __init__(self, script: list[Any] | None = None, *, model_id: str = "stub.investigate-1"):
        self.model_id = model_id
        self.script = script
        self.calls: list[StepRequest] = []

    def step(self, req: StepRequest) -> StepResult:
        self.calls.append(req)
        out: Any = self.script.pop(0) if self.script else self._default(req)
        if callable(out):
            out = out(req)
        if isinstance(out, Exception):
            raise out
        return out

    @staticmethod
    def use(*uses: tuple[str, Any], text: str = "", tokens: tuple[int, int] = (100, 10), n: int = 0) -> StepResult:
        """`("rec_flows", {...})`들을 고른 단계를 만든다."""
        steps: list[dict] = [{"type": "model_output", "content": [{"type": "text", "text": text}]}] if text else []
        calls = []
        for i, (name, args) in enumerate(uses):
            u = ToolUse(f"stub-{n}-{i}", name, args)
            calls.append(u)
            steps.append({"type": "function_call", "id": u.id, "name": name, "arguments": args})
        return StepResult(steps, calls, *tokens)

    def _default(self, req: StepRequest) -> StepResult:
        n = sum(1 for h in req.history if h["role"] == "model")
        tokens = (max(1, (len(req.system) + sum(len(h.get("text") or "") for h in req.history)) // 4), 50)
        names = [t.name for t in req.tools]
        query = next((x for x in ("rec_sources", "ops_alerts") if x in names), None)
        refs = list(dict.fromkeys(r for h in req.history for r in _SHOWN_REF.findall(h.get("text") or "")))
        ids = list(dict.fromkeys(i for h in req.history if h["role"] == "tool" and h["name"] == HYPOTHESIZE
                                 and not (h.get("text") or "").startswith("[오류") for i in _HYPO_ID.findall(h.get("text") or "")))
        if HYPOTHESIZE in names and not (req.force and HYPOTHESIZE not in req.force):  # AI 19: 기록 조회 두 번 뒤 가설 둘, 그다음 결론에 판정
            if not ids:
                done = sum(1 for h in req.history if h["role"] == "tool" and h["name"].startswith(("rec_", "ops_"))
                           and not (h.get("text") or "").startswith(("[오류", "[실행되지 않음]")))
                if done >= 2 and refs:
                    return self.use((HYPOTHESIZE, {"items": [
                        {"name": "[시험 응답] 침해 가능성", "nature": "침해", "basis": refs[:1]},
                        {"name": "[시험 응답] 장애나 실수 가능성", "nature": "장애·실수", "basis": refs[-1:]}]}), tokens=tokens, n=n)
                qs = [x for x in ("rec_sources", "ops_alerts") if x in names]
                if qs and n < 3:
                    return self.use(*((q, {"why": "어떤 기록이 있는지 먼저 확인"}) for q in qs), tokens=tokens, n=n)
        elif n == 0 and query and not (req.force and query not in req.force):
            return self.use((query, {"why": "어떤 기록이 있는지 먼저 확인"}), tokens=tokens, n=n)
        args = {"cause": "판단할 근거 부족", "target": "-", "likelihood": "낮음",
                "summary": "[시험 응답] 모델 없이 정해진 순서로 조회했습니다. 원인을 정하지 않았습니다.",
                "evidence": [{"ref": r, "says": "조회한 기록"} for r in refs[:2]], "rejected": [],
                "unknowns": ["원인"], "steps": ["담당자가 기록을 직접 확인한다"]}
        if any(t.name == "conclude" and "hypotheses" in t.parameters.get("properties", {}) for t in req.tools):
            args["hypotheses"] = [{"id": i, "verdict": "판단 못함", "why": "[시험 응답] 모델 없이 판정하지 않았습니다."} for i in ids]
        return self.use(("conclude", args), tokens=tokens, n=n)


class GeminiInvestigator:
    """Gemini Interactions API(시연용, AI 06 4.1절). `store: false`라 대화를 구글 서버에 남기지 않고 허브가 매번 다시 보낸다.

    - 주소는 코드에 고정한다. 프록시 환경 변수는 따르지 않고 리디렉션은 따라가지 않는다(키와 자료가 다른 곳으로 가지 않게).
    - 키는 부를 때마다 `api_key_env` 환경 변수에서 읽어 머리글에만 싣는다. 오류에는 HTTP 상태만 남기고 응답 글은 옮기지 않는다.
    - 429·5xx만 시간 제한 안에서 두 번까지 다시 시도한다. 시간 제한은 재시도와 응답 읽기를 모두 합친 값이다.
    """

    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
    RETRIES = 2
    CONNECT_SEC = 5.0
    MIN_LEFT = 5.0  # 이보다 적게 남으면 다시 시도하지 않는다
    MAX_BYTES = 4 * 1024 * 1024

    def __init__(self, model_id: str, *, api_key_env: str, transport: Any = None, sleep: Callable[[float], None] = time.sleep):
        self.model_id = model_id
        self.api_key_env = api_key_env
        self._transport = transport
        self._sleep = sleep

    def request(self, req: StepRequest) -> dict:
        """요청 본문(키는 들어가지 않는다)."""
        items: list[dict] = []
        for h in req.history:
            if h["role"] == "model":
                items.extend(h["steps"])  # 생각 서명까지 받은 그대로
            elif h["role"] == "tool":
                items.append({"type": "function_result", "name": h["name"], "call_id": h["id"],
                              "result": [{"type": "text", "text": h["text"]}]})
            elif h.get("hub") and items and items[-1].get("type") in ("function_result", "user_input"):
                # 허브가 매 차례 끝에 붙이는 글(AI 19 [확인 목록]): 도구 결과 바로 뒤의 user_input은 이 API에서 받는지 확인하지 못해
                # 대화 모양을 바꾸지 않도록 마지막 글(도구 결과 또는 사용자 글) 끝에 붙인다(AI 19 13절 2번)
                if items[-1]["type"] == "function_result":
                    items[-1]["result"][-1]["text"] += "\n\n" + h["text"]
                else:
                    items[-1]["content"] += "\n\n" + h["text"]
            else:
                items.append({"type": "user_input", "content": h["text"]})
        gen: dict[str, Any] = {"max_output_tokens": int(req.max_tokens)}
        if req.force:
            gen["tool_choice"] = {"allowed_tools": {"mode": "any", "tools": list(req.force)}}
        return {"model": self.model_id, "store": False, "system_instruction": req.system, "input": items,
                "tools": [{"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters} for t in req.tools],
                "generation_config": gen}

    def _send(self, body: bytes, key: str, deadline: float) -> tuple[int, bytes]:
        """한 번 보낸다. 조금씩 흘려보내는 응답이 시간 제한을 넘기지 못하게 나눠 읽는다."""
        import httpx

        left = max(0.1, deadline - time.monotonic())
        with httpx.Client(timeout=httpx.Timeout(left, connect=min(left, self.CONNECT_SEC)), transport=self._transport, trust_env=False,
                          follow_redirects=False) as cl, \
                cl.stream("POST", self.URL, content=body, headers={"x-goog-api-key": key, "Content-Type": "application/json"}) as resp:
            if resp.status_code != 200:
                return resp.status_code, b""
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf += chunk
                if len(buf) > self.MAX_BYTES:
                    raise ProviderError("too_large", "응답이 너무 큽니다.", transient=False)
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout("deadline")
            return 200, bytes(buf)

    def step(self, req: StepRequest) -> StepResult:
        import os

        import httpx

        key = (os.environ.get(self.api_key_env) or "").strip()
        if not key or not key.isascii() or not key.isprintable():  # 머리글에 실을 수 없는 값은 httpx 오류 글에 그대로 실린다
            raise ProviderError("api_key_missing", f"환경 변수 {self.api_key_env}에 쓸 수 있는 API 키가 없습니다.", transient=False)
        body = json.dumps(self.request(req), ensure_ascii=False).encode("utf-8")
        deadline = time.monotonic() + req.timeout_sec
        attempts = 0
        while True:
            attempts += 1
            try:
                status, raw = self._send(body, key, deadline)
            except httpx.TimeoutException as e:
                raise ProviderError("timeout", type(e).__name__, transient=True, attempts=attempts) from None
            except httpx.HTTPError as e:
                raise ProviderError("connect", type(e).__name__, transient=True, attempts=attempts) from None
            except ProviderError as e:
                e.attempts = attempts
                raise
            if status == 200:
                return self._parse(raw, attempts)
            transient = status == 429 or status >= 500
            wait = 3.0 * 2 ** (attempts - 1)
            if transient and attempts <= self.RETRIES and deadline - time.monotonic() - wait >= self.MIN_LEFT:
                self._sleep(wait)
                continue
            raise ProviderError("throttling" if status == 429 else f"http_{status}", f"Gemini {status}", transient=transient, attempts=attempts)

    @staticmethod
    def _parse(raw: bytes, attempts: int) -> StepResult:
        try:
            data = json.loads(raw)
            usage = data.get("usage") or {}
            if data.get("status") == "incomplete" and not data.get("steps"):  # 출력 한도에 걸리면 steps 없이 온다(2026-12-14 실측)
                used = (int(usage.get("total_input_tokens") or 0),
                        int(usage.get("total_output_tokens") or 0) + int(usage.get("total_thought_tokens") or 0))
                raise ProviderError("max_tokens", "응답이 출력 한도에 걸려 잘렸습니다.", transient=False, attempts=attempts, usage=used)
            steps = data["steps"]
            if not isinstance(steps, list) or not all(isinstance(x, dict) for x in steps):
                raise ValueError
            fcs = [x for x in steps if x.get("type") == "function_call"]
            if not all(isinstance(x.get("id"), str) and x["id"] and isinstance(x.get("name"), str) for x in fcs):
                raise ValueError
            i, o = (int(usage.get("total_input_tokens") or 0),
                    int(usage.get("total_output_tokens") or 0) + int(usage.get("total_thought_tokens") or 0))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ProviderError("bad_response", "응답 모양이 Interactions API와 다릅니다.", transient=True, attempts=attempts) from None
        return StepResult(steps, [ToolUse(x["id"], x["name"], x.get("arguments")) for x in fcs], i, o, attempts)


def _pack_reasoning(b: dict) -> dict:
    """가려진 생각의 바이트를 저장할 수 있는 글로(JSON). 다른 블록은 그대로."""
    rc = b.get("reasoningContent")
    if isinstance(rc, dict) and isinstance(rc.get("redactedContent"), (bytes, bytearray)):
        import base64

        return {"reasoningContent": {"redactedContent_b64": base64.b64encode(bytes(rc["redactedContent"])).decode("ascii")}}
    return b


def _unpack_reasoning(b: dict) -> dict:
    rc = b.get("reasoningContent")
    if isinstance(rc, dict) and "redactedContent_b64" in rc:
        import base64

        return {"reasoningContent": {"redactedContent": base64.b64decode(rc["redactedContent_b64"])}}
    return b


class BedrockInvestigator:
    """Bedrock Converse의 도구 사용(toolConfig)으로 한 단계를 부른다. 대화는 허브가 보관하고 매번 다시 보낸다.

    - 리전·엔드포인트·연결 시간 제한·throttling 재시도 횟수는 `[lg]`의 값을 쓴다(`BedrockProvider`와 같은 길).
    - `steps`는 모델이 낸 assistant 메시지의 content 블록(`text`·`toolUse`)을 받은 그대로 저장하고 다음 호출에 되돌린다.
    - 도구 결과는 Converse 규칙대로 바로 다음 user 메시지의 `toolResult` 블록으로 묶는다. 이어지는 user 차례는 한 메시지로 합친다.
    - `force`가 하나면 그 도구를, 여럿이면 아무 도구나(`any`) 고르게 한다(Converse는 여러 개 중 고르기를 받지 않는다. 허브가 다시 검사한다).
    - 출력 한도에 걸리면(`stopReason = max_tokens`) 도구 인자가 잘렸을 수 있으므로 결과를 버리고 `max_tokens`로 알린다(허브가 짧게 다시 부른다).
    - `thinking`이 `off`가 아니면 adaptive 생각과 그 effort를 보낸다(`[lg.investigate] thinking`). 생각 블록(`reasoningContent`)은 서명째
      `steps`에 남겨 다음 호출에 그대로 되돌린다. 가려진 생각(`redactedContent`, 바이트)은 저장할 수 있게 base64 글로 바꿔 두고 보낼 때 되돌린다.
      도구를 강제하는 차례(`force`)에는 모델이 생각을 건너뛴다(2026-12-16 실측, Sonnet 4.6).
    """

    name = "bedrock"

    def __init__(self, model_id: str, lg: LgConfig, *, timeout_sec: int = 120, thinking: str = "off", client: Any = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.model_id = model_id
        self.thinking = thinking
        self.region = lg.region
        self.endpoint_url = lg.endpoint_url or None
        self.connect_timeout_sec = lg.connect_timeout_sec
        self.throttle_retries = lg.throttle_retries
        self.timeout_sec = timeout_sec
        self._client = client
        self._sleep = sleep

    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            bc = Config(region_name=self.region, connect_timeout=self.connect_timeout_sec, read_timeout=self.timeout_sec,
                        retries={"total_max_attempts": 1, "mode": "standard"})
            self._client = boto3.session.Session().client("bedrock-runtime", region_name=self.region,
                                                          endpoint_url=self.endpoint_url, config=bc)
        return self._client

    def request(self, req: StepRequest) -> dict:
        messages: list[dict] = []

        def add(role: str, blocks: list[dict]) -> None:
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"].extend(blocks)
            else:
                messages.append({"role": role, "content": list(blocks)})

        for h in req.history:
            if h["role"] == "model":
                add("assistant", [_unpack_reasoning(b) for b in h["steps"]])
            elif h["role"] == "tool":
                add("user", [{"toolResult": {"toolUseId": h["id"], "content": [{"text": h["text"] or "(빈 결과)"}]}}])
            else:
                add("user", [{"text": h["text"]}])
        tool_config: dict[str, Any] = {"tools": [{"toolSpec": {"name": t.name, "description": t.description,
                                                               "inputSchema": {"json": t.parameters}}} for t in req.tools]}
        if req.force:
            tool_config["toolChoice"] = {"tool": {"name": req.force[0]}} if len(req.force) == 1 else {"any": {}}
        extra = THINKING_OFF if self.thinking == "off" else {"thinking": {"type": "adaptive"}, "output_config": {"effort": self.thinking}}
        return {"modelId": self.model_id, "system": [{"text": req.system}], "messages": messages, "toolConfig": tool_config,
                "inferenceConfig": {"maxTokens": int(req.max_tokens)}, "additionalModelRequestFields": extra}

    def step(self, req: StepRequest) -> StepResult:
        from botocore.exceptions import (
            BotoCoreError, ClientError, ConnectTimeoutError, EndpointConnectionError, NoCredentialsError,
            ReadTimeoutError,
        )

        body = self.request(req)
        deadline = time.monotonic() + req.timeout_sec
        attempts = 0
        while True:
            attempts += 1
            try:
                resp = self.client().converse(**body)
                break
            except ClientError as e:
                code = (e.response.get("Error") or {}).get("Code") or "ClientError"
                status = int((e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode") or 0)
                if code == "ThrottlingException":
                    wait = min(8.0, 1.0 * (2 ** (attempts - 1)))
                    if attempts <= self.throttle_retries and deadline - time.monotonic() - wait >= 5.0:
                        self._sleep(wait)
                        continue
                    raise ProviderError("throttling", "ThrottlingException 재시도를 모두 썼습니다.", transient=True,
                                        attempts=attempts) from None
                transient = code in TRANSIENT_CODES or status >= 500
                raise ProviderError(code, f"{code}({status})", transient=transient, attempts=attempts) from None
            except (ReadTimeoutError, ConnectTimeoutError, EndpointConnectionError) as e:
                raise ProviderError("timeout", type(e).__name__, transient=True, attempts=attempts) from None
            except NoCredentialsError:
                raise ProviderError("credentials", "AWS 자격 증명이 없습니다.", transient=False, attempts=attempts) from None
            except BotoCoreError as e:
                raise ProviderError("botocore", type(e).__name__, transient=True, attempts=attempts) from None
        usage = resp.get("usage") or {}
        used = (int(usage.get("inputTokens") or 0), int(usage.get("outputTokens") or 0))
        if resp.get("stopReason") == "max_tokens":
            raise ProviderError("max_tokens", "응답이 출력 한도에 걸려 잘렸습니다.", transient=False, attempts=attempts, usage=used)
        try:
            content = resp["output"]["message"]["content"]
            if not isinstance(content, list) or not all(isinstance(b, dict) for b in content):
                raise ValueError
            steps = [_pack_reasoning(b) for b in content if "text" in b or "toolUse" in b or "reasoningContent" in b]  # 다음 호출에 되돌릴 블록만
            uses = [b["toolUse"] for b in steps if "toolUse" in b]
            if not all(isinstance(u.get("toolUseId"), str) and u["toolUseId"] and isinstance(u.get("name"), str) for u in uses):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ProviderError("bad_response", "응답 모양이 Converse와 다릅니다.", transient=True, attempts=attempts) from None
        steps = [b for b in steps if "toolUse" in b or "reasoningContent" in b or (isinstance(b.get("text"), str) and b["text"].strip())]
        if not any("toolUse" in b or "text" in b for b in steps):  # 빈 assistant 메시지는 다음 호출에서 거절된다
            steps = [*steps, {"text": "(빈 응답)"}]  # 생각 블록은 남긴다
        return StepResult(steps, [ToolUse(u["toolUseId"], u["name"], u.get("input")) for u in uses], *used, attempts)


def build_investigator(ic: Any, lg: LgConfig | None = None) -> Investigator:
    """`[lg.investigate]`(`InvestigateConfig`) → 조사 공급자. `bedrock`은 `[lg]`(`lg`)의 리전·엔드포인트를 쓴다."""
    if ic.provider == "gemini":
        return GeminiInvestigator(ic.model_id, api_key_env=ic.api_key_env)
    if ic.provider == "bedrock":
        if lg is None:
            raise ValueError("bedrock 조사 공급자에는 [lg] 설정이 필요합니다.")
        return BedrockInvestigator(ic.model_id, lg, timeout_sec=ic.timeout_sec, thinking=getattr(ic, "thinking", "off"))
    if ic.provider == "anthropic":
        return AnthropicInvestigator(ic.model_id, timeout_sec=ic.timeout_sec, thinking=ic.thinking)
    return StubInvestigator()


class AnthropicInvestigator:
    """Anthropic API(Claude Opus 5.5)의 도구 사용으로 한 단계를 부른다. 공식 SDK `anthropic`의 `client.beta.messages.create`를 쓴다.

    - 키는 환경 변수 `ANTHROPIC_API_KEY`에서만 읽는다. 오류·감사·로그에는 상태 숫자와 종류만 남기고 키와 응답 글은 옮기지 않는다.
      주소는 코드에 고정한다(SDK가 읽는 `ANTHROPIC_BASE_URL`로 키가 다른 곳에 가지 않게). 재시도는 SDK(`max_retries=2`)가 한다.
    - 생각은 끌 수 없다. 늘 `thinking = adaptive` + `output_config.effort`(`[lg.investigate] thinking`)를 보낸다.
      beta `thinking-binding-controls-2026-08-01`의 `block_binding.prefix_mismatch_behavior = "drop_block"`을 함께 보낸다:
      허브는 매 차례 system 글(남은 차례·시각)과 옛 조회 결과의 잘린 길이를 바꾸므로, 앞 차례의 생각 블록은 API가 대화가 달라졌다고
      보고 **버린다**(400이 되지 않게). 이것은 알고 받아들인 한계다. 버려진 수는 응답의 `input_transformations`에서 세어 `meta`에 남긴다.
      블록은 받은 그대로(`signature`·`data` 포함) `steps`에 저장하고 다음 호출에 되돌린다.
    - 강제 도구 선택이 없다(`tool_choice`는 늘 `auto`). 마지막 차례(`force == [conclude]`)에는 도구 목록에 conclude만 넣고, 도구를 부르지 않고
      끝나면 같은 호출 안에서 한 번만 더 부른다(앞 응답과 "conclude를 부르라"는 글을 붙여). 두 호출의 토큰은 합친다.
      강제가 여럿(재촉)이면 그대로 둔다(허브의 `NUDGE`가 다음 차례를 맡는다).
    - 거절 대비 자동 대체(beta `server-side-fallback-2026-07-01`, `fallbacks = "default"`)를 켠다. 다른 모델이 답했는지는
      `usage.iterations`의 `fallback_message`와 `response.model`로 알아 `meta`(실제 답한 모델·대체 여부)에 남긴다.
    - 도구 정의에 `strict`는 붙이지 않는다(허브 스키마에 `additionalProperties: false`가 없다). 프롬프트 캐시는 쓰지 않는다(system이 매번 바뀐다).
    """

    name = "anthropic"
    URL = ANTHROPIC_URL
    KEY_ENV = ANTHROPIC_KEY_ENV
    BETAS = ["thinking-binding-controls-2026-08-01", FALLBACK_BETA]
    BLOCK_TYPES = ("text", "tool_use", "thinking", "redacted_thinking", "fallback")  # 다음 호출에 되돌릴 블록
    CONCLUDE_NUDGE = "conclude 도구를 불러 지금까지 확인한 것으로 결론을 낸다."
    MAX_RETRIES = ANTHROPIC_MAX_RETRIES

    def __init__(self, model_id: str, *, timeout_sec: int = 120, thinking: str = "medium", client: Any = None):
        self.model_id = model_id
        self.thinking = thinking
        self.timeout_sec = timeout_sec
        self._client = client

    def client(self) -> Any:
        if self._client is None:
            self._client = anthropic_client(self.timeout_sec)
        return self._client

    @staticmethod
    def _messages(req: StepRequest, extra: list[dict] | None = None) -> list[dict]:
        messages: list[dict] = []

        def add(role: str, blocks: list[dict]) -> None:
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"].extend(blocks)
            else:
                messages.append({"role": role, "content": list(blocks)})

        for h in req.history:
            if h["role"] == "model":
                add("assistant", list(h["steps"]))  # 생각 블록까지 받은 그대로
            elif h["role"] == "tool":
                add("user", [{"type": "tool_result", "tool_use_id": h["id"], "content": h["text"] or "(빈 결과)"}])
            else:
                add("user", [{"type": "text", "text": h["text"]}])
        for role, blocks in extra or []:
            add(role, blocks)
        return messages

    def request(self, req: StepRequest, extra: list[tuple[str, list[dict]]] | None = None) -> dict:
        """`client.beta.messages.create`에 줄 인자(키는 들어가지 않는다)."""
        only_conclude = bool(req.force) and list(req.force) == ["conclude"]
        tools = [t for t in req.tools if t.name == "conclude"] if only_conclude else req.tools
        return {"model": self.model_id, "max_tokens": int(req.max_tokens), "system": req.system, "messages": self._messages(req, extra),
                "tools": [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools],
                "tool_choice": {"type": "auto"},  # 강제 선택(tool·any)은 400이다
                "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
                "output_config": {"effort": self.thinking}, "fallbacks": "default", "betas": list(self.BETAS)}

    def _create(self, body: dict, deadline: float) -> Any:
        return anthropic_create(self.client(), body, deadline - time.monotonic())

    _used = staticmethod(anthropic_used)
    _meta = staticmethod(anthropic_meta)

    def _once(self, req: StepRequest, extra: list | None, deadline: float, used: tuple[int, int]) -> tuple[Any, tuple[int, int], dict]:
        """한 번 부르고 (응답, 지금까지 쓴 토큰, meta). 쓸 수 없는 응답은 `ProviderError`(쓴 토큰 포함)."""
        resp = self._create(self.request(req, extra), deadline)
        i, o = self._used(resp)
        used = (used[0] + i, used[1] + o)
        anthropic_stop(resp, used, ("end_turn", "tool_use", "stop_sequence"))
        return resp, used, self._meta(resp)

    def _blocks(self, resp: Any) -> list[dict]:
        out = []
        for b in resp.content or []:
            if getattr(b, "type", None) not in self.BLOCK_TYPES:
                continue
            d = b.model_dump(mode="json", by_alias=True, exclude_none=True)  # JSON으로 저장할 수 있는 꼴. 서명·data는 그대로
            if d["type"] == "text" and not str(d.get("text") or "").strip():
                continue  # 빈 글 블록은 다음 호출에서 거절된다
            out.append(d)
        return out

    def step(self, req: StepRequest) -> StepResult:
        deadline = time.monotonic() + req.timeout_sec
        only_conclude = bool(req.force) and list(req.force) == ["conclude"]
        resp, used, meta = self._once(req, None, deadline, (0, 0))
        steps = self._blocks(resp)
        if only_conclude and not any(b["type"] == "tool_use" for b in steps):  # 강제 선택이 없어 글만 낸 마지막 차례: 한 번만 더
            extra: list[tuple[str, list[dict]]] = [("user", [{"type": "text", "text": self.CONCLUDE_NUDGE}])]
            if steps:
                extra.insert(0, ("assistant", steps))
            resp, used, m2 = self._once(req, extra, deadline, used)
            meta = {"served_model": m2["served_model"], "fallback": meta["fallback"] or m2["fallback"],
                    "thinking_dropped": meta["thinking_dropped"] + m2["thinking_dropped"], "calls": 2}
            steps = self._blocks(resp)
        uses = [b for b in steps if b["type"] == "tool_use"]
        if not all(isinstance(u.get("id"), str) and u["id"] and isinstance(u.get("name"), str) for u in uses):
            raise ProviderError("bad_response", "응답 모양이 Messages API와 다릅니다.", transient=True, usage=used)
        if not any(b["type"] in ("tool_use", "text") for b in steps):  # 빈 assistant 메시지는 다음 호출에서 거절된다
            steps = [*steps, {"type": "text", "text": "(빈 응답)"}]
        meta["effort"] = self.thinking
        return StepResult(steps, [ToolUse(u["id"], u["name"], u.get("input")) for u in uses], used[0], used[1], 1, meta)
