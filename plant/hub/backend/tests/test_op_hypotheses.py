"""조사 기록의 "가설과 확인" (AI 19 6절): 구역과 화면 칸은 허브가 저장한 결론의 값이다."""

import json

import pytest

from plant_common import clock

from hub.modules.lg.models import LgInvestTurn
from hub.modules.op import hypotheses as hypo

from .test_investigate import agent, itops, opened, post  # noqa: F401

SCOPE = "run:incident:r1"


def item(h, n, state, record="로그인", host="app", **kw):
    return {"hypothesis": h, "id": f"{h}-{n}", "record": record, "tool": "rec_logins", "host": host, "needs": ["계정 인증"], "state": state, "refs": [], **kw}


CONCLUSION = {
    "cause": "원격 접속 계정 대입", "target": "app", "summary": "", "likelihood": "있음", "evidence": [], "evidence_dropped": 0, "likelihood_lowered": False, "unknowns": [], "steps": [],
    "hypotheses": [
        {"id": "H1", "name": "계정 대입 뒤 로그인", "nature": "침해", "host": "app", "card": "T1110", "verdict": "채택", "why": "실패 뒤 성공이 이어졌다", "link": None},
        {"id": "H2", "name": "점검 중 재시작", "nature": "장애·실수", "host": None, "card": None, "verdict": "버림", "why": "변경 기록이 없다", "link": None},
    ],
    "checklist": [item("H1", 1, "봤음", refs=["R1"]), item("H1", 2, "안 봄", record="프로세스"), item("H1", 3, "수집 안 함", record="통신"),
                  item("H2", 1, "봤음·비어 있음", record="변경"), item("H2", 2, "차단만", record="통신")],
    "check_gaps": 1, "rejected_unchecked": [],
    "rejected": [{"name": "정상 사용", "why": "시간대가 다르다"}],
}


def store(db, conclusion, scope=SCOPE):
    with db() as s:
        s.add(LgInvestTurn(scope=scope, turn_no=1, status="완료", provider="stub", model_id="x", calls="[]", shown="[]", in_tokens=0, out_tokens=0, rev=0,
                           created_at=clock.now(), conclusion=json.dumps(conclusion, ensure_ascii=False) if conclusion else None))


def sections(*titles):
    return [{"title": t, "lines": ["에이전트가 쓴 글"]} for t in titles]


def test_저장된_가설로_구역을_만든다(db):
    store(db, CONCLUSION)
    with db() as s:
        sec = hypo.section(hypo.stored_view(s, SCOPE))
    assert sec["title"] == "[모델 의견] 가설과 확인" and sec["model"] is True
    assert sec["lines"][0] == "H1 · 침해 · 계정 대입 뒤 로그인 → 채택 · 확인: 봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 1 · 까닭: 실패 뒤 성공이 이어졌다"
    assert sec["lines"][1] == "H2 · 장애·실수 · 점검 중 재시작 → 버림 · 확인: 봤음 0 · 비어 있음 1 · 안 봄 0 · 볼 수 없음 0 · 차단만 1 · 까닭: 변경 기록이 없다"
    assert sec["lines"][-1] == "· 버린 가설: 정상 사용: 시간대가 다르다"
    assert "http" not in json.dumps(sec)


def test_에이전트가_올린_구역은_버리고_허브_값으로_바꾼다_구역_수는_같다(db):
    store(db, CONCLUSION)
    up = [*sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정"), {"title": "[모델 의견] 가설과 확인", "lines": ["H1 · 거짓 · 지어낸 글"]}, *sections("시간 순서")]
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, up)
    assert len(out) == len(up) and [x["title"] for x in out].count("[모델 의견] 가설과 확인") == 1
    assert "지어낸" not in json.dumps(out, ensure_ascii=False) and out[3]["lines"][0].startswith("H1 · 침해")


def test_버린_가설_구역은_가설과_확인으로_합친다(db):
    store(db, CONCLUSION)
    up = sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", "[모델 의견] 버린 가설", "시간 순서")
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, up)
    assert [x["title"] for x in out] == ["머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", "[모델 의견] 가설과 확인", "시간 순서"]


def test_에이전트가_빠뜨리면_조사_과정_뒤에_넣고_열두_구역이면_넣지_않는다(db):
    store(db, CONCLUSION)
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", "시간 순서"))
        full = hypo.enforce_section(s, SCOPE, sections("머리", "[모델 의견] 원인", "[모델 의견] 조사 과정", *[f"규칙{i}" for i in range(9)]))
    assert out[3]["title"] == "[모델 의견] 가설과 확인" and len(out) == 5
    assert len(full) == 12 and all(x["title"] != "[모델 의견] 가설과 확인" for x in full)


def test_가설_칸이_없으면_지금과_같다(db):
    store(db, {"cause": "원인", "likelihood": "있음", "rejected": [{"name": "a", "why": "b"}]})
    up = sections("머리", "[모델 의견] 버린 가설")
    with db() as s:
        assert hypo.stored_view(s, SCOPE) is None and hypo.enforce_section(s, SCOPE, up) == up
        assert hypo.screen_fields(s, SCOPE) == {"hypotheses": [], "checklist": [], "check_gaps": 0, "rejected_unchecked": []}


