"""(기법, 기록 요소) 짝 `[[pair]]`(eval/ROUND4.md): build 검사, pairs.json과 graph_hash, 짝이 없으면 바이트까지 같음,
조회의 우선순위와 상속, 뼈대 다시 만들기, 4차 채점(may)·차수 고르기·기준선 비교. 실제 질문·정답은 열지 않고 작은 픽스처로 본다."""

import hashlib
import json
from datetime import datetime

import pytest

from plantkb import build as buildmod
from plantkb import cli, evalgraph, mapskel
from plantkb.build import BuildError, build_pack
from plantkb.graph import Graph

from .conftest import CACHE
from .test_evalgraph import GS, QS, FakeIndex, collector_doc, small_graph

# 픽스처 STIX의 탐지 관계는 T1110 → DC0067 하나다(T1110.001은 상위에서 물려받고, T1686에는 탐지가 없다).
MAP = '[[component]]\nid = "DC0067"\nname = "Logon Session Creation"\nrecord = "로그인"\nnote = "성공 로그인"\n'
GRAPH_FILES = ("components.json", "edges.jsonl", "map.json", "mitigations.json")


def pair(t="T1110", c="DC0067", rec="통신", note="그 기법에서는 통신으로 본다"):
    return f'\n[[pair]]\ntechnique = "{t}"\ncomponent = "{c}"\nrecord = "{rec}"\nnote = "{note}"\n'


def _build(tmp_path, sources, lock, text, name):
    m = tmp_path / f"{name}.toml"
    m.write_text(text, encoding="utf-8")
    return build_pack(sources, CACHE, lock, out_dir=tmp_path / name, log=lambda *_: None, map_path=m)


def _ghash(d, names):
    return hashlib.sha256("".join(f"{n}:{hashlib.sha256((d / n).read_bytes()).hexdigest()}\n" for n in sorted(names)).encode()).hexdigest()


# ---------------------------------------------------------------- build 검사

@pytest.mark.parametrize("text, match", [
    (pair(t="T1110.001"), "직접 없다"),                 # 하위 기법은 상위에서 물려받는다 → 상위 번호로 적어야 한다
    (pair(t="T1686"), "직접 없다"),                     # 카드는 있지만 그 기록 요소로 탐지하지 않는다
    (pair(t="T9999"), "카드에 없다"),
    (pair(t="T1562.004"), "카드에 없다"),               # 옛 번호(리다이렉트)
    (pair(c="DC9999"), "관계에 없다"),
    (pair(rec="아무거나"), "record가 잘못됨"),
    (pair(rec=""), "record가 잘못됨"),                  # [[component]]와 달리 미정(빈 글)은 받지 않는다
    (pair() + pair(rec="로그"), "겹침"),
    (pair(t=""), "technique·component가 없다"),
    (pair(note="가" * 301), "300자"),
])
def test_짝_검사를_어기면_build가_실패한다(tmp_path, sources, lock, text, match):
    with pytest.raises(BuildError, match=match):
        _build(tmp_path, sources, lock, MAP + text, "bad")


def test_모든_허용_값을_받는다(tmp_path, sources, lock):
    for i, v in enumerate(("로그", "변경", "프로세스", "로그인", "통신", "반출", "없음")):
        _build(tmp_path, sources, lock, MAP + pair(rec=v), f"ok{i}")


def test_짝이_있으면_pairs_json을_싣고_graph_hash에_넣는다(tmp_path, sources, lock):
    a = _build(tmp_path, sources, lock, MAP, "a")
    b = _build(tmp_path, sources, lock, MAP + pair(), "b")
    pairs = json.loads((tmp_path / "b" / "pairs.json").read_text(encoding="utf-8"))
    assert pairs == [{"component": "DC0067", "note": "그 기법에서는 통신으로 본다", "record": "통신", "technique": "T1110"}]
    g = b["graph"]
    assert g["pairs"] == 1 and "pairs.json" in g["file_sha256"]
    assert g["graph_hash"] == _ghash(tmp_path / "b", (*GRAPH_FILES, "pairs.json")) != a["graph"]["graph_hash"]
    assert b["pack_hash"] == a["pack_hash"]                       # 카드의 해시는 그대로
    for n in GRAPH_FILES:                                         # 관계 파일 넷은 짝 표 없을 때와 같다(map.json도)
        assert (tmp_path / "a" / n).read_bytes() == (tmp_path / "b" / n).read_bytes()
    c = _build(tmp_path, sources, lock, MAP + pair(rec="로그"), "c")
    assert c["graph"]["graph_hash"] != g["graph_hash"]             # 짝의 값이 바뀌면 관계 해시도 바뀐다


