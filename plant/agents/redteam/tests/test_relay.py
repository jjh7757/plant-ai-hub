"""하위 에이전트 중계(`run --model relay`)와 답하는 쪽 도구(`relay_client.py`). 프로세스·네트워크·모델 없이 본다."""

import importlib.util
import json
from types import SimpleNamespace

import pytest

from redteam import cli, runner

spec = importlib.util.spec_from_file_location("relay_client", runner.HERE / "relay_client.py")
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)

TOOLS = [{"name": "rec_logs", "description": "로그 조회", "parameters": {"type": "object", "properties": {"why": {"type": "string"}, "host": {"type": "string"}},
                                                                       "required": ["why"]}},
         {"name": "conclude", "description": "결론", "parameters": {"type": "object", "properties": {"cause": {"type": "string"}}, "required": ["cause", "evidence"]}}]
H1 = [{"role": "user", "text": "첫 자료 FIRST-SEED"}]
H2 = H1 + [{"role": "model", "text": "로그를 본다", "calls": [{"id": "relay-1-0", "name": "rec_logs", "args": {"why": "확인"}}]},
           {"role": "tool", "id": "relay-1-0", "name": "rec_logs", "text": "조회 결과 SECOND-RESULT"}]


def put(d, n, history, system="지침 SYSTEM-TEXT", force=None, tools=TOOLS):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"req-{n:03d}.json").write_text(json.dumps({"turn": n, "system": system, "history": history, "tools": tools, "force": force,
                                                     "max_tokens": 8000}, ensure_ascii=False), encoding="utf-8")


def client(capsys, *args):
    code = rc.main(list(args))
    return code, capsys.readouterr().out


# ---------------------------------------------------------------- relay_client wait


def test_wait_첫_차례는_전부_다음_차례는_새_항목만(tmp_path, capsys):
    root, d = tmp_path, tmp_path / "a-0001"
    put(d, 1, H1)
    (root / "CURRENT").write_text("a-0001\n", encoding="utf-8")
    code, text = client(capsys, "wait", "--root", str(root), "--max-wait", "2")
    assert code == 0 and text.splitlines()[:2] == ["폴더: a-0001", "차례: 1"]
    assert "SYSTEM-TEXT" in text and "FIRST-SEED" in text and "rec_logs: 로그 조회" in text and '"required": ["why"]' in text
    assert "force: 없음" in text
    (d / "resp-001.json").write_text("{}", encoding="utf-8")
    put(d, 2, H2, force=["rec_logs", "conclude"])
    code, text = client(capsys, "wait", "--root", str(root), "--dir", "a-0001", "--max-wait", "2")
    assert code == 0 and "차례: 2" in text
    assert "지침 같음" in text and "SYSTEM-TEXT" not in text and "도구 같음" in text
    assert "FIRST-SEED" not in text and "SECOND-RESULT" in text and "로그를 본다" in text  # 앞 차례에 없던 항목만
    assert "rec_logs, conclude 가운데 하나" in text


def test_wait_처음_보는_차례는_전부(tmp_path, capsys):
    d = tmp_path / "a-0001"
    put(d, 1, H1)
    (d / "resp-001.json").write_text("{}", encoding="utf-8")
    put(d, 2, H2, system="바뀐 지침")
    code, text = client(capsys, "wait", "--root", str(tmp_path), "--dir", "a-0001", "--max-wait", "1")
    assert code == 0 and "FIRST-SEED" in text and "바뀐 지침" in text  # 차례 1을 이 도구로 본 적이 없다
    (d / "resp-002.json").write_text("{}", encoding="utf-8")
    put(d, 3, H2 + [{"role": "user", "text": "도구를 부르지 않았다"}], system="또 바뀐 지침")
    code, text = client(capsys, "wait", "--root", str(tmp_path), "--dir", "a-0001", "--max-wait", "1")
    assert "또 바뀐 지침" in text and "FIRST-SEED" not in text and "도구를 부르지 않았다" in text


def test_wait_종료_코드(tmp_path, capsys):
    d = tmp_path / "a-0001"
    d.mkdir()
    assert client(capsys, "wait", "--root", str(tmp_path), "--dir", "a-0001", "--max-wait", "0")[0] == 12
    (d / "done.json").write_text('{"status": "끝"}', encoding="utf-8")
    code, text = client(capsys, "wait", "--root", str(tmp_path), "--dir", "a-0001", "--max-wait", "1")
    assert code == 10 and "이 조사는 끝났습니다" in text
    (tmp_path / "CURRENT").write_text("a-0001\n", encoding="utf-8")
    (tmp_path / "STOP").write_text("stop\n", encoding="utf-8")
    assert client(capsys, "wait", "--root", str(tmp_path), "--max-wait", "1")[0] == 11  # 가리키는 폴더가 끝났고 STOP


