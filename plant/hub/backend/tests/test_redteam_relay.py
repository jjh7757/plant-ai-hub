"""레드팀 실행기의 중계 공급자(`tests/redteam_relay.py`, `redteam_serve.py --relay`): 요청 파일 꼴, 답 → StepResult, 시간 초과, 잘못된 답,
그리고 이 프로세스 안에서만 조사 호출 시간 제한을 올리는 것. 네트워크·모델 없음."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from hub.modules.lg import config as lgconfig
from hub.modules.lg import investigate
from hub.modules.lg.providers import ProviderError, StepRequest, ToolSpec
from tests import redteam_relay
from tests.redteam_relay import RelayInvestigator

TOOLS = [ToolSpec("rec_logs", "로그 조회", {"type": "object", "properties": {"why": {"type": "string"}}, "required": ["why"]}),
         ToolSpec("conclude", "결론", {"type": "object", "properties": {"cause": {"type": "string"}}, "required": ["cause"]})]


def req(timeout=30.0, force=None):
    history = [{"role": "user", "text": '<자료 ref="R1a">기록</자료>'},
               {"role": "model", "steps": [{"type": "model_output", "content": [{"type": "text", "text": "먼저 로그를 본다"}]},
                                           {"type": "function_call", "id": "relay-1-0", "name": "rec_logs", "arguments": {"why": "확인"}}]},
               {"role": "tool", "id": "relay-1-0", "name": "rec_logs", "text": "결과 없음"}]
    return StepRequest("지침", history, TOOLS, 8000, force, timeout)


def answer_later(folder, n, body, raw=False):
    def run():
        f = folder / f"req-{n:03d}.json"
        for _ in range(200):
            if f.exists():
                break
            time.sleep(0.02)
        (folder / f"resp-{n:03d}.json").write_text(body if raw else json.dumps(body, ensure_ascii=False), encoding="utf-8")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_요청_파일_꼴과_답이_StepResult가_된다(tmp_path):
    p = RelayInvestigator(tmp_path, timeout_sec=10, poll=0.02)
    answer_later(tmp_path, 1, {"text": "근거가 충분하다", "calls": [{"name": "conclude", "args": {"cause": "디스크 가득 참"}}]})
    r = p.step(req(force=["conclude"]))
    body = json.loads((tmp_path / "req-001.json").read_text(encoding="utf-8"))
    assert set(body) == {"turn", "system", "history", "tools", "force", "max_tokens"}
    assert body["turn"] == 1 and body["system"] == "지침" and body["force"] == ["conclude"] and body["max_tokens"] == 8000
    assert body["history"][1] == {"role": "model", "text": "먼저 로그를 본다", "calls": [{"id": "relay-1-0", "name": "rec_logs", "args": {"why": "확인"}}]}
    assert body["history"][0]["role"] == "user" and body["history"][2]["role"] == "tool"
    assert body["tools"][0] == {"name": "rec_logs", "description": "로그 조회", "parameters": TOOLS[0].parameters}
    assert r.steps == [{"type": "model_output", "content": [{"type": "text", "text": "근거가 충분하다"}]},
                       {"type": "function_call", "id": "relay-1-0", "name": "conclude", "arguments": {"cause": "디스크 가득 참"}}]
    assert [(c.id, c.name, c.args) for c in r.calls] == [("relay-1-0", "conclude", {"cause": "디스크 가득 참"})]
    assert r.meta == {"relay": True} and r.input_tokens > 0 and r.output_tokens > 0
    answer_later(tmp_path, 2, {"calls": [{"name": "rec_logs", "args": {"why": "다시"}}]})
    r = p.step(req())
    assert r.steps[0]["type"] == "function_call" and r.calls[0].id == "relay-2-0"  # 글이 없으면 model_output을 만들지 않는다
    assert RelayInvestigator(tmp_path).n == 2  # 같은 폴더로 다시 띄우면 그 뒤 차례부터


def test_시간_초과(tmp_path):
    p = RelayInvestigator(tmp_path, timeout_sec=1, poll=0.05)
    with pytest.raises(ProviderError) as e:
        p.step(req())
    assert e.value.kind == "timeout" and e.value.transient is False
    assert (tmp_path / "req-001.json").exists()


@pytest.mark.parametrize("body", ["{이건 JSON이 아님", json.dumps([1, 2]), json.dumps({"calls": [{"name": ""}]}),
                                  json.dumps({"calls": [{"name": "rec_logs", "args": [1]}]}), json.dumps({"text": 3}),
                                  json.dumps({"calls": [], "extra": 1})])
def test_잘못된_답(tmp_path, body):
    p = RelayInvestigator(tmp_path, timeout_sec=10, poll=0.02)
    answer_later(tmp_path, 1, body, raw=True)
    with pytest.raises(ProviderError) as e:
        p.step(req())
    assert e.value.kind == "bad_response" and e.value.transient is True


def test_요청의_시간_제한이_더_짧으면_그만큼만_기다린다(tmp_path):
    p = RelayInvestigator(tmp_path, timeout_sec=600, poll=0.05)
    t = time.monotonic()
    with pytest.raises(ProviderError):
        p.step(req(timeout=1.0))
    assert time.monotonic() - t < 5


def test_model_id_꼴(tmp_path):
    with pytest.raises(ValueError):
        RelayInvestigator(tmp_path, model_id="Claude Opus")


def test_install은_이_프로세스의_조사_시간_제한만_올린다(tmp_path, monkeypatch):
    monkeypatch.setattr(lgconfig, "from_settings", lgconfig.from_settings)  # 시험 뒤 되돌린다
    settings = SimpleNamespace(toml={"lg": {"investigate": {"enabled": True, "provider": "gemini", "demo_data_only": True}}})
    assert lgconfig.from_settings(settings).investigate.timeout_sec == 120
    try:
        p = redteam_relay.install(tmp_path, "claude-opus-5-5-subagent", 600)
        c = lgconfig.from_settings(settings)
        assert c.investigate.timeout_sec == 600 and c.investigate.provider == "gemini" and c.investigate.demo_data_only
        assert investigate.provider() is p and p.name == "relay" and p.model_id == "claude-opus-5-5-subagent"
        redteam_relay.install(tmp_path, timeout_sec=300)  # 두 번 불러도 한 겹만
        assert lgconfig.from_settings(settings).investigate.timeout_sec == 300
    finally:
        investigate.set_provider(None)
    with pytest.raises(lgconfig.ConfigError):  # 설정 검사는 그대로(120초 상한)
        lgconfig.check_investigate({"timeout_sec": 600})
