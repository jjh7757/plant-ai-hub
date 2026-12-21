"""3차 측정 API 실행기·채점기 시험(설계 AI 35, 8절 3단계). 가짜 클라이언트만 쓴다. 실제 API는 부르지 않는다."""

from __future__ import annotations

import json
import sys
from fractions import Fraction
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "relay3"))

import collect_m3  # noqa: E402
import run_m3  # noqa: E402
from run_m3 import FakeClient, _Obj  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


def use(i, name, inp):
    return _Obj(id=f"tu_{i}", type="tool_use", name=name, input=inp)


def resp(blocks, stop="tool_use", **usage):
    u = dict(input_tokens=100, output_tokens=50, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    u.update(usage)
    return _Obj(content=blocks, stop_reason=stop, usage=_Obj(**u))


def go(client, tmp_path, qid="N11", cond="A"):
    run = {"run_id": f"{qid}-{cond}-1", "id": qid, "cond": cond, "rep": 1}
    d = tmp_path / run["run_id"]
    return run_m3.run_one(client, run, "질문입니다", "시스템 글", d, client_kind="fake"), d


# ───────────── 흐름 ─────────────

@needs_db
def test_tool_flow_answer_and_end(tmp_path):
    think = _Obj(type="thinking", thinking="생각", signature="sigX")

    def script(n, kw):
        if n == 0:
            return resp([think, use(0, "tables", {"system": "mes"})])
        if n == 1:
            return resp([use(1, "sql", {"sql": "SELECT COUNT(*) FROM mes.wd_joint"}), use(2, "sample", {"system": "mes", "table": "wd_joint", "rows": 2})])
        if n == 2:
            return resp([use(3, "answer_sql", {"sql": "SELECT COUNT(*) FROM mes.wd_joint"})])
        return resp([_Obj(type="text", text="답을 냈습니다")], stop="end_turn")

    c = FakeClient(script)
    st, d = go(c, tmp_path, qid="N14")
    assert st["status"] == "end_turn" and st["requests"] == 4 and st["answered"]
    assert json.loads((d / "answer.json").read_text(encoding="utf-8"))["id"] == "N14"
    assert [json.loads(x)["cmd"] for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()] == ["tables", "sql", "sample", "answer-sql"]
    # 도구 결과는 한 user 메시지에 모인다
    second_user = c.calls[2]["messages"][4]
    assert second_user["role"] == "user" and [r["tool_use_id"] for r in second_user["content"]] == ["tu_1", "tu_2"]
    assert [json.loads(x)["n"] for x in (d / "api.jsonl").read_text(encoding="utf-8").splitlines()] == [1, 2, 3, 4]
    assert json.loads((d / "transcript.json").read_text(encoding="utf-8"))["messages"][1]["content"][0]["type"] == "thinking"


@needs_db
def test_sql_limit_refused_with_ask_py_text(tmp_path):
    def script(n, kw):
        if n < 16:
            return resp([use(n, "sql", {"sql": "SELECT 1"})])
        return resp([_Obj(type="text", text="끝")], stop="end_turn")

    c = FakeClient(script)
    st, d = go(c, tmp_path)
    last = c.calls[-1]["messages"][-1]["content"][0]
    assert "sql 질의는 15번까지입니다" in last["content"] and last.get("is_error")
    refused = [json.loads(x) for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()][-1]
    assert refused["refused"] is True


@needs_db
def test_abort_after_40_requests(tmp_path):
    c = FakeClient(lambda n, kw: resp([use(n, "tables", {"system": "erp"})]))
    st, d = go(c, tmp_path)
    assert st["status"] == "중단" and st["requests"] == 40 and len(c.calls) == 40
    assert run_m3.is_done(d)


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_refusal_and_max_tokens_recorded(tmp_path, stop):
    c = FakeClient(lambda n, kw: resp([_Obj(type="text", text="...")], stop=stop))
    st, d = go(c, tmp_path)
    assert st["status"] == stop and st["requests"] == 1 and not st["answered"]


def test_end_turn_without_answer(tmp_path):
    c = FakeClient(lambda n, kw: resp([_Obj(type="text", text="모르겠다")], stop="end_turn"))
    st, d = go(c, tmp_path)
    assert st["status"] == "end_turn" and not st["answered"]


def test_api_exception_leaves_run_unfinished(tmp_path):
    def script(n, kw):
        raise RuntimeError("가짜 장애")

    with pytest.raises(RuntimeError):
        go(FakeClient(script), tmp_path)
    d = tmp_path / "N11-A-1"
    assert not run_m3.is_done(d)  # 이어 돌릴 때 다시 한다
    assert "가짜 장애" in (d / "api.jsonl").read_text(encoding="utf-8")


# ───────────── 요청 인자·내용 이어 붙이기 ─────────────

@needs_db
def test_request_params_and_content_passthrough(tmp_path):
    think = _Obj(type="thinking", thinking="속생각", signature="sigY")
    first = [think, use(0, "tables", {"system": "erp"})]

    def script(n, kw):
        return resp(first) if n == 0 else resp([_Obj(type="text", text="끝")], stop="end_turn")

    c = FakeClient(script)
    go(c, tmp_path)
    for kw in c.calls:
        assert "temperature" not in kw and "top_p" not in kw and "top_k" not in kw and "tool_choice" not in kw
        assert kw["model"] == "claude-haiku-5-5" and kw["max_tokens"] == 16000
        assert kw["thinking"] == {"type": "adaptive"}
        assert kw["output_config"] == {"effort": "medium"}
        assert kw["cache_control"] == {"type": "ephemeral"}
        assert kw["system"] == "시스템 글" and kw["messages"][0] == {"role": "user", "content": "질문입니다"}
        assert [t["name"] for t in kw["tools"]] == ["tables", "describe", "sample", "sql", "answer_sql", "no_answer"]
    sent = c.calls[1]["messages"][1]
    assert sent["role"] == "assistant"
    assert [b.model_dump() for b in sent["content"]] == [b.model_dump() for b in first]  # 생각 블록 포함 그대로
    assert sent["content"][0].type == "thinking"


def test_tool_schemas_strict_shape():
    assert [t["name"] for t in run_m3.TOOLS] == ["tables", "describe", "sample", "sql", "answer_sql", "no_answer"]
    for t in run_m3.TOOLS:
        s = t["input_schema"]
        assert s["type"] == "object" and s["additionalProperties"] is False and set(s["required"]) <= set(s["properties"])


def test_to_argv_mapping_and_rejects():
    assert run_m3.to_argv("answer_sql", {"sql": "SELECT 1"}) == ["answer-sql", "SELECT 1"]
    assert run_m3.to_argv("no_answer", {"reason": "x"}) == ["no-answer", "x"]
    assert run_m3.to_argv("sample", {"system": "erp", "table": "t", "rows": 7}) == ["sample", "erp", "t", "7"]
    assert run_m3.to_argv("sample", {"system": "erp", "table": "t"}) == ["sample", "erp", "t"]
    assert run_m3.to_argv("sample", {"system": "erp", "table": "t", "rows": "7"}) is None
    assert run_m3.to_argv("sql", {"sql": "x", "extra": 1}) is None
    assert run_m3.to_argv("sql", {}) is None
    assert run_m3.to_argv("bash", {"cmd": "ls"}) is None


# ───────────── 실제 호출 안전장치 ─────────────

def test_live_client_needs_flag_and_env(monkeypatch):
    assert isinstance(run_m3.make_client(False), FakeClient)  # 기본은 가짜
    with pytest.raises(run_m3.LiveNotAllowed):
        run_m3.make_client(True, env={})
    with pytest.raises(run_m3.LiveNotAllowed):
        run_m3.make_client(True, env={run_m3.LIVE_ENV: "0"})
    monkeypatch.delenv(run_m3.LIVE_ENV, raising=False)
    with pytest.raises(SystemExit):
        run_m3.main(["--live", "--only", "N14-A-1"])
    with pytest.raises(SystemExit):
        run_m3.main(["--fake", "--live"])


# ───────────── 프롬프트·순서·비용 ─────────────

@needs_db
def test_system_prompt_and_context():
    a, b = run_m3.build_system("A"), run_m3.build_system("B")
    prompt = run_m3.PROMPT.read_text(encoding="utf-8").rstrip("\n")
    assert a.startswith(prompt) and b.startswith(prompt)
    for s in (a, b):
        assert "ask.py" not in s and "answer-sql" not in s and "no-answer" not in s and "answer_sql" in s
    assert len(b) > len(a) and "# 참고 자료" in b and "# 참고 자료" not in a
    # 34번 context.md와 다른 곳은 명령 안내뿐이다
    old = run_m3.m1.build_context("B").splitlines()
    new = run_m3.build_context_api("B").splitlines()
    assert len(old) == len(new) and sum(x != y for x, y in zip(old, new)) <= 4
    assert run_m3.build_system("A") == a  # 같은 조건은 글자까지 같다(캐시)


def test_order_370_balanced_and_reproducible():
    runs = run_m3.load_order()
    assert len(runs) == 370 and [r["seq"] for r in runs] == list(range(1, 371))
    assert run_m3.make_order() == json.loads(run_m3.ORDER.read_text(encoding="utf-8"))
    assert len({r["id"] for r in runs}) == 37
    for qid in {r["id"] for r in runs}:
        for c in "AB":
            assert sorted(r["rep"] for r in runs if r["id"] == qid and r["cond"] == c) == [1, 2, 3, 4, 5]
    assert len({r["run_id"] for r in runs}) == 370
    assert run_m3.PILOT_ID not in {r["id"] for r in runs}


def test_cost_tiers():
    small = dict(input_tokens=50_000, output_tokens=10_000, cache_creation_input_tokens=20_000, cache_read_input_tokens=20_000)
    assert run_m3.cost_usd(small) == pytest.approx((50_000 * 0.10 + 10_000 * 0.50 + 20_000 * 0.125 + 20_000 * 0.01) / 1e6)
    edge = dict(input_tokens=100_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    assert run_m3.cost_usd(edge) == pytest.approx(0.01)  # 10만 이하는 단가 그대로
    big = dict(input_tokens=1_000, output_tokens=2_000, cache_creation_input_tokens=0, cache_read_input_tokens=100_000)
    assert run_m3.cost_usd(big) == pytest.approx(5 * (1_000 * 0.10 + 2_000 * 0.50 + 100_000 * 0.01) / 1e6)  # 10만 넘음: 다섯 배
    assert run_m3.cost_usd({}) == 0


# ───────────── 순열 검정·판정 ─────────────

def test_permutation_by_hand():
    # d = 1/5가 3문항: 부호 8가지 중 합의 절댓값이 3/5 이상인 것은 모두 +, 모두 - 둘
    t = collect_m3.permutation_test([Fraction(1, 5)] * 3)
    assert t["p"] == Fraction(2, 8) and t["mean"] == Fraction(1, 5)
    # d = 1/2, 1/4: 합 +-3/4(둘), +-1/4(둘). 관측 3/4 이상은 2/4
    assert collect_m3.permutation_test([Fraction(1, 2), Fraction(1, 4)])["p"] == Fraction(1, 2)
    # 관측 합이 0이면 모든 경우가 같거나 크다
    assert collect_m3.permutation_test([Fraction(1, 2), Fraction(-1, 2)])["p"] == 1
    # 16문항 모두 +0.2: p = 2/2^16
    assert collect_m3.permutation_test([Fraction(1, 5)] * 16)["p"] == Fraction(2, 2 ** 16)
    # d가 0인 문항은 부호를 뒤집어도 그대로
    assert collect_m3.permutation_test([Fraction(1, 5), Fraction(0)])["p"] == 1


def test_decide_thresholds():
    D = collect_m3.decide
    assert D(Fraction(1, 5), Fraction(1, 100)) == "B가 낫다"
    assert D(Fraction(1, 5), Fraction(1, 20)) == "가를 수 없다"  # p는 0.05 미만이어야 한다
    assert D(Fraction(19, 100), Fraction(1, 1000)) == "가를 수 없다"
    assert D(Fraction(-1, 5), Fraction(1, 100)) == "A가 낫다"
    assert D(Fraction(-1, 5), Fraction(1, 5)) == "가를 수 없다"
    assert D(Fraction(9, 100), Fraction(1, 2)) == "같다"
    assert D(Fraction(-9, 100), Fraction(1, 2)) == "같다"
    assert D(Fraction(1, 10), Fraction(1, 2)) == "가를 수 없다"
    assert D(None, None) == "가를 수 없다"


# ───────────── 채점기와 가짜 실행 전체 ─────────────

@needs_db
def test_collect_on_fake_runs(tmp_path):
    runs = run_m3.load_order()[:30]
    run_m3.run_all(FakeClient(), runs, tmp_path / "runs", log=lambda *_: None)
    rep = collect_m3.collect(tmp_path)
    assert rep["runs_collected"] == 30 and rep["clients"] == {"fake": 30}
    assert set(rep["by_cond"]) == {"A", "B"}
    assert rep["by_cond"]["A"]["runs"] + rep["by_cond"]["B"]["runs"] == 30
    assert "target16" in rep and "trap8" in rep and rep["part1"]["text"]
    assert "[주의]" in collect_m3.summary(rep)  # 가짜 실행이 섞였다고 알린다
    # 이어 돌리기: 끝난 실행은 건너뛴다
    again = run_m3.run_all(FakeClient(), runs, tmp_path / "runs", log=lambda *_: None)
    assert again == []
    # answer.json만 있고 status.json이 없는 실행은 비우고 다시 한다
    d = tmp_path / "runs" / runs[0]["run_id"]
    (d / "status.json").unlink()
    again = run_m3.run_all(FakeClient(), runs, tmp_path / "runs", log=lambda *_: None)
    assert [s["run_id"] for s in again] == [runs[0]["run_id"]]


@needs_db
def test_pilot_runs_kept_apart():
    p = run_m3.pilot_runs()
    assert [r["run_id"] for r in p] == ["N11-A-1", "N11-B-1"]
    assert "N11" in run_m3.load_all_questions()