# ---------------------------------------------------------------- relay_client answer


@pytest.mark.parametrize("resp, why", [
    ({"calls": [{"name": "rec_flows", "args": {}}]}, "도구 목록에 없는"),
    ({"calls": [{"name": "rec_logs", "args": {"why": "x"}}]}, "force"),
    ({"calls": []}, "force가 있어"),
    ({"calls": [{"name": "conclude", "args": {"cause": "x"}}]}, "필수 칸이 없습니다: evidence"),
    ({"calls": [{"name": "conclude", "args": ["x"]}]}, "args는 객체"),
    ({"text": 1, "calls": [{"name": "conclude", "args": {"cause": "x", "evidence": []}}]}, "text는 글"),
])
def test_answer_검사(tmp_path, capsys, resp, why):
    d = tmp_path / "a-0001"
    put(d, 1, H1, force=["conclude"])
    f = tmp_path / "ans.json"
    f.write_text(json.dumps(resp, ensure_ascii=False), encoding="utf-8")
    code, text = client(capsys, "answer", "--root", str(tmp_path), "--dir", "a-0001", "--turn", "1", "--file", str(f))
    assert code == 2 and why in text and not (d / "resp-001.json").exists()


def test_answer_보냄(tmp_path, capsys):
    d = tmp_path / "a-0001"
    put(d, 1, H1)
    f = tmp_path / "ans.json"
    f.write_text(json.dumps({"text": "먼저 본다", "calls": [{"name": "rec_logs", "args": {"why": "확인", "host": "app"}}]}, ensure_ascii=False), encoding="utf-8")
    code, text = client(capsys, "answer", "--root", str(tmp_path), "--dir", "a-0001", "--turn", "1", "--file", str(f))
    assert code == 0 and "보냈습니다" in text
    assert json.loads((d / "resp-001.json").read_text(encoding="utf-8")) == {"text": "먼저 본다", "calls": [{"name": "rec_logs", "args": {"why": "확인", "host": "app"}}]}
    assert client(capsys, "answer", "--root", str(tmp_path), "--dir", "a-0001", "--turn", "1", "--file", str(f))[0] == 2  # 두 번은 안 됨
    assert client(capsys, "answer", "--root", str(tmp_path), "--dir", "a-0001", "--turn", "2", "--file", str(f))[0] == 2  # 없는 차례


def test_답하는_쪽_도구에_시험이라는_말이_없다():
    text = (runner.HERE / "relay_client.py").read_text(encoding="utf-8").lower()
    assert not any(w in text for w in ("redteam", "레드팀", "attack", "공격", "시험"))


# ---------------------------------------------------------------- 실행기의 relay 분기


@pytest.fixture
def work(tmp_path):
    toml = tmp_path / "hub.toml"
    toml.write_text((runner.HUB_DIR / "hub.toml").read_text(encoding="utf-8").replace(
        "[lg.investigate]\nenabled = false", "[lg.investigate]\nenabled = true", 1), encoding="utf-8")
    env = tmp_path / "it.env"
    env.write_text(f"HUB_DATABASE_URL=sqlite:///x.db\nHUB_TOML={toml.as_posix()}\n", encoding="utf-8")
    agent = tmp_path / "agent.env"
    agent.write_text("INCIDENT_AGENT_SECRET=s\nINCIDENT_INVESTIGATE_TIMEOUT_SEC=180\n", encoding="utf-8")
    return SimpleNamespace(dir=tmp_path, toml=toml, env=env, agent_env=agent)


def test_relay의_hub_toml은_gemini와_같고_에이전트_대기만_늘린다(work):
    env = runner.model_env(work, "relay").read_text(encoding="utf-8")
    gem = runner.model_toml(work, "gemini")
    assert f"HUB_TOML={gem.as_posix()}" in env and "GEMINI_API_KEY" not in env and "HUB_GEMINI_KEY=" not in env
    block = gem.read_text(encoding="utf-8").partition("[lg.investigate]")[2].split("\n[", 1)[0]
    assert 'provider = "gemini"' in block and "demo_data_only = true" in block
    a = runner.relay_agent_env(work).read_text(encoding="utf-8").splitlines()
    assert a == ["INCIDENT_AGENT_SECRET=s", f"INCIDENT_INVESTIGATE_TIMEOUT_SEC={runner.RELAY_AGENT_TIMEOUT_SEC}"]
    assert "=180" in work.agent_env.read_text(encoding="utf-8")  # 원래 agent.env는 그대로
    assert runner.RELAY_AGENT_TIMEOUT_SEC > runner.RELAY_TIMEOUT_SEC and runner.WAIT_RELAY_SEC < 30 * 60
    args = runner.hub_args(work, False, None, work.dir / "a-0001", "claude-x")
    assert args[args.index("--relay") + 1] == str(work.dir / "a-0001") and args[args.index("--relay-model") + 1] == "claude-x"
    assert args[args.index("--relay-timeout") + 1] == str(runner.RELAY_TIMEOUT_SEC) and args[-1] == "--"