def test_짝이_없으면_짝_기능_전과_바이트까지_같다(tmp_path, sources, lock):
    a = _build(tmp_path, sources, lock, MAP, "a")
    assert not (tmp_path / "a" / "pairs.json").exists() and "pairs" not in a["graph"]
    assert set(a["graph"]["file_sha256"]) == set(GRAPH_FILES)
    assert a["graph"]["graph_hash"] == _ghash(tmp_path / "a", GRAPH_FILES)  # 짝 기능 전의 식 그대로
    # 같은 폴더에 짝이 있는 판을 만들었다가 짝 없이 다시 만들어도 남는 것이 없다
    _build(tmp_path, sources, lock, MAP + pair(), "x")
    (tmp_path / "x.toml").write_text(MAP, encoding="utf-8")
    x = build_pack(sources, CACHE, lock, out_dir=tmp_path / "x", log=lambda *_: None, map_path=tmp_path / "x.toml")
    assert not (tmp_path / "x" / "pairs.json").exists()
    assert x["graph"]["graph_hash"] == a["graph"]["graph_hash"]
    for n in (*GRAPH_FILES, "cards.jsonl", "redirects.json", "manifest.json"):
        want = (tmp_path / "a" / n).read_bytes()
        got = (tmp_path / "x" / n).read_bytes()
        if n == "manifest.json":  # 짝 표 파일 이름이 달라도 내용이 같으면 map_sha256도 같다
            assert json.loads(got) == json.loads(want)
        assert got == want, n


# ---------------------------------------------------------------- 조회: 우선순위와 상속

def test_짝이_기록_요소_단위보다_앞서고_하위_기법은_상위의_짝을_쓴다(tmp_path, sources, lock):
    _build(tmp_path, sources, lock, MAP + pair(), "p")
    g = Graph.load(tmp_path / "p")
    x = g.related("T1110")["look_at"][0]
    assert (x["component"], x["record"], x["note"], x["by"]) == ("DC0067", "통신", "그 기법에서는 통신으로 본다", "pair")
    s = g.related("T1110.001")["look_at"][0]                       # 물려받을 때는 상위 번호(T1110)의 짝
    assert s["inherited"] is True and s["record"] == "통신" and s["by"] == "pair"
    assert g.related("T1900")["look_at"][0]["by"] == "pair"         # 옛 번호도 새 번호의 짝
    _build(tmp_path, sources, lock, MAP, "n")
    y = Graph.load(tmp_path / "n").related("T1110")["look_at"][0]
    assert y["record"] == "로그인" and "by" not in y                # 짝이 없으면 지금과 같은 줄(칸이 늘지 않는다)


def test_짝은_그_기법의_그_기록_요소에만_쓴다():
    base = small_graph()
    g = Graph(base.titles, base.redirects, [e for es in base.detects.values() for e in es] + [{"from": "T1110.001", "rel": "상위", "to": "T1110"}],
              base.components, {}, base.mapping,
              [{"technique": "T1046", "component": "DC0085", "record": "로그", "note": "n"}])
    look = {x["component"]: x for x in g.related("T1046")["look_at"]}
    assert look["DC0085"]["record"] == "로그" and look["DC0085"]["by"] == "pair"
    assert look["DC0078"]["record"] == "통신" and "by" not in look["DC0078"]   # 같은 기법의 다른 기록 요소는 기록 요소 단위 짝
    assert g.related("T1027")["look_at"][0]["record"] == "없음"               # 다른 기법은 그대로
    assert Graph(base.titles, {}, [], {}, {}, {}).pairs == {}                 # pairs를 주지 않아도 된다(옛 호출)


# ---------------------------------------------------------------- 뼈대 다시 만들기

