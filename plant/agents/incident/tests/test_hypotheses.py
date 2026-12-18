"""가설 중심 조사(AI 19 순서 4)의 에이전트 쪽: 허브가 준 가설·확인 목록을 모양만 맞춰 조사 기록에 옮긴다. 판단하지 않는다.

허브는 가짜다. 허브가 저장한 값으로 구역을 다시 쓰는 쪽은 허브의 `test_op_hypotheses.py`가 맡는다.
"""

from incident import compose
from incident.investigate import _conclusion

from .test_fix_columns import go
from .test_investigate_loop import PMS, InvHub, asks, call, concludes, titles, within_hub_limits


def it(h, n, state, record="로그인", **kw):
    return {"hypothesis": h, "id": f"{h}-{n}", "record": record, "tool": "rec_logins", "host": "pms", "needs": ["계정 인증"], "state": state, "refs": [], **kw}


HYPO = {"hypotheses": [{"id": "H1", "name": "디스크가 차서 종료", "nature": "장애·실수", "host": "pms", "card": None, "verdict": "채택", "why": "쓰기 오류가 반복됐다", "link": None},
                       {"id": "H2", "name": "계정 대입", "nature": "침해", "host": "pms", "card": "T1110", "verdict": "버림", "why": "로그인 실패가 없다", "link": None}],
        "checklist": [it("H1", 1, "봤음", refs=["RL1"]), it("H1", 2, "안 봄", record="변경"), it("H1", 3, "수집 안 함", record="통신"), it("H1", 4, "모름", record="프로세스"),
                      it("H2", 1, "봤음·비어 있음"), it("H2", 2, "차단만", record="통신")],
        "check_gaps": 1, "rejected_unchecked": []}


def test_칸이_없으면_글이_지금과_같다():
    h0 = InvHub(PMS, [asks(call(1)), concludes()])
    base = go(h0)
    h = InvHub(PMS, [asks(call(1)), concludes()])
    assert go(h).sections == base.sections and h.posted == h0.posted
    assert "hypotheses" not in _conclusion(concludes()["conclusion"])
    assert titles(base)[3] == "[모델 의견] 버린 가설"


def test_가설_칸이_있으면_버린_가설_자리에_가설과_확인_구역을_둔다():
    out = go(InvHub(PMS, [asks(call(1)), concludes(**HYPO)]))
    t = titles(out)
    assert t[:4] == ["pms: 서비스 응답 중단", "[모델 의견] 원인", "[모델 의견] 조사 과정", "[모델 의견] 가설과 확인"] and "[모델 의견] 버린 가설" not in t and len(t) == 8
    sec = out.sections[3]
    assert sec["lines"][0] == "H1 · 장애·실수 · 디스크가 차서 종료 → 채택 · 확인: 봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 2 · 까닭: 쓰기 오류가 반복됐다"
    assert sec["lines"][1] == "H2 · 침해 · 계정 대입 → 버림 · 확인: 봤음 0 · 비어 있음 1 · 안 봄 0 · 볼 수 없음 0 · 차단만 1 · 까닭: 로그인 실패가 없다"
    assert sec["lines"][-1] == "· 버린 가설: 서버 중단: 같은 서버의 다른 서비스는 응답했다" and sec["model"] is True
    assert "허브 확인: 채택한 가설의 확인 목록 가운데 보지 않은 것 1개" in out.sections[0]["lines"]


def test_보지_않은_것이_없으면_머리_줄이_없다():
    out = go(InvHub(PMS, [asks(call(1)), concludes(**{**HYPO, "check_gaps": 0})]))
    assert not any("보지 않은 것" in x for x in out.sections[0]["lines"])


def test_링크와_주소를_넣지_않고_허브_제한_안이다():
    h = InvHub(PMS, [asks(call(1)), concludes(**HYPO)])
    go(h)
    assert "http" not in str(h.posted["sections"]) and "T1110" not in str(h.posted["sections"][3])
    within_hub_limits(h.posted)


def test_허브가_준_칸의_모양을_맞춘다():
    got = _conclusion(concludes(**HYPO)["conclusion"])
    assert [h["id"] for h in got["hypotheses"]] == ["H1", "H2"] and got["check_gaps"] == 1 and len(got["checklist"]) == 6
    bad = _conclusion(concludes(hypotheses=["H1", {"id": "", "name": "x"}, {"id": "H3", "name": "가설"}], checklist=[{"id": "x"}, "y"], check_gaps="많음", rejected_unchecked=[1, "H3"])["conclusion"])
    assert [h["id"] for h in bad["hypotheses"]] == ["H3"] and bad["checklist"] == [] and bad["check_gaps"] == 0 and bad["rejected_unchecked"] == ["H3"]


def test_가설이_빈_목록이면_버린_가설_구역을_지금처럼_쓴다():
    out = go(InvHub(PMS, [asks(call(1)), concludes(hypotheses=[], checklist=[])]))
    assert titles(out)[3] == "[모델 의견] 버린 가설" and compose.hypotheses_section({"hypotheses": [], "rejected": []}) is None


def test_확인하지_않고_버린_가설은_한_줄로_알린다():
    c = _conclusion(concludes(**{**HYPO, "rejected_unchecked": ["H2"]})["conclusion"])
    assert "· 하나도 확인하지 않고 버린 가설: H2" in compose.hypotheses_section(c)["lines"]


def test_가설_없이_낸_결론은_머리에_허브_확인_줄을_둔다():
    out = go(InvHub(PMS, [asks(call(1)), concludes(hypotheses=[], checklist=[], check_gaps=0, rejected_unchecked=[], no_hypotheses=True)]))
    assert "허브 확인: 가설을 세우지 않고 낸 결론이다." in out.sections[0]["lines"]
    assert _conclusion(concludes(hypotheses=[], no_hypotheses=True)["conclusion"])["no_hypotheses"] is True
    assert "no_hypotheses" not in _conclusion(concludes(hypotheses=[])["conclusion"])
    assert compose.hub_notes({"no_hypotheses": False, "check_gaps": 0}) == []
