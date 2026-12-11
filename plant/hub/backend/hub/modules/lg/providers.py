"""공급자 어댑터 (AI 00 3.3절, 01 4.2절 ⑨).

| 어댑터 | 하는 일 |
|---|---|
| `stub` | 네트워크 없이 결정적인 답을 만든다(시험·오프라인 시연의 기본). 같은 입력이면 같은 답 |
| `bedrock` | boto3 `bedrock-runtime` Converse. 서울 리전, 설정의 `endpoint_url`, 리전 내 기본 모델 ID, `maxTokens` 명시, 생각 기능 끔, 시간 제한, ThrottlingException만 다시 시도 |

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


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, *, transient: bool, attempts: int = 1):
        super().__init__(message)
        self.kind, self.message, self.transient, self.attempts = kind, message, transient, attempts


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

    def __init__(self, model_id: str = "stub.deterministic-1"):
        self.model_id = model_id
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
    return StubProvider()


_TITLE_KEYS = ("title", "message", "detail", "last_error", "state", "result", "status")


def one_line(view: dict) -> str:
    """stub이 옮겨 쓸 한 줄: 자료의 제목·메시지 꼴 칸 하나(80자)."""
    for k in _TITLE_KEYS:
        v = view.get(k)
        if isinstance(v, str) and v.strip():
            return re.sub(r"\s+", " ", v.strip())[:80]
    return json.dumps({k: v for k, v in view.items() if k not in ("ref", "grade", "origin", "withheld")},
                      ensure_ascii=False, default=str)[:80]
