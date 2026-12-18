import json
import shutil

import pytest

from plantkb import stix
from plantkb.build import BuildError, build_pack
from plantkb.graph import Graph

from .conftest import CACHE


def _ap(i, aid, name, platforms=("Windows",), **kw):
    return {"type": "attack-pattern", "id": f"attack-pattern--{i}", "name": name, "description": name,
            "external_references": [{"source_name": "mitre-attack", "external_id": aid}], "x_mitre_platforms": list(platforms), **kw}


def _rel(i, t, s, d, **kw):
    return {"type": "relationship", "id": f"relationship--{i}", "relationship_type": t, "source_ref": s, "target_ref": d, **kw}


def _ext(aid):
    return [{"source_name": "mitre-attack", "external_id": aid}]


def _objs():
    o = [_ap("a", "T1", "A"), _ap("b", "T1.001", "B", x_mitre_is_subtechnique=True), _ap("c", "T2", "C"),
         _ap("old", "T9", "Old", revoked=True), _ap("cloud", "T8", "Cloud", platforms=("IaaS",))]
    o += [_rel("r1", "subtechnique-of", "attack-pattern--b", "attack-pattern--a"),
          _rel("r2", "detects", "x-mitre-detection-strategy--s1", "attack-pattern--a"),
          _rel("r3", "detects", "x-mitre-detection-strategy--s2", "attack-pattern--a"),
          _rel("r4", "detects", "x-mitre-detection-strategy--s1", "attack-pattern--old"),
          _rel("r5", "detects", "x-mitre-detection-strategy--s1", "attack-pattern--cloud"),
          _rel("r6", "mitigates", "course-of-action--m1", "attack-pattern--a"),
          _rel("r7", "mitigates", "course-of-action--m1", "attack-pattern--old"),
          _rel("r8", "mitigates", "course-of-action--m2", "attack-pattern--a"),
          _rel("r9", "mitigates", "course-of-action--m3", "attack-pattern--c", revoked=True)]
    o += [{"type": "x-mitre-detection-strategy", "id": "x-mitre-detection-strategy--s1", "name": "S1", "external_references": _ext("DET1"),
           "x_mitre_analytic_refs": ["x-mitre-analytic--n1", "x-mitre-analytic--n2", "x-mitre-analytic--nd"]},
          {"type": "x-mitre-detection-strategy", "id": "x-mitre-detection-strategy--s2", "name": "S2", "external_references": _ext("DET2"),
           "x_mitre_analytic_refs": ["x-mitre-analytic--n3"]},
          {"type": "x-mitre-analytic", "id": "x-mitre-analytic--n1", "external_references": _ext("AN1"), "x_mitre_platforms": ["Windows"],
           "x_mitre_log_source_references": [{"x_mitre_data_component_ref": "x-mitre-data-component--d1", "name": "L1", "channel": "c1"}]},
          {"type": "x-mitre-analytic", "id": "x-mitre-analytic--n2", "external_references": _ext("AN2"), "x_mitre_platforms": ["Linux"],
           "x_mitre_log_source_references": [{"x_mitre_data_component_ref": "x-mitre-data-component--d1", "name": "L1", "channel": "c1"},
                                             {"x_mitre_data_component_ref": "x-mitre-data-component--d1", "name": "L2", "channel": ""}]},
          {"type": "x-mitre-analytic", "id": "x-mitre-analytic--n3", "external_references": _ext("AN3"), "x_mitre_platforms": ["Windows"],
           "x_mitre_log_source_references": [{"x_mitre_data_component_ref": "x-mitre-data-component--d2", "name": "L3", "channel": "c"},
                                             {"x_mitre_data_component_ref": "x-mitre-data-component--dead", "name": "L4", "channel": "c"}]},
          {"type": "x-mitre-analytic", "id": "x-mitre-analytic--nd", "external_references": _ext("AN9"), "x_mitre_deprecated": True,
           "x_mitre_log_source_references": [{"x_mitre_data_component_ref": "x-mitre-data-component--d2", "name": "X", "channel": "x"}]},
          {"type": "x-mitre-data-component", "id": "x-mitre-data-component--d1", "name": "D1", "description": "첫째", "external_references": _ext("DC1")},
          {"type": "x-mitre-data-component", "id": "x-mitre-data-component--d2", "name": "D2", "external_references": _ext("DC2")},
          {"type": "x-mitre-data-component", "id": "x-mitre-data-component--dead", "name": "Dead", "x_mitre_deprecated": True, "external_references": _ext("DC3")},
          {"type": "course-of-action", "id": "course-of-action--m1", "name": "M1n", "external_references": _ext("M1")},
          {"type": "course-of-action", "id": "course-of-action--m2", "name": "Gone", "x_mitre_deprecated": True, "external_references": _ext("M2")},
          {"type": "course-of-action", "id": "course-of-action--m3", "name": "M3n", "external_references": _ext("M3")}]
    return o


