"""수집 방법 조건 `method`(eval/ROUND5.md): build 검사, map.json·pairs.json에 싣기와 칸이 없을 때 바이트까지 같음, 뼈대가 지킴,
조회의 조건 판단, 구성 정보의 서버별 수집 방법, 서버를 넣은 채점과 변경 판정, 여러 기준선. 실제 질문·정답은 열지 않고 작은 픽스처로 본다."""

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from plantkb import build as buildmod
from plantkb import cli, evalgraph, mapskel
from plantkb.build import METHODS, BuildError, build_pack
from plantkb.graph import NO_METHOD, Graph

from .conftest import CACHE
from .test_evalgraph import FakeIndex
from .test_pairs import GRAPH_FILES, MAP, _build, _ghash, _write_round, pair

COLLECTOR = Path(__file__).resolve().parents[3] / "ops" / "collector" / "plantcollect" / "graph.py"


def comp(rec="로그인", method=None, note="성공 로그인"):
    m = f'method = "{method}"\n' if method is not None else ""
    return f'[[component]]\nid = "DC0067"\nname = "Logon Session Creation"\nrecord = "{rec}"\n{m}note = "{note}"\n'


def pair_m(method, rec="변경"):
    return f'\n[[pair]]\ntechnique = "T1110"\ncomponent = "DC0067"\nrecord = "{rec}"\nmethod = "{method}"\nnote = "n"\n'


# ---------------------------------------------------------------- 허용 낱말은 수집기의 것

def test_허용_낱말은_수집기가_기록_종류마다_쓰는_방법과_같다():
    if not COLLECTOR.exists():
        pytest.skip("plant/ops/collector가 없다")
    src = COLLECTOR.read_text(encoding="utf-8")
    got: dict[str, set[str]] = {}
    for kind, method in re.findall(r'mark\([^,()]+(?:\([^()]*\))?,\s*"([^"]+)",\s*"([^"]+)"\)', src):
        got.setdefault(kind, set()).add(method)
    assert got == {k: set(v) for k, v in METHODS.items()}


# ---------------------------------------------------------------- build 검사

@pytest.mark.parametrize("text, match", [
    (comp(rec="없음", method="설정파일"), "method를 쓸 수 없다"),          # 볼 기록이 없는 줄에는 조건이 뜻이 없다
    (comp(rec="", method="컨테이너로그"), "method를 쓸 수 없다"),           # 미정(빈 글)
    (comp(method="아무거나"), "method가 잘못됨"),
    (comp(method="설정파일"), "method가 잘못됨"),                          # 로그인 기록에는 쓰지 않는 방법
    (comp(method=""), "비었다"),
    (comp().replace('note =', 'method = 3\nnote ='), "글이 아니거나"),
    (comp() + pair_m("컨테이너로그"), r"\[\[pair\]\] T1110·DC0067의 method가 잘못됨"),  # 짝도 같은 검사(변경에 컨테이너로그는 없다)
    (comp() + pair_m("설정파일", rec="없음"), "method를 쓸 수 없다"),
])
def test_method_검사를_어기면_build가_실패한다(tmp_path, sources, lock, text, match):
    with pytest.raises(BuildError, match=match):
        _build(tmp_path, sources, lock, text, "bad")


def test_method는_적힌_줄에만_실리고_관계_해시에_든다(tmp_path, sources, lock):
    a = _build(tmp_path, sources, lock, MAP, "a")
    b = _build(tmp_path, sources, lock, comp(method="DB이력"), "b")
    mp = json.loads((tmp_path / "b" / "map.json").read_text(encoding="utf-8"))
    assert mp == [{"id": "DC0067", "method": "DB이력", "name": "Logon Session Creation", "note": "성공 로그인", "record": "로그인"}]
    assert b["graph"]["graph_hash"] != a["graph"]["graph_hash"] and b["pack_hash"] == a["pack_hash"]
    assert b["graph"]["graph_hash"] == _ghash(tmp_path / "b", GRAPH_FILES) and "pairs" not in b["graph"]  # 짝이 없으면 pairs.json은 그대로 없다
    assert not (tmp_path / "b" / "pairs.json").exists()
    c = _build(tmp_path, sources, lock, comp() + pair_m("설정파일"), "c")
    assert json.loads((tmp_path / "c" / "pairs.json").read_text(encoding="utf-8")) == [
        {"component": "DC0067", "method": "설정파일", "note": "n", "record": "변경", "technique": "T1110"}]
    assert "method" not in json.loads((tmp_path / "c" / "map.json").read_text(encoding="utf-8"))[0] and c["graph"]["pairs"] == 1


