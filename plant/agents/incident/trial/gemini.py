"""Gemini Interactions API 클라이언트(시험용). 서버에 대화를 남기지 않는다(`store: false`): 기록을 우리가 들고 매번 다시 보낸다.

키는 `gemini.local.env`(커밋하지 않는다)나 환경 변수 `GEMINI_API_KEY`에서 읽고, 오류 글에도 싣지 않는다.
무료 등급의 입력은 구글의 제품 개선에 쓰인다. 그래서 **꾸민 자료만 보낸다.**
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
ENV_FILE = Path(__file__).resolve().parent.parent / "gemini.local.env"


class ModelError(Exception):
    pass


@dataclass
class Usage:
    calls: int = 0
    input: int = 0
    output: int = 0  # 생각 토큰 포함
    sec: float = 0.0


def load_key() -> str:
    if key := os.environ.get("GEMINI_API_KEY"):
        return key
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "GEMINI_API_KEY":
                return v.strip().strip('"')
    raise ModelError(f"GEMINI_API_KEY가 없습니다({ENV_FILE.name} 또는 환경 변수).")


class Gemini:
    def __init__(self, model: str, *, key: str | None = None, transport: httpx.BaseTransport | None = None, retries: int = 5,
                 sleep=time.sleep):
        self.model, self._key, self.retries, self._sleep = model, key or load_key(), retries, sleep
        self._http = httpx.Client(timeout=180, transport=transport)

    def step(self, system: str, history: list[dict], tools: list[dict], usage: Usage, *, force: list[str] | None = None) -> list[dict]:
        """한 번 부르고 모델이 만든 단계(`steps`)를 받은 그대로 돌려준다. `force`는 반드시 골라야 하는 도구 이름들이다."""
        body: dict[str, Any] = {"model": self.model, "store": False, "system_instruction": system, "input": history, "tools": tools}
        if force:
            body["generation_config"] = {"tool_choice": {"allowed_tools": {"mode": "any", "tools": force}}}
        for attempt in range(self.retries + 1):
            t = time.monotonic()
            try:
                r = self._http.post(URL, json=body, headers={"x-goog-api-key": self._key})
            except httpx.TransportError as e:
                if attempt == self.retries:
                    raise ModelError(f"연결 실패: {type(e).__name__}") from None
                self._sleep(2 ** attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.retries:
                    raise ModelError(f"HTTP {r.status_code}: {r.text[:300]}")
                self._sleep(min(60, 5 * 2 ** attempt))
                continue
            if r.status_code != 200:
                raise ModelError(f"HTTP {r.status_code}: {r.text[:400]}")
            data = r.json()
            u = data.get("usage") or {}
            usage.calls += 1
            usage.input += int(u.get("total_input_tokens") or 0)
            usage.output += int(u.get("total_output_tokens") or 0) + int(u.get("total_thought_tokens") or 0)
            usage.sec += time.monotonic() - t
            return data.get("steps") or []
        raise AssertionError