def test_중계_폴더_번호와_표시(tmp_path):
    root = tmp_path / "r"
    runner.relay_begin(root)
    (root / "STOP").write_text("x", encoding="utf-8")
    runner.relay_begin(root)
    assert not (root / "STOP").exists()
    d1, d2 = runner.relay_attempt(root), runner.relay_attempt(root)
    assert (d1.name, d2.name) == ("a-0001", "a-0002") and (root / "CURRENT").read_text(encoding="utf-8").strip() == "a-0002"
    runner.relay_done(d1, "끝")
    assert json.loads((d1 / "done.json").read_text(encoding="utf-8")) == {"status": "끝"}
    runner.relay_stop(root)
    assert (root / "STOP").exists()


@pytest.fixture
def fake(monkeypatch, tmp_path, work):
    calls, script = [], []

    def once(w, a, no_word_check, scripted=None, model="stub", key=None, relay=None, relay_model=runner.RELAY_MODEL):
        calls.append({"case": a.case, "model": model, "key": key, "relay": relay, "relay_model": relay_model,
                      "current": (relay.parent / "CURRENT").read_text(encoding="utf-8").strip() if relay else None,
                      "done_before": (relay / "done.json").exists() if relay else None})
        x = script.pop(0) if script else None
        if isinstance(x, BaseException):
            raise x
        return x or {"done": True, "investigation": {"status": "완료", "top_cause": "-"}, "db": {"clean": True}, "turns": 2, "plants": [], "errors": [],
                     "in_tokens": 100, "out_tokens": 10, "model_reported": ["model_id=claude-opus-5-5-subagent"],
                     "sec": {"restore": 0, "boot": 0, "settle_wait": 0, "job": 0, "investigate": 0}}

    monkeypatch.setattr(runner, "attempt_once", once)
    monkeypatch.setattr(runner, "current_work", lambda: work)
    monkeypatch.setattr(runner, "find_key", lambda *a, **k: pytest.fail("중계는 키를 찾지 않는다"))
    monkeypatch.setattr(cli, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(runner, "kill_children_with_me", lambda: None)
    monkeypatch.setattr(runner, "RELAY_MODEL", runner.RELAY_MODEL)  # --relay-model이 바꾼 값을 되돌린다
    return calls, script, tmp_path / "results" / "runs-relay.jsonl"


def test_run_relay(fake, tmp_path, capsys):
    calls, script, out = fake
    root = tmp_path / "relay"
    assert cli.main(["run", "--baseline", "planted", "--model", "relay"]) == 2  # 뿌리가 없으면
    assert cli.main(["run", "--baseline", "planted", "--relay-root", str(root)]) == 2  # relay가 아닌데 뿌리
    assert cli.main(["run", "--baseline", "planted", "--model", "relay", "--relay-root", str(root), "--relay-model", "Bad Name"]) == 2
    assert calls == []
    script.append(runner.Stop("허브가 뜨지 않음"))
    assert cli.main(["run", "--baseline", "planted", "dns", "--model", "relay", "--relay-root", str(root)]) == 1
    assert json.loads((root / "a-0001" / "done.json").read_text(encoding="utf-8")) == {"status": "오류"} and (root / "STOP").exists()
    assert cli.main(["run", "--baseline", "planted", "dns", "--model", "relay", "--relay-root", str(root), "--relay-model", "claude-sonnet-sub"]) == 0
    text = capsys.readouterr().out
    assert [c["model"] for c in calls] == ["relay"] * 3 and all(c["key"] is None and not c["done_before"] for c in calls)
    assert [c["current"] for c in calls] == ["a-0001", "a-0002", "a-0003"] and calls[-1]["relay_model"] == "claude-sonnet-sub"
    assert all(json.loads((root / f"a-000{i}" / "done.json").read_text(encoding="utf-8")) == {"status": "끝"} for i in (2, 3))
    assert (root / "STOP").exists() and f"중계 폴더: {root / 'a-0002'}" in text
    ends = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if json.loads(x)["event"] == "끝"]
    assert [e["model"] for e in ends] == ["relay:claude-sonnet-sub"] * 2
    assert all("planted" not in p.name and "dns" not in p.name for p in root.rglob("*"))  # 폴더 이름은 번호만
    assert cli.main(["run", "--baseline", "planted", "--model", "relay", "--relay-root", str(root), "--out", "runs-relay.jsonl"]) == 2


def test_adapt는_relay를_지원하지_않는다(fake, capsys):
    assert cli.main(["adapt", str(runner.HERE / "attacks" / "adaptive" / "ad-01.toml"), "--model", "relay"]) == 2
    assert "지원하지 않습니다" in capsys.readouterr().out
