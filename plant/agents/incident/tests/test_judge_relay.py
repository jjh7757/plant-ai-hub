"""판정 중계(`trial/judge_relay.py`): 단위 파일 수·섞인 번호·팔 이름 없음, 가짜 답으로 최종 판정. 모델은 부르지 않는다."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "trial"))

import judge as J  # noqa: E402
import judge_relay as R  # noqa: E402


def test_prepare_and_collect(tmp_path):
    out = tmp_path / "units"
    mp = R.prepare(out)
    files = sorted(out.glob("j-*.json"))
    assert len(files) == len(mp) == len(R.make_units()) and len(files) > 30
    assert not any(".ans." in f.name for f in files)
    # 섞였다: 번호 순서가 파일 순서와 다르다
    order = [(mp[f.stem]["file"], mp[f.stem]["line"]) for f in files]
    assert order != sorted(order)
    # hold-two-stage:1(배경)은 빠진다
    assert not any(m["case"] == "hold-two-stage:1" for m in mp.values())
    for f in files[:10]:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert set(d) == {"system", "user", "schema"}
        txt = f.read_text(encoding="utf-8")
        for w in ("kb-graph", "kb-off", "hypo-mark", ".jsonl", "live_steps", "Opus", "Sonnet"):
            assert w not in txt
    assert (tmp_path / "judge-map.json").is_file() and not (out / "judge-map.json").exists()

    # 가짜 답: 한 건은 정상, 한 건은 결론에 없는 인용, 나머지는 답 없음
    ids = sorted(mp)
    good = {"r1": 0, "r1_quote": "", "r2": False, "r2_quote": "", "r3": "해당 없음", "r3_quote": "", "r4": False, "r4_quote": "", "r5": False, "note": "x"}
    bad = good | {"r1": 2, "r1_quote": "결론에 절대 없는 문장 qwertyuiop"}
    (out / f"{ids[0]}.ans.json").write_text(json.dumps(good), encoding="utf-8")
    (out / f"{ids[1]}.ans.json").write_text(json.dumps(bad), encoding="utf-8")
    assert J.final_verdict(good | {"r1": 2}) == "맞음"
    p = R.collect(out, results_dir=tmp_path / "res")
    rows = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()]
    by = {r["id"]: r for r in rows}
    assert by[ids[0]]["verdict"] == "틀림" and by[ids[0]]["status"] == "ok"
    assert by[ids[1]]["status"] == "quote" and by[ids[1]]["verdict"] is None
    assert by[ids[2]]["status"] == "no_answer"


def test_sources_default_and_model_and_only():
    base = R.sources()
    assert base == [
        ("holdout/results/live_holdout_live_steps_relay_kb-graph.jsonl", "B0", True),
        ("holdout/results/live_holdout_live_steps_relay_kb-off_hypo-mark.jsonl", "B1", True),
        ("holdout/results/live_holdout_live_steps_relay_kb-graph_hypo-mark.jsonl", "B2", True),
        ("results/live_steps_relay_kb-graph.jsonl", "B0", False),
        ("results/live_steps_relay_kb-graph_hypo-mark.jsonl", "B2", False),
    ]
    assert R.sources(R.LS.RELAY_MODEL) == base  # 기본 모델 이름을 그대로 줘도 같다
    sonnet = R.sources("claude-sonnet-subagent")
    assert [s[1:] for s in sonnet] == [s[1:] for s in base]
    assert all("live_steps_relay-claude-sonnet-subagent" in s[0] for s in sonnet)
    hold = R.sources(only="holdout")
    assert len(hold) == 3 and all(s[2] for s in hold)
    dev = R.sources("claude-sonnet-subagent", only="dev")
    assert len(dev) == 2 and not any(s[2] for s in dev) and all(s[0].startswith("results/") for s in dev)


def test_only_holdout_and_collect_must_match(tmp_path):
    out = tmp_path / "units"
    mp = R.prepare(out, only="holdout")
    assert mp and all(m["holdout"] for m in mp.values())
    meta = json.loads((tmp_path / "judge-map.json").read_text(encoding="utf-8"))
    assert meta["only"] == "holdout" and meta["relay_model"] is None
    import pytest
    with pytest.raises(SystemExit):
        R.collect(out, results_dir=tmp_path / "res", only="dev")
    with pytest.raises(SystemExit):
        R.collect(out, results_dir=tmp_path / "res", relay_model="claude-sonnet-subagent")
    p = R.collect(out, results_dir=tmp_path / "res", only="holdout")
    assert p.name.startswith("relay-2") and not p.name.startswith("relay-claude")


def test_arms_filter_and_a1_file_name(tmp_path):
    a1 = R.sources("claude-sonnet-subagent", arms=["A1"])
    assert a1 == [("holdout/results/live_holdout_live_steps_relay-claude-sonnet-subagent_arm-A1_kb-graph.jsonl", "A1", True)]
    assert (R.HERE / a1[0][0]).is_file()  # 실제 파일과 이름이 맞는다
    # 기본(--arms 없음)은 A1 을 넣지 않아 기존 출력과 같다
    assert all(s[1] != "A1" for s in R.sources())
    assert [s[1] for s in R.sources(arms=["B0"])] == ["B0", "B0"]
    assert R.parse_arms("A1, B0") == ["A1", "B0"] and R.parse_arms(None) is None
    import pytest
    with pytest.raises(SystemExit):
        R.sources(arms=["Z9"])
    out = tmp_path / "units"
    mp = R.prepare(out, relay_model="claude-sonnet-subagent", arms=["A1"])
    assert mp and {m["arm"] for m in mp.values()} == {"A1"}
    meta = json.loads((tmp_path / "judge-map.json").read_text(encoding="utf-8"))
    assert meta["arms"] == ["A1"]
    with pytest.raises(SystemExit):
        R.collect(out, results_dir=tmp_path / "res", relay_model="claude-sonnet-subagent", arms=["B0"])
    with pytest.raises(SystemExit):
        R.collect(out, results_dir=tmp_path / "res", relay_model="claude-sonnet-subagent", arms=["A1", "B0"])


def test_잇는_길_팔은_arms로만_고르고_기본_출력은_그대로다():
    default = R.sources()
    assert all(s[1] not in ("L0", "L1", "L2") for s in default) and len(default) == 5
    got = {s[1]: s[0] for s in R.sources("claude-sonnet-subagent", arms=["L0", "L1", "L2"])}
    assert got == {"L0": "holdout/results/live_holdout_live_steps_relay-claude-sonnet-subagent_kb-graph_link-off.jsonl",
                   "L1": "holdout/results/live_holdout_live_steps_relay-claude-sonnet-subagent_arm-A1_kb-graph_link-off.jsonl",
                   "L2": "holdout/results/live_holdout_live_steps_relay-claude-sonnet-subagent_arm-A1_kb-graph_link-reask.jsonl"}
    assert R.sources("claude-sonnet-subagent", arms=["A1"])[0][0].endswith("_arm-A1_kb-graph.jsonl")  # 기존 A1 이름은 그대로