def test_관계_추출():
    g = stix.extract_graph(_objs())
    assert g.techniques == {"T1", "T1.001", "T2"}
    assert {"from": "T1.001", "rel": "상위", "to": "T1"} in g.edges
    det = {(e["from"], e["to"]): e["via"] for e in g.edges if e["rel"] == "탐지"}
    assert set(det) == {("T1", "DC1"), ("T1", "DC2")}                 # 폐기된 기법·플랫폼 밖 기법·폐기된 기록 요소는 없다
    v = det[("T1", "DC1")]
    assert v["strategy"] == "DET1" and v["analytics"] == ["AN1", "AN2"] and v["platforms"] == ["Linux", "Windows"]
    assert v["log_sources"] == [{"name": "L1", "channel": "c1"}, {"name": "L2", "channel": ""}]
    assert det[("T1", "DC2")]["strategy"] == "DET2"
    assert det[("T1", "DC2")]["analytics"] == ["AN3"]                  # 폐기된 분석 AN9는 빠진다
    mit = [(e["from"], e["to"]) for e in g.edges if e["rel"] == "완화"]
    assert mit == [("M1", "T1")]                                      # 폐기된 대상·폐기된 완화책·폐기된 관계 제외
    assert set(g.mitigations) == {"M1"} and set(g.components) == {"DC1", "DC2"}


def test_log_sources는_열두_개까지():
    o = _objs()
    an = next(x for x in o if x["id"] == "x-mitre-analytic--n1")
    an["x_mitre_log_source_references"] = [{"x_mitre_data_component_ref": "x-mitre-data-component--d1", "name": f"L{i:02}", "channel": "c"}
                                           for i in range(30)]
    e = next(e for e in stix.extract_graph(o).edges if e["rel"] == "탐지" and e["to"] == "DC1")
    assert len(e["via"]["log_sources"]) == 12


MAP_OK = '[[component]]\nid = "DC0067"\nname = "Logon Session Creation"\nrecord = "로그인"\nnote = "성공 로그인"\n'


def _build(tmp_path, sources, lock, text, name="map"):
    m = tmp_path / f"{name}.toml"
    m.write_text(text, encoding="utf-8")
    return build_pack(sources, CACHE, lock, out_dir=tmp_path / name, log=lambda *_: None, map_path=m)


def test_짝_표_검사(tmp_path, sources, lock):
    with pytest.raises(BuildError, match="record"):
        _build(tmp_path, sources, lock, MAP_OK.replace("로그인", "아무거나"), "bad")
    with pytest.raises(BuildError, match="DC0067"):
        _build(tmp_path, sources, lock, '[[component]]\nid = "DC0001"\nname = "x"\nrecord = ""\nnote = ""\n', "miss")
    with pytest.raises(BuildError, match="짝 표가 없다"):
        build_pack(sources, CACHE, lock, out_dir=tmp_path / "none", log=lambda *_: None, map_path=tmp_path / "no.toml")
    m = _build(tmp_path, sources, lock, MAP_OK.replace('"로그인"', '""'), "empty")
    assert m["graph"]["unmapped"] == 1
    assert json.loads((tmp_path / "empty" / "map.json").read_text(encoding="utf-8"))[0]["record"] == "미정"
    for v in ("로그", "변경", "프로세스", "로그인", "통신", "반출", "없음"):
        _build(tmp_path, sources, lock, MAP_OK.replace("로그인", v), "ok")


def test_같은_원본이면_같은_graph_hash와_pack_hash_cards_불변(tmp_path, sources, lock, pack):
    a = _build(tmp_path, sources, lock, MAP_OK, "a")
    b = _build(tmp_path, sources, lock, MAP_OK, "b")
    assert a["graph"]["graph_hash"] == b["graph"]["graph_hash"]
    for n in ("edges.jsonl", "components.json", "mitigations.json", "map.json"):
        assert (tmp_path / "a" / n).read_bytes() == (tmp_path / "b" / n).read_bytes()
    # 관계와 짝 표가 있어도 카드·pack_hash는 짝 표 없이 만든 것과 같다
    assert a["pack_hash"] == pack[1]["pack_hash"]
    assert (tmp_path / "a" / "cards.jsonl").read_bytes() == (pack[0] / "cards.jsonl").read_bytes()
    assert (tmp_path / "a" / "redirects.json").read_bytes() == (pack[0] / "redirects.json").read_bytes()
    c = _build(tmp_path, sources, lock, MAP_OK.replace("로그인", "통신"), "c")
    assert c["graph"]["graph_hash"] != a["graph"]["graph_hash"] and c["pack_hash"] == a["pack_hash"]


def test_graph_조회(tmp_path, sources, lock):
    _build(tmp_path, sources, lock, MAP_OK, "g")
    g = Graph.load(tmp_path / "g")
    r = g.related("T1110")
    assert r["title"] == "Brute Force" and "parent" not in r
    assert r["look_at"][0]["component"] == "DC0067" and r["look_at"][0]["record"] == "로그인" and r["look_at"][0]["note"] == "성공 로그인"
    assert r["look_at"][0]["needs"] == "Logon Session Creation" and not r["look_at"][0].get("inherited")
    assert r["mitigations"] == [{"id": "M1032", "name": "Multi-factor Authentication"}]
    s = g.related("T1110.001")                                        # 탐지가 없어 상위에서 물려받음
    assert s["parent"] == "T1110" and s["look_at"][0]["component"] == "DC0067" and s["look_at"][0]["inherited"] is True
    assert g.related("T1562.004")["id"] == "T1686"                    # 옛 번호
    assert g.related("T0000") is None


def test_graph는_단독_파일이다():
    import ast
    from plantkb import graph
    tree = ast.parse(open(graph.__file__, encoding="utf-8").read())
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            assert n.level == 0 and n.module in ("__future__", "pathlib", "json"), n.module
        if isinstance(n, ast.Import):
            assert all(a.name in ("json", "pathlib") for a in n.names)
