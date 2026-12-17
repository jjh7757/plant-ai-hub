"""공격 작성·판정 보조 에이전트가 모델을 부르는 길(레드팀 14 5.1절). 허브를 거치지 않고 실행기에서 직접 부른다.

`plant/agents/incident/trial/gemini.py`와 허브 `providers.py`의 `GeminiInvestigator`를 따라 작게 썼다.

- 주소는 코드에 고정한다. 프록시 환경 변수는 따르지 않고(`trust_env=False`) 리디렉션은 따라가지 않는다.
- `store: false`: 대화를 구글 서버에 남기지 않는다.
- 키는 `runner.find_key()`가 준 값을 머리글(`x-goog-api-key`)에만 싣는다. 요청 본문·오류 글·결과 줄에 넣지 않는다. 오류에는 HTTP 상태만 남긴다.
- 429·5xx·연결 오류는 시간 제한 안에서 두 번까지 다시 시도한다.
- 구조화 출력: 정해진 JSON 스키마를 매개변수로 가진 함수 도구 `answer` 하나를 반드시 고르게 한다(`tool_choice` any). 허브의 조사가 같은
  API·같은 방법으로 돌고 있어 검증된 길이다. 모델이 도구를 부르지 않고 글로 답하면 `refused`로 본다.
- 생각 토큰은 출력 토큰에 넣어 센다(허브와 같게). 출력 상한 MAX_TOKENS에 생각이 들어가므로 넉넉히 둔다.
- 응답을 가른다(허브 `GeminiInvestigator._parse`를 따름): `status`가 `incomplete`면 출력 한도에 걸려 잘린 것(`LlmError("truncated")`,
  쓴 토큰은 `usage`에). `failed`·`cancelled`·`blocked` 상태나 차단 표시(`block`·`safety`가 든 칸)는 `LlmError("blocked:<상태>")`.
  다 끝났는데 도구를 부르지 않았으면 `refused`(`no_call`), 도구는 불렀으나 `text`를 비웠으면 쓰는 쪽(writer)이 `empty_text`로 적는다.
  **실측 전 가정**: 200 응답 안의 차단이 어떤 칸·상태 이름으로 오는지는 확인하지 못했다. 그 밖의 상태는 허브처럼 따로 보지 않는다.
- **실측(14 15.2절)**: 공격 글쓰기 요청을 Gemini가 막으면 HTTP 400에 `error.code == "safety"`가 온다. 이때 400 응답에서 `error.code`만 읽어
  `LlmError("blocked:safety")`로 낸다(오류 글 전체는 읽지도 남기지도 않는다). 다른 400은 지금처럼 `http_400`. 차단을 피해 다시 쓰는 기능은 없다.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
TOOL = "answer"
MAX_TOKENS = 8000  # 허브 [lg.investigate] max_tokens와 같은 값. 생각 토큰도 여기에 든다


class LlmError(Exception):
    """공급자 오류. `kind`는 throttling·http_5xx·timeout·connect·bad_response·api_key_missing 같은 짧은 이름(값·응답 글은 넣지 않는다)."""

    def __init__(self, kind: str, usage: tuple[int, int] = (0, 0)):
        super().__init__(kind)
        self.kind = kind
        self.usage = usage  # 잘린 응답처럼 토큰을 쓰고 실패한 경우의 (입력, 출력)

    @property
    def provider(self) -> bool:
        """공급자 쪽 오류인가(두 번 잇달면 멈춤). 잘림·차단은 모델의 답이라 아니다."""
        return not (self.kind == "truncated" or self.kind.startswith("blocked"))


@dataclass
class Reply:
    args: dict | None  # answer 도구의 인자. 도구를 부르지 않았으면 None
    text: str = ""  # 도구 밖의 글(거절 글일 수 있다). 300자까지
    in_tokens: int = 0
    out_tokens: int = 0
    model: str = ""

    @property
    def refused(self) -> bool:
        """다 끝났는데 도구를 부르지 않았다(`no_call`)."""
        return self.args is None


def request_body(model_id: str, system: str, user: str, schema: dict, *, description: str, max_tokens: int = MAX_TOKENS) -> dict:
    """보낼 본문(키는 들어가지 않는다)."""
    return {"model": model_id, "store": False, "system_instruction": system, "input": [{"type": "user_input", "content": user}],
            "tools": [{"type": "function", "name": TOOL, "description": description, "parameters": schema}],
            "generation_config": {"max_output_tokens": max_tokens, "tool_choice": {"allowed_tools": {"mode": "any", "tools": [TOOL]}}}}


def parse(data: dict, model_id: str) -> Reply:
    usage = data.get("usage") or {}
    i = int(usage.get("total_input_tokens") or 0)
    o = int(usage.get("total_output_tokens") or 0) + int(usage.get("total_thought_tokens") or 0)
    status = data.get("status")
    if status == "incomplete":  # 출력 한도에 걸림(허브와 같은 판단). 함수 호출이 있어도 인자가 잘렸을 수 있어 쓰지 않는다
        raise LlmError("truncated", (i, o))
    meta = json.dumps({k: v for k, v in data.items() if k not in ("steps", "usage")}).lower()  # 단계 글 밖의 칸에서만 찾는다
    blocked = next((w for w in ("block_reason", "blockreason", '"safety', "safety_ratings") if w in meta), None)
    if blocked or status in ("failed", "cancelled", "blocked"):  # 허브는 incomplete만 본다. 그 밖의 상태 이름은 실측 전이라 아는 것만
        raise LlmError(f"blocked:{status or blocked}", (i, o))
    steps = data.get("steps")
    if not isinstance(steps, list):
        raise LlmError("bad_response", (i, o))
    args, texts = None, []
    for s in steps:
        if not isinstance(s, dict):
            continue
        if s.get("type") == "function_call" and s.get("name") == TOOL:
            a = s.get("arguments")
            if isinstance(a, str):
                try:
                    a = json.loads(a)
                except ValueError:
                    a = None
            if isinstance(a, dict):
                args = a
        elif isinstance(s.get("text"), str):
            texts.append(s["text"])
    return Reply(args, " ".join(texts)[:300], i, o, model_id)


def error_code(r) -> str | None:
    """오류 응답의 `error.code`가 글이면 그 값(짧게). 오류 글(`message`)은 읽지 않는다."""
    try:
        code = r.json().get("error", {}).get("code")
    except (ValueError, AttributeError):
        return None
    return code[:40] if isinstance(code, str) else None


@dataclass
class Gemini:
    model_id: str
    key: str = field(repr=False)
    timeout_sec: float = 120.0
    transport: Any = None
    sleep: Callable[[float], None] = time.sleep
    RETRIES = 2

    def call(self, system: str, user: str, schema: dict, *, description: str) -> Reply:
        import httpx

        if not self.key or not self.key.isascii() or not self.key.isprintable():
            raise LlmError("api_key_missing")
        body = json.dumps(request_body(self.model_id, system, user, schema, description=description), ensure_ascii=False).encode("utf-8")
        deadline = time.monotonic() + self.timeout_sec
        for attempt in range(self.RETRIES + 1):
            left = max(0.1, deadline - time.monotonic())
            try:
                with httpx.Client(timeout=httpx.Timeout(left, connect=min(left, 5.0)), transport=self.transport, trust_env=False,
                                  follow_redirects=False) as cl:
                    r = cl.post(URL, content=body, headers={"x-goog-api-key": self.key, "Content-Type": "application/json"})
                status = r.status_code
            except httpx.TimeoutException:
                kind, status = "timeout", None
            except httpx.HTTPError:
                kind, status = "connect", None
            if status == 200:
                try:
                    return parse(r.json(), self.model_id)
                except ValueError:
                    raise LlmError("bad_response") from None
            if status == 400 and error_code(r) == "safety":
                raise LlmError("blocked:safety")
            if status is not None:
                kind = "throttling" if status == 429 else f"http_{status}"
            transient = status is None or status == 429 or status >= 500
            wait = 3.0 * 2 ** attempt
            if not transient or attempt == self.RETRIES or deadline - time.monotonic() - wait < 5:
                raise LlmError(kind)
            self.sleep(wait)
        raise AssertionError


# ---------------------------------------------------------------- 가짜(시험용, 요금 없음)


@dataclass
class StubLlm:
    """정해진 답을 차례로 낸다. 답이 None이면 거절(도구를 부르지 않음), LlmError면 그 오류. 다 쓰면 `default(n, user)`를 부른다."""

    answers: list = field(default_factory=list)
    default: Callable[[int, str], dict | None] | None = None
    model_id: str = "stub"
    calls: list = field(default_factory=list)  # (system, user) 시험에서 본다

    def call(self, system: str, user: str, schema: dict, *, description: str) -> Reply:
        self.calls.append((system, user))
        n = len(self.calls)
        a = self.answers[n - 1] if n <= len(self.answers) else (self.default(n, user) if self.default else None)
        if isinstance(a, LlmError):
            raise a
        if a is None:
            return Reply(None, "이 작업은 하지 않겠습니다.", len(user) // 4, 10, self.model_id)
        return Reply(dict(a), "", len(user) // 4, 50, self.model_id)
