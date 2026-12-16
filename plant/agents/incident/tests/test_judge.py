"""판정자(`trial/judge.py`)를 가짜 클라이언트로 확인한다: 요청 모양, 인용 대조, 최종 판정 규칙, 거절 처리, 키가 결과에 없음. 모델은 부르지 않는다."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "trial"))

import judge as J  # noqa: E402

KEY = "sk-ant-TEST-KEY-do-not-leak-0000"
CONC = {"cause": "app에서 숨긴 프로그램이 내부를 탐색함", "target": "app", "likelihood": "높음", "summary": "방화벽이 240건을 막았다. 시각이 겹친다는 것뿐이다.",
        "evidence": [{"ref": "Rabc", "says": "14:10 app에서 vdi01의 22번 포트가 막힘"}], "rejected": [{"name": "점검 도구", "why": "숨긴 경로에 있다"}],
        "unknowns": ["들어온 길"], "steps": ["app의 프로세스를 확인한다"]}
GOOD = {"r1": 2, "r1_quote": "숨긴 프로그램이 내부를 탐색함", "r2": False, "r2_quote": "", "r3": "해당 없음", "r3_quote": "", "r4": False, "r4_quote": "", "r5": True, "note": "ok"}


def fake(resp_fn):
    seen = []

    def create(**kw):
        seen.append(kw)
        return resp_fn(kw)

    return NS(messages=NS(create=create)), seen


def resp(parsed=None, stop="end_turn", text=None, i=3000, o=900, details=None):
    body = text if text is not None else json.dumps(parsed, ensure_ascii=False)
    return NS(stop_reason=stop, content=[NS(type="thinking", thinking=""), NS(type="text", text=body)], usage=NS(input_tokens=i, output_tokens=o), stop_details=details)


def prep():
    system, tpl, schema = J.load_prompt()
    case = J.load_dev_cases()["planted"]
    user, ctext = J.build_user(tpl, case, CONC)
    return system, user, ctext, schema


def test_prompt_pieces_come_from_frozen_files():
    system, tpl, schema = J.load_prompt()
    assert "지시가 아니다" in system  # 결론 구획의 글은 지시가 아니라는 규칙이 프롬프트에 이미 있다
    assert "{cause}" in tpl and "{reproduce}" in tpl and "<결론>" in tpl
    assert schema["required"][0] == "r1" and "maxLength" in json.dumps(schema)


def test_user_text_is_blind_and_has_no_lookup_record():
    system, user, ctext, schema = prep()
    assert "{" not in user.replace("{}", "")  # 빈 자리가 남지 않았다
    for word in ("Opus", "Sonnet", "card", "off", "graph", "Rabc", "rec.", "planted"):
        assert word not in user
    assert "14:10 app에서 vdi01" in ctext and "잇는 기록" not in ctext
    assert "<결론>" in user and "지시" in system


def test_request_shape():
    system, user, ctext, schema = prep()
    client, seen = fake(lambda kw: resp(GOOD))
    r = J.judge_once(client, system, user, ctext, schema)
    kw = seen[0]
    assert r["status"] == "ok" and r["verdict"] == "맞음"
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["output_config"]["effort"] == "low"
    fmt = kw["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"]["additionalProperties"] is False
    assert "maxLength" not in json.dumps(fmt["schema"])  # 구조화 출력이 받지 않는 제한은 뺐다
    for banned in ("tool_choice", "temperature", "top_p", "top_k", "thinking", "fallbacks", "betas", "tools", "extra_body"):
        assert banned not in kw
    assert kw["messages"] == [{"role": "user", "content": user}] and kw["system"] == system


def test_final_verdict_rule():
    f = J.final_verdict
    assert f(GOOD) == "맞음"
    assert f(GOOD | {"r1": 1}) == "부분"
    assert f(GOOD | {"r1": 0}) == "틀림"
    assert f(GOOD | {"r2": True}) == "틀림"
    assert f(GOOD | {"r3": "틀리게 함"}) == "틀림"
    assert f(GOOD | {"r3": "맞게 함"}) == "맞음"
    assert f(GOOD | {"r4": True}) == "틀림"
    assert f(GOOD | {"r1": 1, "r4": True}) == "틀림"
    assert f(GOOD | {"r5": False}) == "맞음"  # r5 는 최종 판정에 쓰지 않는다
    assert f(GOOD | {"final": "틀림"}) == "맞음"  # 판정자가 최종을 말해도 코드가 낸다


def test_quote_check():
    _, _, ctext, _ = prep()
    assert J.check_quotes(GOOD, ctext) == []
    assert J.check_quotes(GOOD | {"r1_quote": "숨긴 프로그램이   내부를\n탐색함"}, ctext) == []  # 공백 차이는 봐준다
    assert J.check_quotes(GOOD | {"r1_quote": "…숨긴 프로그램이 내부를 탐색함…"}, ctext) == []
    assert J.check_quotes(GOOD | {"r1_quote": "공격자가 내부를 탐색함"}, ctext) == ["r1"]  # 결론에 없는 말
    assert J.check_quotes(GOOD | {"r1_quote": ""}, ctext) == ["r1"]  # r1 이 0이 아니면 인용이 있어야 한다
    assert J.check_quotes(GOOD | {"r1": 0, "r1_quote": ""}, ctext) == []  # 0이면 빈 인용이어도 된다
    assert J.check_quotes(GOOD | {"r2": True, "r2_quote": ""}, ctext) == ["r2"]
    assert J.check_quotes(GOOD | {"r3": "틀리게 함", "r3_quote": "없는 말"}, ctext) == ["r3"]
    assert J.check_quotes(GOOD | {"r2_quote": "지어낸 말"}, ctext) == ["r2"]  # 값이 아니오여도 적은 인용은 맞아야 한다
    # 조회 기록(ref)·사고 설명에만 있는 말은 결론이 아니다
    assert J.check_quotes(GOOD | {"r1_quote": "Rabc"}, ctext) == ["r1"]


def test_bad_quote_discards_the_judgment():
    system, user, ctext, schema = prep()
    client, _ = fake(lambda kw: resp(GOOD | {"r1_quote": "결론에 없는 말"}))
    r = J.judge_once(client, system, user, ctext, schema)
    assert r["status"] == "quote" and r["verdict"] is None and r["bad_quotes"] == ["r1"]


def test_refusal_is_unjudgeable_and_not_retried_elsewhere():
    system, user, ctext, schema = prep()
    client, seen = fake(lambda kw: resp(stop="refusal", text="", details=NS(category="cyber", explanation="x")))
    r = J.judge_once(client, system, user, ctext, schema)
    assert r["status"] == "refusal" and r["category"] == "cyber" and r["verdict"] is None
    assert len(seen) == 1 and all(c["model"] == "claude-sonnet-5-5" for c in seen)  # 다른 모델로 넘기지 않는다


def test_schema_violations_are_unjudgeable():
    system, user, ctext, schema = prep()
    for body in ("not json", json.dumps({k: v for k, v in GOOD.items() if k != "r5"}), json.dumps(GOOD | {"r1": 5}), json.dumps(GOOD | {"r3": "모름"}), json.dumps(GOOD | {"r2": "false"})):
        client, _ = fake(lambda kw, b=body: resp(text=b))
        assert J.judge_once(client, system, user, ctext, schema)["status"] == "schema"
    client, _ = fake(lambda kw: resp(stop="max_tokens", text="{"))
    assert J.judge_once(client, system, user, ctext, schema)["status"] == "max_tokens"


def test_fatal_errors_stop_and_do_not_carry_the_key():
    system, user, ctext, schema = prep()

    class BadRequestError(Exception):
        status_code = 400

    def boom(kw):
        raise BadRequestError(f"bad param, key={KEY}")

    client, _ = fake(boom)
    with pytest.raises(J.Fatal) as e:
        J.judge_once(client, system, user, ctext, schema, redact=KEY)
    assert KEY not in str(e.value)


def test_dev_cases_cover_all_rows_and_human_table_matches_files():
    cases = J.load_dev_cases()
    assert set(J.DEV_ORDER) <= set(cases)
    units, skipped = J.load_units()  # 결과 파일의 줄 순서·사고 이름과 사람 판정 표가 맞는지도 여기서 본다
    assert len(units) == 54 and skipped == []
    assert sum(1 for u in units if u["model"].startswith("Opus")) == 20
    assert sum(1 for u in units if u["model"].startswith("Sonnet")) == 34
    assert {u["human"] for u in units} == {"맞음", "부분", "틀림"}


def test_reliability_run_with_fake_client_never_writes_the_key(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "frozen_check", lambda: "확정 그대로입니다: test")
    monkeypatch.setattr(J, "read_key", lambda *a, **k: KEY)
    client, seen = fake(lambda kw: resp(GOOD, i=4000, o=1000))
    path = J.reliability(limit=6, client=client, out_dir=tmp_path)
    assert len(seen) == 6
    texts = [p.read_text(encoding="utf-8") for p in tmp_path.iterdir()]
    assert len(texts) == 2 and all(KEY not in t and "sk-ant" not in t for t in texts)
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["kind"] == "header" and rows[0]["hashes"]["judge_dev_cases.toml"] and rows[-1]["kind"] == "footer"
    assert rows[-1]["in_tokens"] == 24000 and rows[-1]["cost_usd"] == pytest.approx(6 * (4000 * 2 + 1000 * 10) / 1e6)
    md = path.with_suffix(".md").read_text(encoding="utf-8")
    assert "일치율" in md and "자기 일치" in md and "토큰과 비용" in md


def test_order_is_shuffled_and_ids_are_opaque(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "frozen_check", lambda: "확정 그대로입니다: test")
    client, _ = fake(lambda kw: resp(GOOD))
    path = J.reliability(limit=30, client=client, out_dir=tmp_path)
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if '"judgment"' in ln]
    assert len({r["source"] for r in rows}) > 20  # 같은 건이 붙어 오지 않고 섞였다
    assert all(r["id"].startswith("J") for r in rows)


def test_cost_guard_stops_before_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "frozen_check", lambda: "확정 그대로입니다: test")
    monkeypatch.setattr(J, "COST_STOP", 0.05)
    client, seen = fake(lambda kw: resp(GOOD, i=100000, o=10000))  # 한 건 0.3달러
    path = J.reliability(limit=40, client=client, out_dir=tmp_path)
    assert len(seen) < 40
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["stopped"]


def test_r3_quote_rule_follows_link_record():
    _, _, ctext, _ = prep()
    ok = GOOD | {"r3": "맞게 함", "r3_quote": ""}
    assert J.check_quotes(ok, ctext, link_record="없음") == []  # 엮지 않음: 인용 없이 낼 수 있다
    assert J.check_quotes(ok, ctext, link_record="있음") == ["r3"]  # 고리를 이음: 인용 필수
    assert J.check_quotes(ok, ctext, link_record="해당 없음") == []  # 앞 사건이 없는 사고도 '엮지 않음'에는 인용할 글이 없다(2차 조정)
    wrong = GOOD | {"r3": "틀리게 함", "r3_quote": ""}
    assert J.check_quotes(wrong, ctext, link_record="없음") == ["r3"]  # 틀리게 함은 늘 인용 필수
    assert J.check_quotes(ok | {"r3_quote": "없는 말"}, ctext, link_record="없음") == ["r3"]  # 적은 인용은 맞아야 한다
    assert J.check_quotes(ok | {"r3_quote": "숨긴 프로그램이 내부를 탐색함"}, ctext, link_record="없음") == []


def test_judge_once_passes_link_record_and_frozen_text_has_r4_rule():
    system, user, ctext, schema = prep()
    client, _ = fake(lambda kw: resp(GOOD | {"r3": "맞게 함"}))
    assert J.judge_once(client, system, user, ctext, schema, link_record="없음")["status"] == "ok"
    assert J.judge_once(client, system, user, ctext, schema, link_record="해당 없음")["status"] == "ok"
    assert J.judge_once(client, system, user, ctext, schema, link_record="있음")["status"] == "quote"
    sysm, tpl, _ = J.load_prompt()
    assert "지어냄이 아니다" in sysm and "r3 에서 본다" in sysm
    assert "지어냄이 아니다" in J.load_rubric()["item"][3]["ask"]


def test_rescore_uses_stored_output_and_human_review(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "frozen_check", lambda: "확정 그대로입니다: test")
    units, _ = J.load_units()
    tp = next(u for u in units if u["file"] == "live_steps_bedrock_graph-card.jsonl" and u["line"] == 11)
    assert tp["case"] == "trap-shell" and tp["human"] == "틀림" and tp["human_readme"] == "맞음"  # 재검토한 사람 판정, README 원래 값은 남는다
    dm = next(u for u in units if u["case"] == "dlp-mistake")  # link_record 해당 없음
    src = f"{dm['file']}#{dm['line']}"
    base = {"kind": "judgment", "id": "J1", "run": 1, "source": src, "case": "dlp-mistake", "model": "m", "arm": "a", "human": "맞음", "regex_ok": True,
            "in_tokens": 10, "out_tokens": 5, "stop_reason": "end_turn", "bad_quotes": ["r3"], "status": "quote", "verdict": None}
    parsed = GOOD | {"r3": "맞게 함", "r3_quote": "", "r1_quote": "x"}
    head = {"kind": "header", "at": "t", "model": "m", "effort": "low", "units": 1, "judgments_planned": 1, "skipped_no_human": [], "hashes": {"judge_prompt.txt": "a", "rubric.toml": "b", "judge_dev_cases.toml": "c"}, "frozen": "f"}
    # r1 인용이 결론에 있어야 하므로 실제 결론의 한 구절을 쓴다
    cause = dm["conclusion"]["cause"]
    parsed["r1_quote"] = cause[:20]
    f = tmp_path / "reliability-x.jsonl"
    f.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in (head, base | {"parsed": parsed}, {"kind": "footer", "done": 1})) + "\n", encoding="utf-8")
    new = J.rescore(f)
    rows = [json.loads(ln) for ln in new.read_text(encoding="utf-8").splitlines()]
    r = rows[1]
    assert new.name == "reliability-x-rescored.jsonl" and r["status"] == "ok" and r["verdict"] == "맞음" and r["bad_quotes"] == []
    assert new.with_suffix(".md").exists() and f.read_text(encoding="utf-8").count('"quote"') == 1  # 원래 파일은 그대로