def test_가설_칸이_없는데_에이전트가_올린_가설과_확인은_버린다(db):
    store(db, {"cause": "원인", "likelihood": "있음"})
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, sections("머리", "[모델 의견] 가설과 확인", "[모델 의견] 버린 가설"))
    assert [x["title"] for x in out] == ["머리", "[모델 의견] 버린 가설"]


def test_화면_칸은_저장된_결론의_값이다(db):
    store(db, {**CONCLUSION, "check_gaps": 1, "rejected_unchecked": ["H2", "H9"]})
    with db() as s:
        f = hypo.screen_fields(s, SCOPE)
    assert [h["id"] for h in f["hypotheses"]] == ["H1", "H2"] and f["check_gaps"] == 1 and f["rejected_unchecked"] == ["H2"]
    assert f["hypotheses"][0]["counts"] == {"seen": 1, "empty": 0, "unseen": 1, "unseeable": 1, "blocked_only": 0}
    assert [i["id"] for i in f["checklist"]] == ["H1-1", "H1-2", "H1-3", "H2-1", "H2-2"] and f["checklist"][0]["refs"] == ["R1"]


@pytest.mark.parametrize("bad", [{"id": "H1", "name": "x", "verdict": "맞음"}, {"id": "", "name": "x", "verdict": "채택"}, {"id": "H1", "name": "", "verdict": "채택"}, "H1"])
def test_모양이_틀린_가설은_뺀다(db, bad):
    store(db, {**CONCLUSION, "hypotheses": [bad, CONCLUSION["hypotheses"][1]], "checklist": [{"hypothesis": "H2", "id": "H2-1", "state": "아무거나"}]})
    with db() as s:
        v = hypo.stored_view(s, SCOPE)
    assert [h["id"] for h in v["hypotheses"]] == ["H2"] and v["checklist"] == []


def test_제출한_본문과_상세_화면은_허브가_저장한_결론을_따른다(app, db, client, agent, itops):

    run = opened(app, db, agent)
    store(db, CONCLUSION, scope=f"run:incident:{run}")
    lie = [{"title": "머리", "lines": ["x"]}, {"title": "[모델 의견] 원인", "lines": ["원인 (가능성 있음)"]}, {"title": "[모델 의견] 가설과 확인", "lines": ["H1 · 거짓 · 지어낸 글"]}]
    assert post(client, agent, run, sections=lie).status_code == 200
    d = itops.get("/api/v1/op/investigations/1").json()
    titles = [x["title"] for x in d["sections"]]
    assert titles == ["머리", "[모델 의견] 원인", "[모델 의견] 가설과 확인"] and "지어낸" not in json.dumps(d["sections"], ensure_ascii=False)
    assert [h["id"] for h in d["hypotheses"]] == ["H1", "H2"] and d["check_gaps"] == 1 and len(d["checklist"]) == 5 and d["rejected_unchecked"] == []


# ---------------------------------------------------------------- 머리 구역의 "허브 확인" 줄 (2026-12-18 검토로 더함)


def test_머리의_허브_확인_줄은_허브가_저장한_결론으로_다시_쓴다(db):
    store(db, {**CONCLUSION, "check_gaps": 2})
    head = {"title": "머리", "lines": ["경보 1건", hypo.GAPS_LINE.format(n=9), hypo.NO_HYPO_LINE, "허브 확인: 경보 앞뒤 변경 가운데 없음."]}
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, [head, *sections("[모델 의견] 원인")])
    assert out[0]["lines"] == ["경보 1건", "허브 확인: 경보 앞뒤 변경 가운데 없음.", "허브 확인: 채택한 가설의 확인 목록 가운데 보지 않은 것 2개"]


def test_보지_않은_것이_없으면_에이전트가_쓴_줄도_지운다(db):
    store(db, {**CONCLUSION, "check_gaps": 0})
    head = {"title": "머리", "lines": ["경보 1건", hypo.GAPS_LINE.format(n=1)]}
    with db() as s:
        assert hypo.enforce_section(s, SCOPE, [head])[0]["lines"] == ["경보 1건"]


def test_가설_없이_낸_결론은_허브가_한_줄을_넣는다(db):
    store(db, {**CONCLUSION, "hypotheses": [], "checklist": [], "check_gaps": 0, "no_hypotheses": True})
    with db() as s:
        out = hypo.enforce_section(s, SCOPE, [{"title": "머리", "lines": ["경보 1건"]}, *sections("[모델 의견] 버린 가설")])
    assert out[0]["lines"] == ["경보 1건", "허브 확인: 가설을 세우지 않고 낸 결론이다."]
    assert [x["title"] for x in out] == ["머리", "[모델 의견] 버린 가설"]  # 가설이 없으면 구역은 지금처럼 둔다


def test_머리_줄의_글은_에이전트_compose와_같다():
    from pathlib import Path

    src = Path(__file__).resolve().parents[3] / "agents" / "incident" / "incident" / "compose.py"
    if not src.exists():
        pytest.skip("plant/agents/incident가 없다")
    text = src.read_text(encoding="utf-8")
    assert hypo.GAPS_LINE.replace("{n}", "{done['check_gaps']}") in text
    assert f'"{hypo.NO_HYPO_LINE}"' in text
