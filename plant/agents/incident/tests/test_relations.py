"""잇는 길 확인(AI 20 6절)의 에이전트 쪽: 허브가 준 관계·길 목록을 모양만 맞춰 조사 기록에 옮긴다. 판단하지 않는다.

허브가 저장한 값으로 구역을 다시 쓰는 쪽은 허브의 `test_op_relations.py`가 맡는다.
"""

from pathlib import Path

from incident import compose
from incident.investigate import _conclusion

from .test_fix_columns import go
from .test_hypotheses import HYPO
from .test_investigate_loop import PMS, InvHub, asks, call, concludes, titles, within_hub_limits


def it(host, record, state):
    return {"host": host, "record": record, "tool": "rec_logins", "state": state, "refs": []}


REL = {"relations": [{"alert": 123, "verdict": "판단 못함", "refs": [], "why": "잇는 기록을 찾지 못했다", "refs_dropped": 0},
                     {"alert": 118, "verdict": "이어짐", "refs": ["RL1", "RL2"], "why": "같은 계정이 두 서버에 있다", "refs_dropped": 0}],
       "link_paths": [{"alert": 123, "from": "fw", "to": "pms", "paths": [["fw", "pms"]], "items": [it("fw", "통신", "봤음"), it("fw", "로그", "안 봄"), it("pms", "로그인", "모름")]},
                      {"alert": 118, "from": "db", "to": "pms", "paths": [["db", "pms"]], "items": [it("db", "통신", "봤음·비어 있음"), it("pms", "통신", "차단만")]}],
       "link_gaps": 1, "reasked": True}


def test_칸이_없으면_글이_지금과_같다():
    h0 = InvHub(PMS, [asks(call(1)), concludes()])
    base = go(h0)
    h = InvHub(PMS, [asks(call(1)), concludes()])
    assert go(h).sections == base.sections and h.posted == h0.posted
    assert "relations" not in _conclusion(concludes()["conclusion"]) and compose.relations_section({}) is None and compose.hub_notes({"reasked": True, "link_gaps": 2}) == []


def test_관계_구역은_가설과_확인_다음에_표로_둔다():
    out = go(InvHub(PMS, [asks(call(1)), concludes(**HYPO, **REL)]))
    t = titles(out)
    assert t[3:5] == ["[모델 의견] 가설과 확인", "[모델 의견] 앞 경보와의 관계"] and len(t) <= 12
    sec = out.sections[4]
    assert sec["table"]["columns"] == ["경보", "판정", "잇는 기록", "길 위의 기록", "까닭"] and sec["model"] is True
    assert sec["table"]["rows"][0] == ["경보 123", "판단 못함", "-", "봤음 1 · 비어 있음 0 · 안 봄 1 · 볼 수 없음 1", "잇는 기록을 찾지 못했다"]
    assert sec["table"]["rows"][1] == ["경보 118", "이어짐", "RL1, RL2", "봤음 0 · 비어 있음 1 · 안 봄 0 · 볼 수 없음 0 · 차단만 1", "같은 계정이 두 서버에 있다"]
    assert "허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개" in out.sections[0]["lines"]


def test_허브_제한_안이다():
    h = InvHub(PMS, [asks(call(1)), concludes(**HYPO, **REL)])
    go(h)
    assert "http" not in str(h.posted["sections"][4])
    within_hub_limits(h.posted)


def test_머리_줄은_되물었고_판단_못함에_안_봄이_남았을_때만():
    ok = {**REL, "reasked": True}
    assert compose.hub_notes(ok) == ["허브 확인: 앞 경보와의 길에서 보지 않은 기록 1개"]
    assert compose.hub_notes({**ok, "reasked": False}) == [] and compose.hub_notes({**ok, "link_gaps": 0}) == []
    assert compose.hub_notes({**ok, "relations": [{**ok["relations"][0], "verdict": "별개"}, ok["relations"][1]]}) == []


def test_허브가_준_칸의_모양을_맞춘다():
    got = _conclusion(concludes(**REL)["conclusion"])
    assert [r["alert"] for r in got["relations"]] == [123, 118] and got["link_gaps"] == 1 and len(got["link_paths"]) == 2
    bad = _conclusion(concludes(relations=["x", {"alert": "5", "verdict": "별개"}, {"alert": 7, "verdict": "별개", "refs": [1, "R1"]}], link_paths=[{"alert": None}, "y"], link_gaps="많음")["conclusion"])
    assert [r["alert"] for r in bad["relations"]] == [7] and bad["relations"][0]["refs"] == ["R1"] and bad["link_paths"] == [] and bad["link_gaps"] == 0


def test_허브_글과_같은_글이다():
    hub = Path(__file__).resolve().parents[3] / "hub" / "backend" / "hub" / "modules" / "op" / "relations.py"
    if not hub.exists():
        return
    text = hub.read_text(encoding="utf-8")
    sec = compose.relations_section(_conclusion(concludes(**REL)["conclusion"]))
    assert f'SECTION_TITLE = "{sec["title"]}"' in text and f"COLUMNS = {sec['table']['columns']!r}".replace("'", '"') in text
    line = compose.hub_notes(REL)[0]
    assert f'GAPS_PREFIX = "{line.rsplit(" ", 1)[0]}"' in text and 'GAPS_LINE = GAPS_PREFIX + " {n}개"' in text