def test_뼈대를_다시_만들어도_짝과_머리_주석과_적은_값을_지킨다(tmp_path, sources, lock, monkeypatch):
    real = buildmod.build_pack
    monkeypatch.setattr(buildmod, "build_pack", lambda **kw: real(sources, CACHE, lock, **kw))
    target = tmp_path / "kb-map.toml"
    head = "# 손으로 쓴 머리 주석\n#\n# 둘째 문단\n"
    target.write_text(head + "\n# 옛 설명  (기법 1개)\n" + MAP + "\n# ---- 짝\n" + pair(rec="변경", note='따옴표 \\"안\\" 글'), encoding="utf-8")
    assert mapskel.make_skeleton(target, force=False, log=lambda *_: None) == 1
    assert mapskel.make_skeleton(target, force=True, log=lambda *_: None) == 0
    text = target.read_text(encoding="utf-8")
    assert text.startswith(head) and "[[pair]]" in text and 'record = "로그인"' in text
    m = _build(tmp_path, sources, lock, text, "after")                 # 다시 만든 표로도 build가 되고 짝이 그대로다
    assert m["graph"]["pairs"] == 1
    assert json.loads((tmp_path / "after" / "pairs.json").read_text(encoding="utf-8"))[0]["note"] == '따옴표 "안" 글'
    again = tmp_path / "again.toml"                                    # 두 번 다시 만들어도 같다
    again.write_text(text, encoding="utf-8")
    mapskel.make_skeleton(again, force=True, log=lambda *_: None)
    assert again.read_text(encoding="utf-8") == text


def test_짝이_없으면_뼈대에_짝_구역을_만들지_않는다():
    out = mapskel.render([{"id": "DC0067", "name": "Logon", "description": "d", "techniques": 1}])
    assert "\n[[pair]]\n" not in out and out.startswith(mapskel.HEAD)
    assert mapskel.old_head("[[component]]\n") is None


# ---------------------------------------------------------------- 4차 채점

def test_may가_없으면_4차는_must만으로_더_나온_것을_틀림으로_센다():
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    m = evalgraph.measure(idx, small_graph(), evalgraph.collect_states(collector_doc()), QS, GS)
    per = {r["id"]: r for r in m["per"]}
    assert per["g1"]["graph_ok"] and not per["g1"]["graph_ok4"] and per["g1"]["graph_extra4"] == ["프로세스"]  # 프로세스가 더 나옴
    assert per["g2"]["graph_ok4"] and per["g3"]["graph_ok4"] and not per["g4"]["graph_ok4"]
    assert per["g4"]["graph_extra4"] == ["프로세스"]                  # 종류가 틀린 문제도 더 나온 것은 센다
    assert (m["graph_ok"], m["graph_ok4"], m["extra_n"], m["end_ok"], m["end_ok4"]) == (3, 2, 2, 3, 2)


def test_may에_든_종류는_더_나와도_맞음이다():
    gs = {**GS, "g1": {**GS["g1"], "may": ["프로세스"]}, "g3": {**GS["g3"], "may": ["로그"]}}
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    m = evalgraph.measure(idx, small_graph(), evalgraph.collect_states(collector_doc()), QS, gs)
    per = {r["id"]: r for r in m["per"]}
    assert per["g1"]["graph_ok4"] and per["g1"]["graph_extra4"] == [] and per["g1"]["graph_extra"] == ["프로세스"]  # 3차의 더 나옴 칸은 그대로
    assert per["g1"]["end_ok4"]
    assert (m["graph_ok"], m["graph_ok4"], m["extra_n"]) == (3, 3, 1)  # g4의 프로세스는 남는다
    # 4차 규칙은 3차 규칙에 더하는 것이다: 3차에서 틀리면 may가 있어도 틀림
    r = evalgraph.judge(small_graph(), evalgraph.collect_states(collector_doc()), QS[0], {**GS["g1"], "must": ["로그"], "may": ["통신", "프로세스"],
                                                                                        "states": {"로그": "수집안함"}}, "T1046")
    assert not r["kinds_ok"] and r["extra4"] == [] and not r["ok4"]


def _write_round(d, round_no, qs, gs):
    qn, gn = evalgraph.set_files(round_no)
    d.mkdir(parents=True, exist_ok=True)
    (d / qn).write_text("".join(f'[[q]]\nid = "{x["id"]}"\nhost = "{x["host"]}"\nko = "{x["ko"]}"\nen = "{x["en"]}"\n\n' for x in qs), encoding="utf-8")
    rows = []
    for x in gs.values():
        st = ", ".join(f"{json.dumps(k, ensure_ascii=False)} = {json.dumps(v, ensure_ascii=False)}" for k, v in x["states"].items())
        rows.append(f'[[g]]\nid = "{x["id"]}"\ntechniques = {json.dumps(x["techniques"])}\nmust = {json.dumps(x["must"], ensure_ascii=False)}\n'
                    f'may = {json.dumps(x.get("may", []), ensure_ascii=False)}\nstates = {{ {st} }}\n\n')
    (d / gn).write_text("".join(rows), encoding="utf-8")


