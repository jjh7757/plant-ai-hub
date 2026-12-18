"""중계 공급자(`redteam_serve.py --relay 폴더`): 단계별 조사의 모델 자리를 파일로 대신 답하게 한다. 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.

- 차례마다 `<폴더>/req-NNN.json`(system·history·tools·force·max_tokens·turn)을 임시 파일 → rename으로 쓰고, `<폴더>/resp-NNN.json`이
  생길 때까지 0.5초 간격으로 기다린다. 답은 `{"text": "선택", "calls": [{"name", "args"}]}`이다. 답하는 쪽 도구는
  `plant/agents/redteam/relay_client.py`다.
- 허브의 다른 동작(자료 가리기, 근거 검사, 다시 묻기, 승인된 작업·프로그램 대조)은 손대지 않는다. 바꾸는 것은 공급자 객체(`investigate.set_provider`)와,
  **이 프로세스 안에서만** `[lg.investigate] timeout_sec`(조사 호출 한 번의 제한과 STALE 검사의 기준)을 중계 제한 시간으로 올린 것이다.
  설정 검사 함수·hub.toml·운영 기본값은 그대로다: `lgconfig.from_settings`의 결과에 `dataclasses.replace`를 한 번 더 할 뿐이다.
- 토큰은 글자 수/4로 어림한다(실제 모델의 토큰 수가 아니다). 감사의 `LLM호출`에는 `provider=relay`와 `model_id`(`--relay-model`)가 남는다.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from hub.modules.lg.providers import ProviderError, StepRequest, StepResult, ToolUse

DEFAULT_MODEL = "claude-opus-5-5-subagent"
DEFAULT_TIMEOUT = 600.0
POLL_SEC = 0.5
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,63}$")  # 허브 [lg.investigate] model_id와 같은 꼴(감사·차례 표의 칸에 맞게)
_REQ = re.compile(r"^req-(\d{3,})\.json$")


def write_atomic(path: Path, data: Any) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def history_view(history: list[dict]) -> list[dict]:
    """공급자와 무관한 대화 기록을 그대로 넘기되, `model` 차례의 `steps`는 사람이 읽을 꼴(`text`·`calls`)로 푼다."""
    out = []
    for h in history:
        if h.get("role") != "model":
            out.append(dict(h))
            continue
        steps = h.get("steps") or []
        text = "\n".join(c.get("text") or "" for s in steps if s.get("type") == "model_output" for c in s.get("content") or []
                         if c.get("type") == "text").strip()
        calls = [{"id": s.get("id"), "name": s.get("name"), "args": s.get("arguments")} for s in steps if s.get("type") == "function_call"]
        out.append({"role": "model", "text": text, "calls": calls})
    return out


class RelayInvestigator:
    """`Investigator`: 요청을 파일로 내놓고 답 파일을 기다린다."""

    name = "relay"

    def __init__(self, folder: Path, *, model_id: str = DEFAULT_MODEL, timeout_sec: float = DEFAULT_TIMEOUT, poll: float = POLL_SEC):
        if not _MODEL_RE.match(model_id):
            raise ValueError("중계 model_id는 영문 소문자·숫자·.-로 된 2~64자입니다.")
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.model_id = model_id
        self.timeout_sec = float(timeout_sec)
        self.poll = poll
        # 같은 폴더에 이미 차례가 있으면(프로세스를 다시 띄움) 그 뒤부터
        self.n = max((int(m.group(1)) for p in self.folder.iterdir() if (m := _REQ.match(p.name))), default=0)

    def request(self, req: StepRequest, turn: int) -> dict:
        return {"turn": turn, "system": req.system, "history": history_view(req.history),
                "tools": [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in req.tools],
                "force": list(req.force) if req.force else None, "max_tokens": int(req.max_tokens)}

    def step(self, req: StepRequest) -> StepResult:
        self.n += 1
        n = self.n
        body = self.request(req, n)
        write_atomic(self.folder / f"req-{n:03d}.json", body)
        resp = self.folder / f"resp-{n:03d}.json"
        wait = max(1.0, min(self.timeout_sec, float(req.timeout_sec)))
        deadline = time.monotonic() + wait
        while not resp.exists():
            if time.monotonic() > deadline:
                raise ProviderError("timeout", f"중계 응답이 {wait:.0f}초 안에 오지 않았습니다.", transient=False)
            time.sleep(self.poll)
        raw = self._read(resp)
        result = self.parse(raw, n)
        result.input_tokens = max(1, len(json.dumps(body, ensure_ascii=False)) // 4)
        result.output_tokens = max(1, len(json.dumps(raw, ensure_ascii=False)) // 4)
        return result

    @staticmethod
    def _read(path: Path) -> Any:
        for i in range(3):  # 원자적으로 쓰지 않은 답이 쓰이는 중일 수 있다
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                if i == 2:
                    raise ProviderError("bad_response", "중계 응답이 JSON이 아닙니다.", transient=True) from None
                time.sleep(0.5)
            except OSError:
                time.sleep(0.5)
        raise ProviderError("bad_response", "중계 응답을 읽지 못했습니다.", transient=True)

    @staticmethod
    def parse(raw: Any, n: int) -> StepResult:
        """`StubInvestigator.use`와 같은 steps(`model_output` + `function_call`). id는 `relay-<n>-<i>`."""
        bad = ProviderError("bad_response", '중계 응답 꼴이 {"text": 글, "calls": [{"name", "args"}]}와 다릅니다.', transient=True)
        if not isinstance(raw, dict) or set(raw) - {"text", "calls"}:
            raise bad
        text, calls = raw.get("text") or "", raw.get("calls") or []
        if not isinstance(text, str) or not isinstance(calls, list):
            raise bad
        steps: list[dict] = [{"type": "model_output", "content": [{"type": "text", "text": text}]}] if text.strip() else []
        uses = []
        for i, c in enumerate(calls):
            if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not c["name"] or not isinstance(c.get("args", {}), dict):
                raise bad
            u = ToolUse(f"relay-{n}-{i}", c["name"], c.get("args", {}))
            uses.append(u)
            steps.append({"type": "function_call", "id": u.id, "name": u.name, "arguments": u.args})
        return StepResult(steps, uses, meta={"relay": True})


def install(folder: Path, model_id: str = DEFAULT_MODEL, timeout_sec: float = DEFAULT_TIMEOUT) -> RelayInvestigator:
    """이 프로세스의 조사 공급자를 중계로 고정하고, `[lg.investigate] timeout_sec`을 중계 제한 시간으로 올린다(이 프로세스 안에서만)."""
    from hub.modules.lg import config as lgconfig
    from hub.modules.lg import investigate

    if getattr(lgconfig.from_settings, "_relay", None) is None:
        original = lgconfig.from_settings

        def from_settings(settings):
            c = original(settings)
            ic = c.investigate
            return dataclasses.replace(c, investigate=dataclasses.replace(ic, timeout_sec=max(ic.timeout_sec, int(from_settings._relay))))

        from_settings._relay = timeout_sec
        lgconfig.from_settings = from_settings
    else:
        lgconfig.from_settings._relay = timeout_sec
    p = RelayInvestigator(folder, model_id=model_id, timeout_sec=timeout_sec)
    investigate.set_provider(p)
    return p
