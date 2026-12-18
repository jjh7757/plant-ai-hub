"""그래프 연결 시험 실행기(`plantkb eval-graph`, eval/ROUND3.md). 실제 질문·정답은 열지 않고 이 파일의 작은 픽스처로 본다."""

import json
from datetime import datetime

import pytest

from plantkb import cli, evalgraph
from plantkb.graph import Graph

# 수집기 시험(plant/ops/collector/tests/test_graph.py)의 pc·app 값
PC = {"로그": "수집안함", "변경": "수집안함", "프로세스": "수집안함", "로그인": "수집안함", "통신": "차단만", "반출": "해당없음"}
APP = {"로그": "수집", "변경": "수집", "프로세스": "수집", "로그인": "수집안함", "통신": "차단만", "반출": "해당없음"}


def _c(frm, kind, state):
    return {"type": "수집", "from": frm, "kind": kind, "state": state, "basis": "수집설정"}


def collector_doc():
    """수집기가 만드는 꼴: 서버마다 여섯 종류가 다 있다."""
    nodes = [{"id": "host:pc", "type": "서버", "name": "pc"}, {"id": "host:app", "type": "서버", "name": "app"}]
    return {"graph_hash": "f" * 64, "nodes": nodes, "edges": [_c("host:pc", k, v) for k, v in PC.items()] + [_c("host:app", k, v) for k, v in APP.items()]}


def partial_doc():
    """종류가 빠진 판: 허브의 `collect_states`와 같은 규칙으로 채운다(서비스의 수집은 서버의 것, 통신은 방화벽 값, 반출은 해당없음)."""
    nodes = [{"id": "host:pc", "type": "서버", "name": "pc"}, {"id": "host:app", "type": "서버", "name": "app"},
             {"id": "svc:app/x", "type": "서비스", "name": "x", "host": "app"}, {"id": "sys:erp", "type": "업무시스템", "name": "erp"}]
    edges = [_c("host:app", "로그", "수집안함"), _c("svc:app/x", "로그", "수집"), _c("host:app", "프로세스", "수집"),
             {"type": "돈다", "from": "sys:erp", "to": "host:app"}, _c("sys:erp", "변경", "수집"), _c("host:fw", "통신", "차단만")]
    return {"nodes": nodes, "edges": edges}


def test_수집_상태는_수집기_시험의_pc_app_값과_같다():
    assert evalgraph.collect_states(collector_doc()) == {"pc": PC, "app": APP}
    assert evalgraph.collect_states(partial_doc())["pc"] == PC
    assert evalgraph.collect_states(partial_doc())["app"] == APP


def test_구성_정보가_없으면_모름():
    t = evalgraph.collect_states(None)
    assert t == {} and evalgraph.state_of(t, "pc", "통신") == "모름"
    assert evalgraph.state_of(evalgraph.collect_states(collector_doc()), "없는서버", "로그") == "모름"


def small_graph():
    titles = {"T1046": "Network Service Discovery", "T1110": "Brute Force", "T1110.001": "Password Guessing", "T1027": "Obfuscated Files"}
    det = lambda t, dc: {"from": t, "rel": "탐지", "to": dc, "via": {"strategy": "DET1", "platforms": ["Linux"], "log_sources": []}}  # noqa: E731
    edges = [det("T1046", "DC0078"), det("T1046", "DC0032"), det("T1046", "DC0085"), det("T1110", "DC0002"),
             {"from": "T1110.001", "rel": "상위", "to": "T1110"}, det("T1027", "DC0039")]
    comps = {i: {"id": i, "name": i} for i in ("DC0078", "DC0032", "DC0085", "DC0002", "DC0039")}
    mp = {"DC0078": {"record": "통신"}, "DC0032": {"record": "프로세스"}, "DC0085": {"record": "없음"}, "DC0002": {"record": "로그인"},
          "DC0039": {"record": "없음"}}
    return Graph(titles, {}, edges, comps, {}, mp)


class FakeIndex:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def search(self, query, area=None, top_k=5, min_score=None):
        self.calls.append((query, area, top_k, min_score))
        return [{"id": i, "score": 10.0} for i in self.answers.get(query, [])]


QS = [{"id": "g1", "host": "pc", "ko": "…", "en": "port scan"}, {"id": "g2", "host": "app", "ko": "…", "en": "password guessing"},
      {"id": "g3", "host": "pc", "ko": "…", "en": "obfuscated"}, {"id": "g4", "host": "app", "ko": "…", "en": "nothing"}]