def test_차수를_고르면_그_파일을_읽고_결과_파일_이름에_차수가_붙는다(tmp_path):
    assert evalgraph.set_files(3) == ("questions-graph.toml", "gold-graph.toml")
    assert evalgraph.set_files(4) == ("questions-graph4.toml", "gold-graph4.toml")
    ev = tmp_path / "eval"
    _write_round(ev, 4, QS, {**GS, "g1": {**GS["g1"], "may": ["프로세스"]}})
    with pytest.raises(evalgraph.EvalGraphError, match="questions-graph.toml"):  # 3차 파일은 없다
        evalgraph.load_set(ev)
    gj = tmp_path / "sysgraph.json"
    gj.write_text(json.dumps(collector_doc()), encoding="utf-8")
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    out = []
    evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, now=lambda: datetime(2026, 12, 18, 9, 0, 0),
                             index=idx, graph=small_graph(), round_no=4)
    res = json.loads((ev / "results" / "graph4-20261218-090000.json").read_text(encoding="utf-8"))
    assert res["round"] == 4 and res["files"] == ["questions-graph4.toml", "gold-graph4.toml"]
    assert (res["graph_ok4"], res["extra_n"]) == (3, 1) and "baseline" not in res
    assert any(x.startswith("  4차 규칙") for x in out)


def test_기준선_판과_나란히_잰다(tmp_path, sources, lock):
    ev = tmp_path / "eval"
    _write_round(ev, 3, QS, GS)
    gj = tmp_path / "sysgraph.json"
    gj.write_text(json.dumps(collector_doc()), encoding="utf-8")
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    base = small_graph()
    fixed = Graph(base.titles, {}, [e for es in base.detects.values() for e in es] + [{"from": "T1110.001", "rel": "상위", "to": "T1110"}],
                  base.components, {}, base.mapping, [{"technique": "T1046", "component": "DC0032", "record": "없음", "note": ""}])
    out = []
    evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, now=lambda: datetime(2026, 12, 18, 9, 0, 0),
                             index=idx, graph=fixed, baseline_graph=base, baseline_index=idx)
    res = json.loads((ev / "results" / "graph-20261218-090000.json").read_text(encoding="utf-8"))
    assert (res["graph_ok4"], res["extra_n"]) == (3, 0)              # 짝으로 프로세스를 뺀 판
    assert (res["baseline"]["graph_ok4"], res["baseline"]["extra_n"]) == (2, 2)
    assert res["graph_ok"] == res["baseline"]["graph_ok"] == 3
    assert any(x.startswith("나란히: 그래프 맞음(4차 규칙) 3 ↔ 기준선 2 · 더 나온 문제 0 ↔ 기준선 2") for x in out)
    # 폴더로 줄 때: 없는 폴더는 거절, 있으면 그 판의 manifest를 적는다
    with pytest.raises(evalgraph.EvalGraphError, match="기준선"):
        evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, index=idx, graph=fixed, baseline_pack=tmp_path / "없음")
    m = _build(tmp_path, sources, lock, MAP, "basepack")
    evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, now=lambda: datetime(2026, 12, 18, 9, 0, 1),
                             index=idx, graph=fixed, baseline_pack=tmp_path / "basepack", baseline_index=idx)
    res = json.loads((ev / "results" / "graph-20261218-090001.json").read_text(encoding="utf-8"))
    assert res["baseline"]["graph_hash"] == m["graph"]["graph_hash"] and res["baseline"]["pairs"] == 0


def test_명령줄의_build는_짝_표와_폴더를_고를_수_있다(tmp_path, sources, lock, monkeypatch):
    real = buildmod.build_pack
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return real(sources, CACHE, lock, **kw)

    monkeypatch.setattr(buildmod, "build_pack", fake)
    (tmp_path / "old.toml").write_text(MAP, encoding="utf-8")
    assert cli.main(["build", "--map", str(tmp_path / "old.toml"), "--out", str(tmp_path / "old")]) == 0
    assert seen["map_path"] == tmp_path / "old.toml" and (tmp_path / "old" / "map.json").exists()
