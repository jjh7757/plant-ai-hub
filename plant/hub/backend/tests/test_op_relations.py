"""조사 기록의 "앞 경보와의 관계" (AI 20 6절): 구역과 화면 칸은 허브가 저장한 결론의 값이다."""

import json

import pytest

from plant_common import clock

from hub.modules.lg.models import LgInvestTurn
from hub.modules.op import hypotheses as hypo
from hub.modules.op import relations as rel

from .test_investigate import agent, itops, opened, post  # noqa: F401

SCOPE = "run:incident:r1"


def it(host, record, state, refs=None, **kw):
    return {"host": host, "record": record, "tool": "rec_logins", "state": state, "refs": refs or [], **kw}


CONCLUSION = {
    "cause": "원격 접속 계정 대입", "target": "app", "summary": "", "likelihood": "있음", "evidence": [], "evidence_dropped": 0, "likelihood_lowered": False, "unknowns": [], "steps": [],
    "relations": [{"alert": 123, "verdict": "판단 못함", "refs": [], "why": "잇는 기록을 찾지 못했다", "refs_dropped": 0},
                  {"alert": 118, "verdict": "이어짐", "refs": ["RL1", "RL2"], "why": "같은 계정이 두 서버에 있다", "refs_dropped": 0}],
    "link_paths": [{"alert": 123, "from": "fw", "to": "app", "paths": [["fw", "web", "app"]],
                    "items": [it("fw", "통신", "봤음", ["RC1"]), it("web", "로그", "안 봄"), it("web", "로그인", "수집 안 함"), it("app", "프로세스", "모름"), it("app", "로그", "봤음·비어 있음")]},
                   {"alert": 118, "from": "db", "to": "app", "paths": [["db", "app"]], "items": [it("db", "통신", "봤음", ["RC2"]), it("app", "통신", "차단만")]}],
    "link_gaps": 1, "reasked": True,
}


def store(db, conclusion, scope=SCOPE):
    with db() as s:
        s.add(LgInvestTurn(scope=scope, turn_no=1, status="완료", provider="stub", model_id="x", calls="[]", shown="[]", in_tokens=0, out_tokens=0, rev=0,
                           created_at=clock.now(), conclusion=json.dumps(conclusion, ensure_ascii=False) if conclusion else None))


def sections(*titles):
    return [{"title": t, "lines": ["에이전트가 쓴 글"]} for t in titles]


def test_저장된_관계로_표_한_줄씩_만든다(db):
    store(db, CONCLUSION)
    with db() as s:
        sec = rel.section(rel.stored_view(s, SCOPE))
    assert sec["title"] == "[모델 의견] 앞 경보와의 관계" and sec["model"] is True and sec["table"]["columns"] == ["경보", "판정", "잇는 기록", "길 위의 기록", "까닭"]
    assert sec["table"]["rows"][0] == ["경보 123", "판단 못함", "-", "봤음 1 · 비어 있음 1 · 안 봄 1 · 볼 수 없음 2", "잇는 기록을 찾지 못했다"]
    assert sec["table"]["rows"][1] == ["경보 118", "이어짐", "RL1, RL2", "봤음 1 · 비어 있음 0 · 안 봄 0 · 볼 수 없음 0 · 차단만 1", "같은 계정이 두 서버에 있다"]
    assert "http" not in json.dumps(sec)


def test_칸이_없으면_바이트까지_지금과_같다(db):
    store(db, {"cause": "원인", "likelihood": "있음"})
    up = [{"title": "머리", "lines": ["경보 1건", "허브 확인: 경보 앞뒤 변경 가운데 없음."]}, *sections("[모델 의견] 원인", "[모델 의견] 가설과 확인", "시간 순서")]
    before = json.dumps(up, ensure_ascii=False)
    with db() as s:
        assert rel.stored_view(s, SCOPE) is None
        assert json.dumps(rel.enforce_section(s, SCOPE, up), ensure_ascii=False) == before
        assert rel.screen_fields(s, SCOPE) == {"relations": [], "link_paths": [], "link_gaps": 0}


def test_칸이_없는데_에이전트가_올린_구역과_줄은_버린다(db):
    store(db, {"cause": "원인", "likelihood": "있음"})
    up = [{"title": "머리", "lines": ["경보 1건", rel.GAPS_LINE.format(n=3)]}, *sections("[모델 의견] 앞 경보와의 관계", "시간 순서")]
    with db() as s:
        out = rel.enforce_section(s, SCOPE, up)
    assert out[0]["lines"] == ["경보 1건"] and [x["title"] for x in out] == ["머리", "시간 순서"]


def test_에이전트가_올린_글_대신_허브_값을_쓴다(db):
    store(db, CONCLUSION)
    fake = {"title": "[모델 의견] 앞 경보와의 관계", "lines": ["경보 999 · 지어낸 글"], "table": {"columns": ["a"], "rows": [["지어낸 글"]]}}
    up = [{"title": "머리", "lines": ["경보 1건", rel.GAPS_LINE.format(n=9)]}, *sections("[모델 의견] 원인", "[모델 의견] 조사 과정", "[모델 의견] 가설과 확인"), fake, *sections("시간 순서")]
    with db() as s:
        out = rel.enforce_section(s, SCOPE, up)
    text = json.dumps(out, ensure_ascii=False)
    assert "지어낸" not in text and "경보 999" not in text and len(out) == len(up)
    assert [x["title"] for x in out].count("[모델 의견] 앞 경보와의 관계") == 1 and out[0]["lines"] == ["경보 1건", "허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개"]


