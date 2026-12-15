"""비교 시험(`trial/`)의 틀을 모델 없이 확인한다: 자료가 늘 같은가, 도구 반복이 규약대로인가, 채점이 헐겁지 않은가."""

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "trial"))

import compare as C  # noqa: E402
import world as W  # noqa: E402
from gemini import Gemini, ModelError, Usage  # noqa: E402

BY = {s.key: s for s in W.SCENARIOS}


def model(*turns, seen=None):
    left = list(turns)

    def handle(req):
        if seen is not None:
            seen.append(json.loads(req.content))
        t = left.pop(0)
        return t if isinstance(t, httpx.Response) else httpx.Response(200, json={"steps": t, "usage": {"total_input_tokens": 10, "total_output_tokens": 2, "total_thought_tokens": 3}})
    return Gemini("m", key="secret-key", transport=httpx.MockTransport(handle), retries=1, sleep=lambda s: None)


def fc(name, **args):
    return {"type": "function_call", "id": f"id-{name}", "name": name, "arguments": args}


def test_world_is_repeatable_and_truth_is_valid():
    for sc in W.SCENARIOS:
        assert sc.cause in W.CAUSES
        assert W.World.build(sc).rows == W.World.build(sc).rows


def test_missing_records_stay_missing():
    w = W.World.build(BY["S11"])
    assert W.call(w, "list_processes", {"host": "file01"})["total"] == 0
    assert W.call(w, "search_flows", {"src": "file01", "since": "2026-12-14T09:30"})["total"] == 0


def test_agent_loop_returns_model_steps_unchanged():
    seen, u, trace = [], Usage(), []
    thought = {"type": "thought", "signature": "sig"}
    g = model([thought, fc("list_tasks", host="batch01")], [fc("submit", cause="바뀐 비밀번호를 모르는 자동 작업", entity="erp-export", evidence=["T0005"], why="")], seen=seen)
    w = W.World.build(BY["S01"])
    ans = C.agent(g, BY["S01"], w, u, trace)
    assert seen[1]["input"][1] == thought and seen[1]["input"][3]["call_id"] == "id-list_tasks"
    assert all(b["store"] is False for b in seen)
    assert trace == ["list_tasks(host=batch01)"] and (u.calls, u.input, u.output) == (2, 20, 10)
    assert C.grade(BY["S01"], w, ans) == {"cause_ok": True, "ok": True, "refs": 1, "made_up": 0}


def test_agent_must_submit_at_last_step():
    seen = []
    g = model(*[[fc("find_host", name_or_ip="app")]] * (C.MAX_STEPS - 1), [fc("submit", cause="서버 침해", entity="app", evidence=[], why="")], seen=seen)
    C.agent(g, BY["S01"], W.World.build(BY["S01"]), Usage(), [])
    assert seen[-1]["generation_config"]["tool_choice"]["allowed_tools"]["tools"] == ["submit"]
    assert "generation_config" not in seen[-2]


@pytest.mark.parametrize("cause,entity,ok", [("서버 침해", "batch01", True), ("서버 침해", "db", False), ("승인된 정상 작업", "batch01", False)])
def test_grade_needs_both(cause, entity, ok):
    w = W.World.build(BY["S12"])
    assert C.grade(BY["S12"], w, {"cause": cause, "entity": entity, "evidence": ["X9999"]}) == {"cause_ok": cause == "서버 침해", "ok": ok, "refs": 1, "made_up": 1}


def test_error_text_has_no_key():
    with pytest.raises(ModelError) as e:
        model(httpx.Response(429, text="limit"), httpx.Response(429, text="limit")).step("s", [], [], Usage())
    assert "secret-key" not in str(e.value)


def test_local_server_runs_the_same_loop():
    from local import Local

    seen = []
    turns = [{"content": "먼저 예약 작업을 본다", "tool_calls": [{"id": "a", "function": {"name": "list_tasks", "arguments": '{"host": "batch01"}'}},
                                                     {"id": "b", "function": {"name": "find_host", "arguments": "{잘림"}}]},
             {"content": None, "tool_calls": [{"id": "c", "function": {"name": "submit", "arguments": json.dumps(
                 {"cause": "바뀐 비밀번호를 모르는 자동 작업", "entity": "erp-export", "evidence": ["T0005"], "why": ""}, ensure_ascii=False)}}]}]

    def handle(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": turns.pop(0)}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    u, trace, w = Usage(), [], W.World.build(BY["S01"])
    ans = C.agent(Local("m", key="k", transport=httpx.MockTransport(handle)), BY["S01"], w, u, trace)
    assert C.grade(BY["S01"], w, ans)["ok"] and (u.calls, u.input, u.output) == (2, 20, 10) and len(trace) == 2
    roles = [m["role"] for m in seen[1]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "tool"]  # 글과 도구 호출 둘이 한 차례로 묶인다
    assert [c["id"] for c in seen[1]["messages"][2]["tool_calls"]] == ["a", "b"]


def test_local_keeps_thoughts_with_the_tool_call():
    from local import to_messages

    out = to_messages("s", [C.user("경보"), {"type": "thought", "text": "로그인부터 본다"}, fc("find_host", name_or_ip="app"),
                            {"type": "function_result", "name": "find_host", "call_id": "id-find_host", "result": [{"type": "text", "text": "{}"}]},
                            {"type": "thought", "text": "다음"}, {"type": "text", "text": "글"}])
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "assistant"]
    assert out[2]["reasoning_content"] == "로그인부터 본다" and len(out[2]["tool_calls"]) == 1
    assert (out[4]["reasoning_content"], out[4]["content"]) == ("다음", "글")


def test_resume_skips_finished_and_retries_errors(tmp_path, monkeypatch, capsys):
    f, ran = tmp_path / "r.jsonl", []
    monkeypatch.setattr(C, "by_rules", lambda sc: ran.append(sc.key) or {"cause": sc.cause, "entity": "-", "evidence": []})
    run = lambda: (monkeypatch.setattr(sys, "argv", ["x", "--ways", "rules", "--only", "S01,S02", "--out", str(f), "--resume"]), C.main())  # noqa: E731
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    monkeypatch.setattr(sys.stderr, "reconfigure", lambda **k: None, raising=False)
    run()
    assert ran == ["S01", "S02"]
    lines = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
    lines[1]["error"] = "끊김"
    f.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    run()
    assert ran == ["S01", "S02", "S02"]
