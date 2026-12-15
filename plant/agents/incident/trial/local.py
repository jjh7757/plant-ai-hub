"""사내 추론 서버(llama.cpp `llama-server`, OpenAI 호환)로 같은 시험을 한다. `Gemini`와 같은 꼴(`step`)이라 조사 반복·도구·채점이 그대로다.

주소는 이 PC(127.0.0.1)로 고정한다. 키는 `LOCAL_LLM_KEY` 환경 변수나 `LOCAL_LLM_KEY_FILE`이 가리키는 파일에서 읽는다.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
from gemini import ModelError, Usage

URL = "http://127.0.0.1:8600/v1/chat/completions"
MAX_TOKENS = 2048


def load_key() -> str:
    if key := os.environ.get("LOCAL_LLM_KEY"):
        return key
    if path := os.environ.get("LOCAL_LLM_KEY_FILE"):
        return Path(path).read_text(encoding="utf-8").strip()
    raise ModelError("LOCAL_LLM_KEY 또는 LOCAL_LLM_KEY_FILE이 없습니다.")


def to_messages(system: str, history: list[dict]) -> list[dict]:
    """Interactions API 꼴의 기록 → chat/completions 메시지. 이어진 도구 호출은 한 차례로 묶는다."""
    out: list[dict] = [{"role": "system", "content": system}]
    for h in history:
        kind = h["type"]
        if kind == "user_input":
            out.append({"role": "user", "content": h["content"]})
        elif kind == "function_result":
            out.append({"role": "tool", "tool_call_id": h["call_id"], "content": h["result"][0]["text"]})
        elif kind in ("thought", "text"):  # 생각은 도구를 쓰는 동안만 되돌려준다. 새 질문 뒤에 버리는 일은 모델의 대화 틀이 한다
            if out[-1]["role"] != "assistant":
                out.append({"role": "assistant", "content": ""})
            out[-1]["reasoning_content" if kind == "thought" else "content"] = h["text"]
        elif kind == "function_call":
            call = {"id": h["id"], "type": "function", "function": {"name": h["name"], "arguments": json.dumps(h["arguments"], ensure_ascii=False)}}
            if out[-1]["role"] == "assistant":
                out[-1].setdefault("tool_calls", []).append(call)
            else:
                out.append({"role": "assistant", "content": "", "tool_calls": [call]})
    return out


class Local:
    def __init__(self, model: str, *, key: str | None = None, transport: httpx.BaseTransport | None = None, think: bool = False):
        self.model, self._key, self.think = model, key or load_key(), think
        self._http = httpx.Client(timeout=1800, transport=transport, trust_env=False)
        self._n = 0

    def step(self, system: str, history: list[dict], tools: list[dict], usage: Usage, *, force: list[str] | None = None) -> list[dict]:
        use = [t for t in tools if not force or t["name"] in force]
        body = {"model": self.model, "messages": to_messages(system, history), "max_tokens": MAX_TOKENS * (3 if self.think else 1),
                "parallel_tool_calls": True, "chat_template_kwargs": {"thinking_mode": "think" if self.think else "no_think", "enable_thinking": self.think},
                "tools": [{"type": "function", "function": {k: t[k] for k in ("name", "description", "parameters")}} for t in use],
                "tool_choice": "required" if force else "auto"}
        t0 = time.monotonic()
        try:
            r = self._http.post(URL, json=body, headers={"Authorization": f"Bearer {self._key}"})
        except httpx.TransportError as e:
            raise ModelError(f"연결 실패: {type(e).__name__}") from None
        usage.calls += 1
        usage.sec += time.monotonic() - t0
        if r.status_code != 200:
            raise ModelError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        u = data.get("usage") or {}
        usage.input += int(u.get("prompt_tokens") or 0)
        usage.output += int(u.get("completion_tokens") or 0)
        msg = data["choices"][0]["message"]
        steps: list[dict] = [{"type": t, "text": msg[k]} for t, k in (("thought", "reasoning_content"), ("text", "content")) if msg.get(k)]
        for c in msg.get("tool_calls") or []:
            self._n += 1
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            steps.append({"type": "function_call", "id": c.get("id") or f"c{self._n}", "name": c["function"]["name"], "arguments": args if isinstance(args, dict) else {}})
        return steps