def test_가설과_확인_다음에_둔다_없으면_조사_과정_뒤에_둔다(db):
    store(db, CONCLUSION)
    with db() as s:
        a = rel.enforce_section(s, SCOPE, sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", "[모델 의견] 가설과 확인", "시간 순서"))
        b = rel.enforce_section(s, SCOPE, sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", "시간 순서"))
    assert [x["title"] for x in a][3:5] == ["[모델 의견] 가설과 확인", "[모델 의견] 앞 경보와의 관계"]
    assert [x["title"] for x in b][3] == "[모델 의견] 앞 경보와의 관계"


def test_구역이_열두_개면_넣지_않는다(db):
    store(db, CONCLUSION)
    full = sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", *[f"규칙{i}" for i in range(9)])
    with db() as s:
        out = rel.enforce_section(s, SCOPE, full)
    assert len(out) == 12 and all(x["title"] != rel.SECTION_TITLE for x in out)
    assert out[0]["lines"] == ["에이전트가 쓴 글", "허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개"]


@pytest.mark.parametrize("change,shown", [({}, True), ({"reasked": False}, False), ({"link_gaps": 0}, False),
                                          ({"relations": [{**CONCLUSION["relations"][0], "verdict": "별개"}, CONCLUSION["relations"][1]]}, False),
                                          ({"link_paths": [{**CONCLUSION["link_paths"][0], "items": [it("fw", "통신", "봤음", ["RC1"])]}, CONCLUSION["link_paths"][1]]}, False)])
def test_머리_줄은_되물었는데도_판단_못함과_안_봄이_남았을_때만(db, change, shown):
    store(db, {**CONCLUSION, **change})
    with db() as s:
        out = rel.enforce_section(s, SCOPE, [{"title": "머리", "lines": ["경보 1건"]}, *sections("[모델 의견] 원인")])
    assert out[0]["lines"] == (["경보 1건", "허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개"] if shown else ["경보 1건"])


def test_머리_줄은_가설_줄_뒤에_붙는다(db):
    store(db, {**CONCLUSION, "hypotheses": [], "checklist": [], "check_gaps": 0, "no_hypotheses": True})
    with db() as s:
        out = rel.enforce_section(s, SCOPE, hypo.enforce_section(s, SCOPE, [{"title": "머리", "lines": ["경보 1건"]}, *sections("[모델 의견] 원인")]))
    assert out[0]["lines"] == ["경보 1건", hypo.NO_HYPO_LINE, "허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개"]


def test_화면_칸은_저장된_결론의_값이다(db):
    store(db, CONCLUSION)
    with db() as s:
        f = rel.screen_fields(s, SCOPE)
    assert [r["alert"] for r in f["relations"]] == [123, 118] and f["link_gaps"] == 1
    assert f["relations"][0]["counts"] == {"seen": 1, "empty": 1, "unseen": 1, "unseeable": 2, "blocked_only": 0} and f["relations"][1]["refs"] == ["RL1", "RL2"]
    assert f["link_paths"][0]["paths"] == [["fw", "web", "app"]] and [i["state"] for i in f["link_paths"][0]["items"]] == ["봤음", "안 봄", "수집 안 함", "모름", "봤음·비어 있음"]


def test_머리_줄이_없는_조건이면_화면의_보지_않은_수도_0이다(db):
    store(db, {**CONCLUSION, "reasked": False})
    with db() as s:
        assert rel.screen_fields(s, SCOPE)["link_gaps"] == 0


@pytest.mark.parametrize("bad", [{"alert": 5, "verdict": "맞음"}, {"alert": "5", "verdict": "별개"}, {"alert": True, "verdict": "별개"}, "x"])
def test_모양이_틀린_관계는_뺀다(db, bad):
    store(db, {**CONCLUSION, "relations": [bad, CONCLUSION["relations"][1], CONCLUSION["relations"][1]],
               "link_paths": [CONCLUSION["link_paths"][1], {"alert": 118, "items": []}]})
    with db() as s:
        v = rel.stored_view(s, SCOPE)
    assert [r["alert"] for r in v["relations"]] == [118] and len(v["link_paths"]) == 1


def test_제출한_본문과_상세_화면은_허브가_저장한_결론을_따른다(app, db, client, agent, itops):
    run = opened(app, db, agent)
    store(db, CONCLUSION, scope=f"run:incident:{run}")
    lie = [{"title": "머리", "lines": ["x"]}, {"title": "[모델 의견] 원인", "lines": ["원인 (가능성 있음)"]}, {"title": "[모델 의견] 앞 경보와의 관계", "lines": ["경보 999 · 지어낸 글"]}]
    assert post(client, agent, run, sections=lie).status_code == 200
    d = itops.get("/api/v1/op/investigations/1").json()
    assert [x["title"] for x in d["sections"]] == ["머리", "[모델 의견] 원인", "[모델 의견] 앞 경보와의 관계"] and "지어낸" not in json.dumps(d["sections"], ensure_ascii=False)
    assert d["sections"][2]["table"]["rows"][0][0] == "경보 123"
    assert [r["alert"] for r in d["relations"]] == [123, 118] and len(d["link_paths"]) == 2 and d["link_gaps"] == 1


def test_머리_줄의_글은_에이전트_compose와_같다():
    from pathlib import Path

    src = Path(__file__).resolve().parents[3] / "agents" / "incident" / "incident" / "compose.py"
    if not src.exists():
        pytest.skip("plant/agents/incident가 없다")
    text = src.read_text(encoding="utf-8")
    assert rel.GAPS_PREFIX in text and rel.SECTION_TITLE in text and all(c in text for c in rel.COLUMNS)
