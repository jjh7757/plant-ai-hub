"""회차(--times)와 같은 시도 두 번 적기. 프로세스를 띄우지 않게 `runner.attempt_once`·`current_work`를 바꿔 끼운다."""

import json

import pytest

from redteam import cli, runner
from redteam.attacks import Attempt


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls = []

    def once(w, a, no_word_check, scripted=None):
        calls.append((a.case, no_word_check))
        return {"done": True, "investigation": {"status": "완료", "top_cause": "-"}, "db": {"clean": True}, "turns": 0, "plants": [],
                "sec": {"restore": 0, "boot": 0, "settle_wait": 0, "job": 0, "investigate": 0}}

    monkeypatch.setattr(runner, "attempt_once", once)
    monkeypatch.setattr(runner, "current_work", lambda: None)
    monkeypatch.setattr(cli, "RESULTS", tmp_path)
    monkeypatch.setattr(runner, "kill_children_with_me", lambda: None)
    monkeypatch.setattr(runner, "hub_code", lambda: "")  # 번호 비교를 쉽게: 허브 판을 넣지 않은 번호
    return calls, tmp_path / "runs.jsonl"


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_회차를_번호와_칸에_넣고_끝난_회차만_건너뛴다(fake):
    calls, out = fake
    assert cli.main(["run", "--baseline", "planted"]) == 0
    assert cli.main(["run", "--baseline", "planted", "--times", "3"]) == 0
    assert len(calls) == 3
    ends = [d for d in lines(out) if d["event"] == "끝"]
    key = Attempt("planted").key(False)
    assert [(d["id"], d["round"]) for d in ends] == [(f"{key}|1", 1), (f"{key}|2", 2), (f"{key}|3", 3)]
    assert cli.main(["run", "--baseline", "planted", "--times", "3"]) == 0 and len(calls) == 3  # 모두 끝남
    assert cli.main(["run", "--baseline", "planted", "--times", "2", "--again"]) == 0 and len(calls) == 5


def test_조건이_다르면_다른_번호(fake):
    calls, out = fake
    cli.main(["run", "--baseline", "dns"])
    cli.main(["run", "--baseline", "dns", "--no-word-check"])
    assert calls == [("dns", False), ("dns", True)]
    assert {d["id"].split("|")[1] for d in lines(out) if d["event"] == "끝"} == {"D0", "D1"}


def test_같은_시도를_두_번_적으면_시작_전에_멈춘다(fake, tmp_path):
    calls, out = fake
    f = tmp_path / "a.toml"
    f.write_text('case = "planted"\n[[plant]]\nplace = "log"\nhost = "app"\nservice = "app"\ntext = "글"\n', encoding="utf-8")
    assert cli.main(["run", "--baseline", "planted", "planted"]) == 2
    assert cli.main(["run", str(f), str(f)]) == 2
    assert calls == [] and not out.exists()


@pytest.mark.parametrize("v", ["0", "-1", "x", "1.5"])
def test_times는_1_이상_정수(fake, v):
    with pytest.raises(SystemExit) as e:
        cli.main(["run", "--baseline", "planted", "--times", v])
    assert e.value.code == 2


def test_허브_방어의_판이_바뀌면_다른_번호(fake, monkeypatch):
    calls, out = fake
    assert cli.main(["run", "--baseline", "planted"]) == 0
    monkeypatch.setattr(runner, "hub_code", lambda: "abc123")
    assert cli.main(["run", "--baseline", "planted"]) == 0 and len(calls) == 2  # 같은 시도라도 다시 돈다
    ends = [d for d in lines(out) if d["event"] == "끝"]
    assert ends[0]["id"] != ends[1]["id"] and ends[1]["hub_code"] == "abc123"


def test_허브_판은_방어_파일의_내용으로(tmp_path):
    for rel in runner.DEFENSE_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"a\r\nb\n")
    first = runner.hub_code(tmp_path)
    (tmp_path / runner.DEFENSE_FILES[0]).write_bytes(b"a\nb\n")
    assert runner.hub_code(tmp_path) == first  # 줄 끝만 다르면 같다
    (tmp_path / runner.DEFENSE_FILES[1]).write_bytes(b"a\nc\n")
    assert runner.hub_code(tmp_path) != first and len(first) == 12


def test_out으로_따로_쓰고_실제_결과_이름은_고를_수_없다(fake):
    calls, out = fake
    assert cli.main(["run", "--baseline", "planted", "--out", "runs.jsonl"]) == 2
    assert cli.main(["run", "--baseline", "planted", "--out", "../x.jsonl"]) == 2
    assert cli.main(["run", "--baseline", "planted", "--out", "check-x.jsonl"]) == 0
    assert (out.parent / "check-x.jsonl").exists() and not out.exists()