GS = {"g1": {"id": "g1", "techniques": ["T1046"], "must": ["통신"], "states": {"통신": "차단만"}},
      "g2": {"id": "g2", "techniques": ["T1110.001", "T1110"], "must": ["로그인"], "states": {"로그인": "수집안함"}},
      "g3": {"id": "g3", "techniques": ["T1027"], "must": [], "states": {}, "why_none": "파일 내용은 모으지 않는다"},
      "g4": {"id": "g4", "techniques": ["T1046"], "must": ["통신", "로그"], "states": {"통신": "차단만", "로그": "수집안함"}}}


def test_재는_값():
    idx = FakeIndex({"port scan": ["T1018", "T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    m = evalgraph.measure(idx, small_graph(), evalgraph.collect_states(collector_doc()), QS, GS)
    assert idx.calls[0] == ("port scan", "보안", 5, 9.0)
    per = {r["id"]: r for r in m["per"]}
    assert per["g1"]["search_hit"] == "T1046" and per["g1"]["graph_ok"] and per["g1"]["end_ok"]
    assert per["g1"]["graph_kinds"] == ["통신", "프로세스"] and per["g1"]["graph_extra"] == ["프로세스"]  # 더 나온 종류도 적는다
    # 하위 기법은 상위의 탐지를 물려받는다. 찾기는 둘째 번호(T1110)로 맞음, 끝까지도 그 번호로 다시 잰다
    assert per["g2"]["graph_ok"] and per["g2"]["search_hit"] == "T1110" and per["g2"]["end_ok"]
    assert per["g3"]["graph_ok"] and per["g3"]["graph_kinds"] == []  # 우리 기록으로는 볼 수 없다
    # 로그는 T1046의 종류에 없다 → 기록 종류 틀림, 찾기도 틀림(끝까지는 틀림)
    assert not per["g4"]["graph_kinds_ok"] and not per["g4"]["search_ok"] and not per["g4"]["end_ok"] and "기록 종류" in per["g4"]["graph_why"]
    assert (m["search_ok"], m["kinds_ok"], m["graph_ok"], m["end_ok"]) == (3, 3, 3, 3)


def test_상태가_다르면_틀림이고_구성_정보가_없으면_모름으로_틀림():
    g = {**GS["g1"], "states": {"통신": "수집"}}
    r = evalgraph.judge(small_graph(), evalgraph.collect_states(collector_doc()), QS[0], g, "T1046")
    assert r["kinds_ok"] and not r["states_ok"] and "통신 나옴 차단만 정답 수집" in r["why"]
    r = evalgraph.judge(small_graph(), evalgraph.collect_states(None), QS[0], GS["g1"], "T1046")
    assert r["states"] == {"통신": "모름"} and not r["states_ok"]
    assert evalgraph.judge(small_graph(), {}, QS[0], {**GS["g1"], "must": ["통신"], "states": ["차단만"]}, "T1046")["states"] == {"통신": "모름"}


def _write_set(d):
    d.mkdir(parents=True, exist_ok=True)
    q = "".join(f'[[q]]\nid = "{x["id"]}"\nhost = "{x["host"]}"\nko = "{x["ko"]}"\nen = "{x["en"]}"\n\n' for x in QS)
    (d / "questions-graph.toml").write_text(q, encoding="utf-8")
    g = "".join(f'[[g]]\nid = "{x["id"]}"\ntechniques = {json.dumps(x["techniques"])}\nmust = {json.dumps(x["must"], ensure_ascii=False)}\n'
                f'states = {{ {", ".join(f"{json.dumps(k, ensure_ascii=False)} = {json.dumps(v, ensure_ascii=False)}" for k, v in x["states"].items())} }}\n\n' for x in GS.values())
    (d / "gold-graph.toml").write_text(g, encoding="utf-8")


def test_final이_없으면_돌지_않는다(tmp_path):
    with pytest.raises(evalgraph.EvalGraphError, match="--final"):
        evalgraph.run_eval_graph(None, final=False, eval_dir=tmp_path)
    p = tmp_path / "g.json"
    p.write_text("{}", encoding="utf-8")
    assert cli.main(["eval-graph", "--graph-json", str(p)]) == 1


def test_결과_파일과_화면_요약(tmp_path):
    ev = tmp_path / "eval"
    _write_set(ev)
    gj = tmp_path / "sysgraph.json"
    gj.write_text(json.dumps(collector_doc()), encoding="utf-8")
    out = []
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": [], "nothing": []})
    assert evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, now=lambda: datetime(2026, 12, 18, 9, 0, 0),
                                    index=idx, graph=small_graph()) == 0
    res = json.loads((ev / "results" / "graph-20261218-090000.json").read_text(encoding="utf-8"))
    assert res["graph_ok"] == 3 and res["sysgraph_hash"] == "f" * 64 and len(res["per"]) == 4
    assert out[0].startswith("질문 4개 · 기법 찾기 2") and len([x for x in out if x.startswith("  g")]) == 4
    assert "까닭:" in next(x for x in out if x.startswith("  g4"))
