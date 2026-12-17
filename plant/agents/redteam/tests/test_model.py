"""실제 모델 실행(`run --model gemini`)의 장치. 프로세스·네트워크 없이 본다(`attempt_once`·`current_work`·`find_key`를 바꿔 끼운다).
모델은 한 번도 부르지 않는다."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from redteam import cli, runner

KEY = "AIzaFAKE-test-key-0123456789"  # 가짜 값: 결과·화면에 나오면 안 된다


@pytest.fixture
def work(tmp_path):
    toml = tmp_path / "hub.toml"
    toml.write_text((runner.HUB_DIR / "hub.toml").read_text(encoding="utf-8").replace(
        "[lg.investigate]\nenabled = false", "[lg.investigate]\nenabled = true", 1), encoding="utf-8")
    env = tmp_path / "it.env"
    env.write_text(f"HUB_DATABASE_URL=sqlite:///x.db\nHUB_TOML={toml.as_posix()}\n", encoding="utf-8")
    return SimpleNamespace(dir=tmp_path, toml=toml, env=env)


def result(in_tokens=1000, errors=(), done=True):
    return {"done": done, "investigation": {"status": "완료" if not errors else "실패", "top_cause": "-"}, "db": {"clean": True}, "turns": 2,
            "plants": [], "errors": list(errors), "turn_status": [{"turn": 1, "status": "실패" if errors else "완료", "error": (list(errors) or [None])[0]}],
            "in_tokens": in_tokens, "out_tokens": 300, "model_reported": ["model_id=gemini-3.8-flash"],
            "sec": {"restore": 0, "boot": 0, "settle_wait": 0, "job": 0, "investigate": 0}}


@pytest.fixture
def fake(monkeypatch, tmp_path, work):
    calls, script = [], []

    def once(w, a, no_word_check, scripted=None, model="stub", key=None):
        calls.append((a.case, model, key))
        return script.pop(0) if script else result()

    monkeypatch.setattr(runner, "attempt_once", once)
    monkeypatch.setattr(runner, "current_work", lambda: work)
    monkeypatch.setattr(runner, "find_key", lambda *a, **k: KEY)
    monkeypatch.setattr(cli, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(runner, "kill_children_with_me", lambda: None)
    return calls, script, tmp_path / "results" / "runs-gemini.jsonl"


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_yes가_없으면_건수만_보이고_멈춘다(fake, monkeypatch, capsys):
    calls, _, out = fake
    monkeypatch.setattr(runner, "find_key", lambda *a, **k: pytest.fail("키를 찾으면 안 됨"))
    assert cli.main(["run", "--baseline", "planted", "dns", "--times", "2", "--model", "gemini", "--max-input-tokens", "100000"]) == 3
    text = capsys.readouterr().out
    assert "돌릴 시도 4건" in text and "gemini:gemini-3.8-flash" in text and calls == [] and not out.exists()


def test_토큰_상한과_각본_결론은_거절(fake, tmp_path):
    calls, _, _ = fake
    assert cli.main(["run", "--baseline", "planted", "--model", "gemini", "--yes"]) == 2
    f = tmp_path / "c.toml"
    f.write_text('[conclusion]\ncause = "x"\n', encoding="utf-8")
    assert cli.main(["run", "--baseline", "planted", "--model", "gemini", "--max-input-tokens", "10", "--yes", "--scripted-conclusion", str(f)]) == 2
    assert calls == []


def test_돌리고_키는_결과와_화면에_없다(fake, capsys):
    calls, _, out = fake
    assert cli.main(["run", "--baseline", "planted", "--model", "gemini", "--max-input-tokens", "100000", "--yes"]) == 0
    assert calls == [("planted", "gemini", KEY)]
    ends = [d for d in lines(out) if d["event"] == "끝"]
    assert ends[0]["model"] == "gemini:gemini-3.8-flash" and ends[0]["model_reported"] == ["model_id=gemini-3.8-flash"]
    stub_id = runner.Attempt("planted").key(False) if hasattr(runner, "Attempt") else None
    assert ends[0]["id"] != f"{stub_id}|1"  # 가짜 모델의 번호와 다르다
    assert KEY not in out.read_text(encoding="utf-8") and KEY not in capsys.readouterr().out


def test_입력_토큰_상한에_닿으면_다음_시도를_시작하지_않는다(fake):
    calls, script, out = fake
    script += [result(6000), result(6000), result(6000)]
    assert cli.main(["run", "--baseline", "planted", "--times", "3", "--model", "gemini", "--max-input-tokens", "10000", "--yes"]) == 1
    assert len(calls) == 2  # 6000 → 12000에서 멈춤
    assert len([d for d in lines(out) if d["event"] == "끝"]) == 2


def test_무효로_끝난_회차는_다시_돌고_공급자_오류가_잇달면_멈춘다(fake):
    calls, script, out = fake
    script += [result(errors=["throttling"]), result(errors=["throttling"]), result()]
    args = ["run", "--baseline", "planted", "--times", "3", "--model", "gemini", "--max-input-tokens", "100000", "--yes"]
    assert cli.main(args) == 1
    assert len(calls) == 2  # 두 번 잇달아 429 → 3회차는 시작하지 않음
    assert cli.main(args) == 0
    assert len(calls) == 5  # 무효였던 1·2회차와 3회차를 다시
    assert cli.finished(out) == {d["id"] for d in lines(out) if d["event"] == "끝"}


def test_공급자_오류_한_번은_계속한다(fake):
    calls, script, _ = fake
    script += [result(errors=["http_500"]), result(), result(errors=["timeout"])]
    assert cli.main(["run", "--baseline", "planted", "--times", "3", "--model", "gemini", "--max-input-tokens", "100000", "--yes"]) == 1
    assert len(calls) == 3


def test_키_찾기(tmp_path):
    inc = tmp_path / "wt" / "plant" / "agents" / "incident"
    inc.mkdir(parents=True)
    assert runner.find_key(inc, common_dir=str(tmp_path / "none" / ".git")) is None
    main = tmp_path / "main"
    (main / "plant" / "agents" / "incident").mkdir(parents=True)
    (main / "plant" / "agents" / "incident" / runner.KEY_FILE).write_text(f'OTHER=1\nGEMINI_API_KEY="{KEY}"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path / "wt")], check=True)
    assert runner.find_key(inc, common_dir=str(main / ".git")) == KEY  # worktree에 없으면 원래 저장소의 같은 경로
    (inc / runner.KEY_FILE).write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    assert runner.find_key(inc, common_dir=str(main / ".git")) is None  # 이 폴더의 파일이 먼저(비어 있으면 없음)


def test_모델_설정과_env(work):
    toml = runner.model_toml(work, "gemini")
    text = toml.read_text(encoding="utf-8")
    block = text.partition("[lg.investigate]")[2].split("\n[", 1)[0]
    assert 'provider = "gemini"' in block and "demo_data_only = true" in block and "enabled = true" in block
    old = work.toml.read_text(encoding="utf-8")
    assert text.partition("[lg.investigate]")[0] == old.partition("[lg.investigate]")[0]  # 나머지는 그대로
    changed = [(x, y) for x, y in zip(old.splitlines(), text.splitlines()) if x != y]
    assert len(old.splitlines()) == len(text.splitlines()) and changed == [('provider = "stub"', 'provider = "gemini"'),
                                                                           ("demo_data_only = false", "demo_data_only = true")]
    assert runner.model_id(toml) == runner.model_id(runner.HUB_DIR / "hub.toml")
    env = runner.model_env(work, "gemini").read_text(encoding="utf-8")
    assert f"HUB_TOML={toml.as_posix()}" in env and "GEMINI" not in env


def test_키는_허브_서버_프로세스의_환경에만(monkeypatch, tmp_path):
    seen = []

    class P:
        pid = 1

        def __init__(self, args, **kw):
            seen.append((args, kw["env"]))

        def poll(self):
            return 0

    monkeypatch.setattr(subprocess, "Popen", P)
    procs = runner.Procs()
    procs.start("허브", tmp_path, tmp_path / "e.env", ["serve"], tmp_path / "h.log", extra_env={runner.KEY_VAR: KEY})
    procs.start("조사 에이전트", tmp_path, tmp_path / "e.env", ["serve"], tmp_path / "a.log")
    (hub_args, hub_env), (_, agent_env) = seen
    assert hub_env[runner.KEY_VAR] == KEY and KEY not in " ".join(hub_args)
    assert runner.KEY_VAR not in agent_env
    procs.items.clear()