def test_method가_없으면_칸이_생기기_전과_바이트까지_같다(tmp_path, sources, lock):
    """칸이 생기기 전의 식: 줄마다 id·name·record·note 네 칸, 키 정렬, 들여쓰기 1, 끝 줄바꿈. pairs도 네 칸."""
    _build(tmp_path, sources, lock, MAP + pair(), "a")
    want_map = json.dumps([{"id": "DC0067", "name": "Logon Session Creation", "record": "로그인", "note": "성공 로그인"}],
                          ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    want_pairs = json.dumps([{"technique": "T1110", "component": "DC0067", "record": "통신", "note": "그 기법에서는 통신으로 본다"}],
                            ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    assert (tmp_path / "a" / "map.json").read_bytes() == want_map.encode("utf-8")
    assert (tmp_path / "a" / "pairs.json").read_bytes() == want_pairs.encode("utf-8")


def test_뼈대를_다시_만들어도_method를_지킨다(tmp_path, sources, lock, monkeypatch):
    real = buildmod.build_pack
    monkeypatch.setattr(buildmod, "build_pack", lambda **kw: real(sources, CACHE, lock, **kw))
    target = tmp_path / "kb-map.toml"
    target.write_text("# 머리\n\n" + comp(method="DB이력") + pair_m("컨테이너이벤트"), encoding="utf-8")
    assert mapskel.make_skeleton(target, force=True, log=lambda *_: None) == 0
    text = target.read_text(encoding="utf-8")
    assert 'record = "로그인"\nmethod = "DB이력"\nnote' in text and 'record = "변경"\nmethod = "컨테이너이벤트"\nnote' in text
    m = _build(tmp_path, sources, lock, text, "after")
    assert json.loads((tmp_path / "after" / "map.json").read_text(encoding="utf-8"))[0]["method"] == "DB이력" and m["graph"]["pairs"] == 1
    target.write_text("# 머리\n\n" + comp(), encoding="utf-8")                # 칸이 없으면 줄도 없다
    mapskel.make_skeleton(target, force=True, log=lambda *_: None)
    assert "method" not in target.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 조회: 조건 판단

def method_graph(pairs=None):
    """T1 → DC0061(변경, 설정파일)·DC0033(변경, 컨테이너이벤트)·DC0032(프로세스), T1.001은 T1을 물려받는다."""
    titles = {"T1": "One", "T1.001": "Sub", "T2": "Two"}
    det = lambda t, dc: {"from": t, "rel": "탐지", "to": dc, "via": {"strategy": "DET1", "platforms": [], "log_sources": []}}  # noqa: E731
    edges = [det("T1", "DC0061"), det("T1", "DC0033"), det("T1", "DC0032"), {"from": "T1.001", "rel": "상위", "to": "T1"}, det("T2", "DC0061")]
    comps = {i: {"id": i, "name": n} for i, n in (("DC0061", "File Modification"), ("DC0033", "Process Termination"), ("DC0032", "Process Creation"))}
    mp = {"DC0061": {"record": "변경", "method": "설정파일", "note": "설정 파일만"}, "DC0033": {"record": "변경", "method": "컨테이너이벤트"},
          "DC0032": {"record": "프로세스"}}
    return Graph(titles, {}, edges, comps, {}, mp, pairs)


CONF_HOST = {"변경": frozenset({"설정파일", "컨테이너이벤트"}), "프로세스": frozenset({"프로세스목록"})}
CONTAINER_HOST = {"변경": frozenset({"컨테이너이벤트"}), "프로세스": frozenset({"프로세스목록"})}
BARE_HOST = {"변경": frozenset(), "프로세스": frozenset()}


def _rec(r):
    return {x["component"]: (x["record"], x.get("method"), x.get("why")) for x in r["look_at"]}


def test_서버를_주지_않으면_조건만_싣고_줄은_그대로다():
    g = method_graph()
    assert _rec(g.related("T1")) == {"DC0061": ("변경", "설정파일", None), "DC0033": ("변경", "컨테이너이벤트", None), "DC0032": ("프로세스", None, None)}
    assert g.related("T1") == g.related("T1", None)


def test_그_서버의_그_기록_종류에_방법이_없으면_없음이_된다():
    g = method_graph()
    assert _rec(g.related("T1", CONF_HOST)) == _rec(g.related("T1"))                     # 설정 파일을 모으는 서버: 그대로
    assert _rec(g.related("T1", CONTAINER_HOST))["DC0061"] == ("없음", "설정파일", NO_METHOD)  # 컨테이너만: 파일 수정은 볼 기록 없음
    assert _rec(g.related("T1", CONTAINER_HOST))["DC0033"] == ("변경", "컨테이너이벤트", None)
    bare = _rec(g.related("T1", BARE_HOST))                                               # 변경을 모으지 않는 서버: 둘 다 없음
    assert bare["DC0061"][0] == bare["DC0033"][0] == "없음" and bare["DC0032"] == ("프로세스", None, None)  # 조건 없는 줄은 판단하지 않는다
    assert _rec(g.related("T1", {}))["DC0061"][0] == "없음"                               # 표에 없는 종류는 모으지 않는 것
    sub = g.related("T1.001", CONTAINER_HOST)["look_at"]                                  # 물려받은 줄도 같은 판단
    assert all(x["inherited"] for x in sub) and _rec({"look_at": sub})["DC0061"][0] == "없음"


def test_방법을_모르는_종류는_판단하지_않는다():
    g = method_graph()
    assert _rec(g.related("T1", {"변경": None}))["DC0061"] == ("변경", "설정파일", None)


def test_짝의_method가_기록_요소_단위의_것보다_앞선다():
    g = method_graph([{"technique": "T2", "component": "DC0061", "record": "변경", "note": ""}])  # 짝에는 조건이 없다
    x = g.related("T2", CONTAINER_HOST)["look_at"][0]
    assert (x["record"], x.get("method"), x["by"]) == ("변경", None, "pair")
    g = method_graph([{"technique": "T2", "component": "DC0061", "record": "변경", "method": "컨테이너이벤트", "note": ""}])
    assert g.related("T2", CONTAINER_HOST)["look_at"][0]["record"] == "변경" and g.related("T2", CONF_HOST)["look_at"][0]["record"] == "변경"
    assert g.related("T2", BARE_HOST)["look_at"][0]["record"] == "없음"


def test_짝_파일의_method를_읽는다(tmp_path, sources, lock):
    _build(tmp_path, sources, lock, comp() + pair_m("설정파일"), "p")
    g = Graph.load(tmp_path / "p")
    assert g.related("T1110")["look_at"][0]["method"] == "설정파일"
    assert g.related("T1110", {"변경": frozenset({"컨테이너이벤트"})})["look_at"][0]["record"] == "없음"


# ---------------------------------------------------------------- 구성 정보의 서버별 수집 방법

def _c(frm, kind, state, method=None, **kw):
    return {"type": "수집", "from": frm, "kind": kind, "state": state, **({"method": method} if method is not None else {}), **kw}


def method_doc():
    """conf: 설정 파일·컨테이너, ctr: 컨테이너만(서비스 노드에서), bare: 변경 수집 없음, old: method 칸이 없는 옛 판의 엣지."""
    nodes = [{"id": f"host:{n}", "type": "서버", "name": n} for n in ("conf", "ctr", "bare", "old", "fw")]
    nodes += [{"id": "svc:ctr/web", "type": "서비스", "name": "web", "host": "ctr"}]
    edges = [_c("host:conf", "변경", "수집", ["설정파일", "컨테이너이벤트"], configs=["conf/a.conf"]), _c("host:conf", "프로세스", "수집", ["프로세스목록"]),
             _c("host:ctr", "변경", "수집안함"), _c("svc:ctr/web", "변경", "수집", ["컨테이너이벤트"]), {"type": "돈다", "from": "svc:ctr/web", "to": "host:ctr"},
             _c("host:bare", "변경", "수집안함"), _c("host:old", "변경", "수집"),
             _c("host:fw", "통신", "차단만", ["방화벽로그"])]
    return {"nodes": nodes, "edges": edges}


def test_서버별_수집_방법은_collect_states와_같은_범위에서_합친다():
    t = evalgraph.collect_methods(method_doc())
    assert t["conf"]["변경"] == {"설정파일", "컨테이너이벤트"} and t["conf"]["프로세스"] == {"프로세스목록"}
    assert t["ctr"]["변경"] == {"컨테이너이벤트"}           # 서버에서 도는 서비스의 수집도 서버의 것
    assert t["bare"]["변경"] == frozenset() and t["bare"]["로그"] == frozenset()
    assert t["old"]["변경"] is None                        # 모으는데 방법이 적혀 있지 않다: 모른다
    assert t["bare"]["통신"] == t["fw"]["통신"] == {"방화벽로그"}  # 통신은 방화벽 한 곳의 것
    assert evalgraph.collect_methods(None) == {} and set(t) == set(evalgraph.collect_states(method_doc()))


# ---------------------------------------------------------------- 채점: 서버를 넣은 종류와 변경 판정

QS5 = [{"id": "m1", "host": "conf", "ko": "…", "en": "a"}, {"id": "m2", "host": "ctr", "ko": "…", "en": "a"},
       {"id": "m3", "host": "bare", "ko": "…", "en": "a"}, {"id": "m4", "host": "없는서버", "ko": "…", "en": "a"},
       {"id": "m5", "host": "bare", "ko": "…", "en": "a"}]
GS5 = {"m1": {"id": "m1", "techniques": ["T2"], "must": ["변경"], "states": {"변경": "수집"}},
       "m2": {"id": "m2", "techniques": ["T2"], "must": [], "states": {}},                      # 컨테이너만 모으는 서버의 파일 수정: 볼 기록 없음
       "m3": {"id": "m3", "techniques": ["T1"], "must": ["프로세스"], "states": {"프로세스": "수집안함"}},
       "m4": {"id": "m4", "techniques": ["T2"], "must": [], "states": {}},                      # 구성 정보에 없는 서버: 판단하지 않아 변경이 나온다
       "m5": {"id": "m5", "techniques": ["T2"], "must": [], "may": ["변경"], "states": {}}}


def test_변경_판정():
    g, mt, st = method_graph(), evalgraph.collect_methods(method_doc()), evalgraph.collect_states(method_doc())
    per = {r["id"]: r for r in evalgraph.measure(FakeIndex({}), g, st, QS5, GS5, mtable=mt)["per"]}
    assert per["m1"]["graph_kinds"] == ["변경"] and per["m1"]["graph_change_ok"] and per["m1"]["graph_ok4"]
    assert per["m2"]["graph_kinds"] == [] and per["m2"]["graph_change_ok"] and per["m2"]["graph_ok4"]
    assert per["m3"]["graph_kinds"] == ["프로세스"] and per["m3"]["graph_change_ok"]
    assert per["m4"]["graph_kinds"] == ["변경"] and not per["m4"]["graph_change_ok"]
    assert per["m5"]["graph_kinds"] == [] and per["m5"]["graph_change_ok"]                 # may에만 있으면 어느 쪽이든 맞음
    m = evalgraph.measure(FakeIndex({}), g, st, QS5, GS5, mtable=mt)
    assert m["change_ok"] == 4
    # 서버를 넣지 않으면(옛 채점) 조건을 판단하지 않아 m2도 변경이 나온다
    old = {r["id"]: r for r in evalgraph.measure(FakeIndex({}), g, st, QS5, GS5)["per"]}
    assert old["m2"]["graph_kinds"] == ["변경"] and not old["m2"]["graph_change_ok"]
    assert evalgraph.change_ok({"must": ["변경"]}, None) is False and evalgraph.change_ok({"must": []}, None) is False  # 없는 번호


def test_method가_없는_판은_서버를_넣어도_결과가_같다():
    from .test_evalgraph import GS, QS, collector_doc, small_graph
    doc = collector_doc()
    idx = FakeIndex({"port scan": ["T1046"], "password guessing": ["T1110"], "obfuscated": ["T1027"], "nothing": []})
    a = evalgraph.measure(idx, small_graph(), evalgraph.collect_states(doc), QS, GS)
    b = evalgraph.measure(idx, small_graph(), evalgraph.collect_states(doc), QS, GS, mtable=evalgraph.collect_methods(doc))
    assert a == b


# ---------------------------------------------------------------- 5차 파일과 여러 기준선

def test_5차_파일과_세_판을_나란히(tmp_path, sources, lock):
    assert evalgraph.set_files(5) == ("questions-graph5.toml", "gold-graph5.toml")
    ev = tmp_path / "eval"
    _write_round(ev, 5, QS5, GS5)
    gj = tmp_path / "sysgraph.json"
    gj.write_text(json.dumps(method_doc(), ensure_ascii=False), encoding="utf-8")
    first = _build(tmp_path, sources, lock, MAP, "first")
    r4 = _build(tmp_path, sources, lock, MAP + pair(), "r4")
    out = []
    idx = FakeIndex({})
    evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, now=lambda: datetime(2026, 12, 18, 9, 0, 0),
                             index=idx, graph=method_graph(), round_no=5, baselines=[("처음", tmp_path / "first"), ("4차", tmp_path / "r4")],
                             baseline_index=idx)
    res = json.loads((ev / "results" / "graph5-20261218-090000.json").read_text(encoding="utf-8"))
    assert res["round"] == 5 and res["files"] == ["questions-graph5.toml", "gold-graph5.toml"] and res["change_ok"] == 4
    assert [b["name"] for b in res["baselines"]] == ["처음", "4차"] and res["baseline"]["name"] == "처음"
    assert res["baselines"][0]["graph_hash"] == first["graph"]["graph_hash"] and res["baselines"][1]["pairs"] == 1 == r4["graph"]["pairs"]
    assert any(x.startswith("[처음] graph_hash") for x in out) and any(x.startswith("[4차] graph_hash") for x in out)
    assert any(x.startswith("  고친 판: ") and "· 4/5 ·" in x for x in out)
    assert any(x.startswith("  5차 변경 판정: 4/5") for x in out)
    with pytest.raises(evalgraph.EvalGraphError, match="이름이 겹친다"):
        evalgraph.run_eval_graph(gj, final=True, out=out.append, pack_dir=tmp_path, eval_dir=ev, index=idx, graph=method_graph(), round_no=5,
                                 baselines=[("a", tmp_path / "first"), ("a", tmp_path / "r4")], baseline_index=idx)


def test_명령줄의_기준선은_이름을_붙여_여러_번_준다(tmp_path, monkeypatch):
    assert evalgraph.parse_baseline(r"C:\x\pack") == ("기준선", Path(r"C:\x\pack"))
    assert evalgraph.parse_baseline(r"처음=C:\x\pack") == ("처음", Path(r"C:\x\pack"))
    with pytest.raises(evalgraph.EvalGraphError):
        evalgraph.parse_baseline("=C:\\x")
    seen = {}
    monkeypatch.setattr(evalgraph, "run_eval_graph", lambda *a, **kw: seen.update(kw) or 0)
    gj = tmp_path / "g.json"
    assert cli.main(["eval-graph", "--graph-json", str(gj), "--final", "--round", "5", "--baseline-pack", "처음=a", "--baseline-pack", "4차=b"]) == 0
    assert seen["baselines"] == [("처음", Path("a")), ("4차", Path("b"))] and seen["round_no"] == 5
    seen.clear()
    assert cli.main(["eval-graph", "--graph-json", str(gj), "--final", "--baseline-pack", "old"]) == 0
    assert seen["baseline_pack"] == Path("old") and "baselines" not in seen                 # 한 판만 이름 없이: 지금까지의 꼴
