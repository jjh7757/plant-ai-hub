"""`plantkb eval-graph`: 그래프 연결 시험 실행기(설계 AI 16의 5절, `eval/ROUND3.md`·`ROUND4.md`·`ROUND5.md`). 모델 요금 없음.

질문 `eval/questions-graph.toml`(id, host, ko, en)과 정답 `eval/gold-graph.toml`(id, techniques, must, states, why_none, 4차부터 may)을 읽고,
(`--round 4`면 `questions-graph4.toml`·`gold-graph4.toml`, `--round 5`면 `questions-graph5.toml`·`gold-graph5.toml`)
수집기가 만든 구성 정보 파일(`plantcollect graph build --demo --out`)에서 서버별 수집 상태와 수집 방법을 만들어 잰다.
나온 기록 종류는 질문의 서버를 넣어 계산한다: 짝에 수집 방법 조건 `method`가 있으면 그 서버의 그 기록 종류에 그 방법이 있을 때만 나온다
(`Graph.related(…, methods=)`, 구성 정보에 없는 서버면 판단하지 않는다). `method`가 없는 판에서는 서버를 넣어도 결과가 같다.

| 값 | 재는 법 |
|---|---|
| 기법 찾기 | `en`으로 글자 검색(영역 보안, 다섯 장, 문턱 9.0)해 `techniques` 가운데 하나가 나오나 |
| 기록 종류 | `techniques`의 첫 번호로 `Graph.related` → 우리 기록 종류의 집합(`없음`·`미정` 제외). `must`가 있으면 `must ⊆ 나온 종류`, 비면 나온 종류도 비어야 맞음 |
| 수집 상태 | `must`의 종류마다 그 `host`의 상태가 `states`와 같나(`must`가 비면 맞음) |
| 그래프 맞음 | 기록 종류와 수집 상태가 모두 맞음 |
| 끝까지 맞음 | 기법 찾기에서 가장 위에 나온 맞는 기법으로 기록 종류·수집 상태를 다시 했을 때 맞음 |
| 그래프 맞음(4차 규칙) | 그래프 맞음에 더해, 나온 종류가 모두 `must ∪ may` 안에 있음(`may`가 없는 정답은 `must`만으로) |
| 더 나온 문제 수 | 기법을 맞게 줬을 때 `must ∪ may` 밖의 종류가 나온 문제의 수. 끝까지 맞음도 4차 규칙으로 함께 적는다 |
| 변경 판정(5차) | 기법을 맞게 줬을 때: `변경`이 `must`에 있으면 나와야, `must ∪ may`에 없으면 나오지 않아야 맞음, `may`에만 있으면 맞음. 없는 번호면 틀림 |

`--baseline-pack [이름=]<폴더>`를 (여러 번) 주면 그 폴더의 kb-pack(옛 짝 표로 만든 판)으로도 같은 질문을 재서 나란히 적는다.

이 질문은 한 번만 쓰므로 `--final`이 있어야만 돈다. 결과는 `eval/results/graph-<시각>.json`과 화면 요약(질문별 한 줄)이다.
"""

from __future__ import annotations

import json
import tomllib
from datetime import datetime
from pathlib import Path

from .graph import Graph
from .paths import EVAL_DIR, PACK_DIR
from .search import DEFAULT_MIN_SCORE, Index

RECORD_KINDS = ("통신", "로그인", "로그", "변경", "프로세스", "반출")  # 허브 sg/graph.py의 RECORD_KINDS와 같은 차례
NOT_RECORDS = ("없음", "미정")
UNKNOWN = "모름"
AREA, TOP_K = "보안", 5


class EvalGraphError(Exception):
    pass


# ---------------------------------------------------------------- 구성 정보 → 서버별 수집 상태
# 허브 `hub/modules/sg/graph.py`의 `Graph.collect_states`(·`hosted`·`collect_edges`·`global_comm`)와 같은 규칙을 다시 적는다.
# 자료 도구는 허브를 import하지 않는다. 같은지는 시험(`test_evalgraph.py`)이 수집기 시험의 pc·app 값으로 본다.

def _host_id(h):
    return h if not isinstance(h, str) or ":" in h else "host:" + h


def collect_states(doc: dict | None) -> dict[str, dict[str, str]]:
    """서버(와 업무 시스템) 이름 → {기록 종류: 상태}. 구성 정보가 없으면 빈 표(모든 상태가 `모름`이 된다)."""
    if not doc:
        return {}
    nodes = {n["id"]: n for n in doc.get("nodes", [])}
    edges = doc.get("edges", [])
    states = {e["state"] for e in edges if e.get("type") == "수집" and e.get("kind") == "통신"}
    global_comm = ("차단만" if "차단만" in states else sorted(states)[0]) if states else None
    rank = {"수집": 3, "차단만": 2, "수집안함": 1, "해당없음": 0}
    out: dict[str, dict[str, str]] = {}
    for n in nodes.values():
        if n.get("type") not in ("서버", "업무시스템"):
            continue
        ids = {n["id"]}
        if n["type"] == "서버":  # 이 서버에서 도는 서비스·업무 시스템의 수집도 서버의 것이다
            ids |= {e["from"] for e in edges if e.get("type") == "돈다" and e.get("to") == n["id"] and e.get("from") in nodes}
            ids |= {m["id"] for m in nodes.values() if m.get("type") in ("서비스", "업무시스템") and _host_id(m.get("host")) == n["id"]}
        got: dict[str, str] = {}
        for e in edges:
            if e.get("type") == "수집" and e.get("from") in ids and rank[e["state"]] >= rank.get(got.get(e["kind"], ""), -1):
                got[e["kind"]] = e["state"]
        row = {}
        for k in RECORD_KINDS:
            if k in got:
                row[k] = got[k]
            elif k == "통신" and global_comm:
                row[k] = global_comm
            elif k == "반출":
                row[k] = "해당없음"
            else:
                row[k] = "수집안함"
        out[n["name"]] = row
    return out


def state_of(table: dict, host: str, kind: str) -> str:
    return (table.get(host) or {}).get(kind, UNKNOWN)


GOT = ("수집", "차단만")  # 방법이 적히는 상태


def collect_methods(doc: dict | None) -> dict[str, dict[str, frozenset[str] | None]]:
    """서버(와 업무 시스템) 이름 → {기록 종류: 수집 방법 집합}. `collect_states`와 같은 범위(서버 + 그 서버에서 도는 서비스·업무 시스템)의
    수집 엣지 가운데 모으는 상태(수집·차단만)의 `method`를 합친다. 모으지 않는 종류는 빈 집합, 모으는데 `method`가 없는 엣지가 있으면
    그 종류는 None(방법을 모른다: 조건을 판단하지 않는다). 통신은 서버에 따로 없으면 `collect_states`처럼 방화벽 한 곳의 것을 쓴다."""
    if not doc:
        return {}
    nodes = {n["id"]: n for n in doc.get("nodes", [])}
    edges = doc.get("edges", [])

    def merge(es) -> dict[str, frozenset[str] | None]:
        got: dict[str, set[str] | None] = {}
        for e in es:
            if e.get("state") not in GOT:
                continue
            k = e["kind"]
            ms = e.get("method")
            if not isinstance(ms, list) or got.get(k, set()) is None:
                got[k] = None
            else:
                got[k] = (got.get(k) or set()) | set(ms)
        return {k: (frozenset(v) if v is not None else None) for k, v in got.items()}

    comm = [e for e in edges if e.get("type") == "수집" and e.get("kind") == "통신"]
    global_comm = merge(comm).get("통신", frozenset())  # collect_states의 global_comm과 같은 엣지(있을 때만 쓴다)
    out: dict[str, dict[str, frozenset[str] | None]] = {}
    for n in nodes.values():
        if n.get("type") not in ("서버", "업무시스템"):
            continue
        ids = {n["id"]}
        if n["type"] == "서버":
            ids |= {e["from"] for e in edges if e.get("type") == "돈다" and e.get("to") == n["id"] and e.get("from") in nodes}
            ids |= {m["id"] for m in nodes.values() if m.get("type") in ("서비스", "업무시스템") and _host_id(m.get("host")) == n["id"]}
        mine = [e for e in edges if e.get("type") == "수집" and e.get("from") in ids]
        got, own = merge(mine), {e.get("kind") for e in mine}
        row = {}
        for k in RECORD_KINDS:
            if k in got:
                row[k] = got[k]
            elif k == "통신" and comm and k not in own:  # collect_states처럼: 서버에 통신 엣지가 없을 때만 방화벽 한 곳의 것
                row[k] = global_comm
            else:
                row[k] = frozenset()
        out[n["name"]] = row
    return out


def methods_of(mtable: dict, host: str | None):
    """그 서버의 수집 방법 표. 구성 정보에 없는 서버(모름)면 None(조건을 판단하지 않는다)."""
    return mtable.get(host) if host is not None else None


# ---------------------------------------------------------------- 질문·정답

def _rows(path: Path) -> list[dict]:
    """`[[q]]`·`[[g]]` 꼴(다른 이름이어도 표의 목록 하나면 받는다)."""
    if not path.exists():
        raise EvalGraphError(f"파일이 없다: {path.name}")
    with open(path, "rb") as f:
        data = tomllib.load(f)
    lists = [v for v in data.values() if isinstance(v, list) and all(isinstance(x, dict) for x in v)]
    if len(lists) != 1:
        raise EvalGraphError(f"{path.name}: 표의 목록([[…]])이 하나여야 한다")
    return lists[0]


def set_files(round_no: int = 3) -> tuple[str, str]:
    """차수 → (질문 파일, 정답 파일). 3차는 처음 쓴 이름 그대로다."""
    sfx = "" if round_no == 3 else str(round_no)
    return f"questions-graph{sfx}.toml", f"gold-graph{sfx}.toml"


def load_set(eval_dir: Path = EVAL_DIR, round_no: int = 3) -> tuple[list[dict], dict[str, dict]]:
    qn, gn = set_files(round_no)
    qs = _rows(eval_dir / qn)
    gs = {g["id"]: g for g in _rows(eval_dir / gn)}
    missing = [q["id"] for q in qs if q["id"] not in gs]
    if missing:
        raise EvalGraphError(f"정답이 없는 질문: {', '.join(missing[:10])}")
    return qs, gs


def _want_state(gold: dict, kind: str):
    st = gold.get("states")
    if isinstance(st, dict):
        return st.get(kind)
    if isinstance(st, list):
        must = list(gold.get("must") or [])
        return st[must.index(kind)] if kind in must and must.index(kind) < len(st) else None
    return st if isinstance(st, str) else None


# ---------------------------------------------------------------- 재기

def kinds_of(graph: Graph, tid: str, methods: dict | None = None) -> list[str] | None:
    """나온 기록 종류. `methods`(그 서버의 수집 방법 표)를 주면 수집 방법 조건을 적용한다."""
    r = graph.related(tid, methods) if methods is not None else graph.related(tid)
    if r is None:
        return None
    return sorted({x["record"] for x in r["look_at"] if x["record"] not in NOT_RECORDS})


CHANGE = "변경"


def change_ok(g: dict, kinds: list[str] | None) -> bool:
    """변경 판정(ROUND5.md): `must`에 있으면 나와야, `must ∪ may`에 없으면 나오지 않아야 맞음, `may`에만 있으면 맞음. 없는 번호면 틀림."""
    if kinds is None:
        return False
    must, may = set(g.get("must") or []), set(g.get("may") or [])
    if CHANGE in must:
        return CHANGE in kinds
    if CHANGE in may:
        return True
    return CHANGE not in kinds


def judge(graph: Graph, table: dict, q: dict, g: dict, tid: str, mtable: dict | None = None) -> dict:
    """번호 하나로 기록 종류와 수집 상태를 잰다. `mtable`(서버별 수집 방법)을 주면 질문의 서버로 수집 방법 조건을 적용한다."""
    must = list(g.get("must") or [])
    allowed = set(must) | set(g.get("may") or [])
    kinds = kinds_of(graph, tid, methods_of(mtable or {}, q.get("host")))
    out: dict = {"tech": tid, "kinds": kinds, "extra": sorted(set(kinds or []) - set(must)) if kinds is not None else None,
                 "extra4": sorted(set(kinds or []) - allowed) if kinds is not None else None}
    out["change_ok"] = change_ok(g, kinds)
    if kinds is None:
        return out | {"kinds_ok": False, "states_ok": False, "states": {}, "why": f"없는 번호 {tid}", "ok4": False}
    kinds_ok = set(must) <= set(kinds) if must else not kinds
    got = {k: state_of(table, q["host"], k) for k in must}
    bad = {k: (got[k], _want_state(g, k)) for k in must if got[k] != _want_state(g, k)}
    why = []
    if not kinds_ok:
        why.append(f"기록 종류: 정답 {must or '없음'}, 나옴 {kinds or '없음'}")
    if bad:
        why.append("수집 상태: " + ", ".join(f"{k} 나옴 {a} 정답 {b}" for k, (a, b) in bad.items()))
    ok4 = kinds_ok and not bad and not out["extra4"]  # 4차 규칙: 3차 규칙 + 나온 종류 ⊆ must ∪ may
    return out | {"kinds_ok": kinds_ok, "states": got, "states_ok": not bad, "why": "; ".join(why), "ok4": ok4}


def measure(index, graph: Graph, table: dict, qs: list[dict], gs: dict[str, dict], min_score: float = DEFAULT_MIN_SCORE,
            mtable: dict | None = None) -> dict:
    per = []
    for q in qs:
        g = gs[q["id"]]
        techs = list(g.get("techniques") or [])
        found = index.search(q.get("en", ""), area=AREA, top_k=TOP_K, min_score=min_score)
        ids = [r["id"] for r in found]
        hit = next((i for i in ids if i in techs), None)
        base = (judge(graph, table, q, g, techs[0], mtable) if techs
                else {"kinds_ok": False, "states_ok": False, "why": "정답에 기법 번호가 없다", "ok4": False, "change_ok": False})
        graph_ok = bool(base["kinds_ok"] and base["states_ok"])
        end = judge(graph, table, q, g, hit, mtable) if hit else None
        per.append({"id": q["id"], "host": q.get("host"), "found": ids, "search_ok": hit is not None, "search_hit": hit, **{f"graph_{k}": v for k, v in base.items()},
                    "graph_ok": graph_ok, "end_ok": bool(end and end["kinds_ok"] and end["states_ok"]),
                    **({"end_why": end["why"]} if end and not (end["kinds_ok"] and end["states_ok"]) else {}),
                    "end_ok4": bool(end and end["ok4"])})
    n = len(per)
    return {"questions": n, "search_ok": sum(r["search_ok"] for r in per), "kinds_ok": sum(r["graph_kinds_ok"] for r in per),
            "states_ok": sum(r["graph_states_ok"] for r in per), "graph_ok": sum(r["graph_ok"] for r in per),
            "end_ok": sum(r["end_ok"] for r in per),
            "graph_ok4": sum(bool(r["graph_ok4"]) for r in per), "extra_n": sum(bool(r.get("graph_extra4")) for r in per),
            "end_ok4": sum(r["end_ok4"] for r in per), "change_ok": sum(bool(r.get("graph_change_ok")) for r in per), "per": per}


def _fmt(m: dict, out) -> None:
    n = m["questions"]
    out(f"질문 {n}개 · 기법 찾기 {m['search_ok']} · 기록 종류 {m['kinds_ok']} · 수집 상태 {m['states_ok']} · "
        f"그래프 맞음 {m['graph_ok']} · 끝까지 맞음 {m['end_ok']}")
    out(f"  4차 규칙(나온 종류 ⊆ must ∪ may): 그래프 맞음 {m['graph_ok4']} · 더 나온 문제 {m['extra_n']} · 끝까지 맞음 {m['end_ok4']}")
    out(f"  5차 변경 판정: {m['change_ok']}/{n}")
    for r in m["per"]:
        mark = lambda b: "O" if b else "X"  # noqa: E731
        line = (f"  {r['id']:<10} {str(r['host']):<8} 찾기 {mark(r['search_ok'])} 종류 {mark(r['graph_kinds_ok'])} 상태 {mark(r['graph_states_ok'])} "
                f"그래프 {mark(r['graph_ok'])} 끝까지 {mark(r['end_ok'])} · 나온 종류 {r.get('graph_kinds')} 더 나옴 {r.get('graph_extra')}"
                f" · 4차 {mark(r.get('graph_ok4'))} must∪may 밖 {r.get('graph_extra4')} · 변경 {mark(r.get('graph_change_ok'))}")
        reasons = [x for x in (r.get("graph_why"), "찾기: 맞는 기법이 다섯 장 안에 없음" if not r["search_ok"] else "",
                               f"끝까지: {r['end_why']}" if r.get("end_why") else "") if x]
        out(line + (f" · 까닭: {' | '.join(reasons)}" if reasons else ""))


def _pack_meta(pack_dir: Path) -> dict:
    try:
        manifest = json.loads((Path(pack_dir) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {"pack_hash": manifest.get("pack_hash"), "graph_hash": (manifest.get("graph") or {}).get("graph_hash"),
            "pairs": (manifest.get("graph") or {}).get("pairs", 0)}


BASELINE = "기준선"


def parse_baseline(v: str) -> tuple[str, Path]:
    """`이름=폴더` 또는 `폴더`(이름은 기준선). 윈도 경로의 `C:`를 이름으로 읽지 않게 `=`로만 가른다."""
    name, sep, path = v.partition("=")
    if not sep:
        return BASELINE, Path(v)
    if not name.strip() or not path:
        raise EvalGraphError(f"--baseline-pack 값이 틀림: {v!r} (이름=폴더)")
    return name.strip(), Path(path)


def run_eval_graph(graph_json: Path | None, final: bool = False, out=print, pack_dir: Path = PACK_DIR, eval_dir: Path = EVAL_DIR,
                   now=datetime.now, index=None, graph: Graph | None = None, round_no: int = 3,
                   baseline_pack: Path | None = None, baseline_index=None, baseline_graph: Graph | None = None,
                   baselines: list[tuple[str, Path]] | None = None) -> int:
    """`baseline_pack`(또는 시험용 `baseline_graph`)이나 `baselines`(이름, 폴더)를 주면 같은 질문을 그 판들로도 잰다.
    결과 파일의 `baselines`(차례대로)에 싣고, 첫째는 `baseline`에도 싣는다(한 판만 견주던 때의 칸)."""
    if not final:
        raise EvalGraphError("eval-graph는 --final을 함께 줘야 돈다(이 질문은 한 번만 쓴다)")
    doc = None
    if graph_json is not None:
        try:
            doc = json.loads(Path(graph_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise EvalGraphError(f"구성 정보 파일을 읽지 못했다: {type(e).__name__}") from None
    qs, gs = load_set(eval_dir, round_no)
    table, mtable = collect_states(doc), collect_methods(doc)
    index = index if index is not None else Index.load(pack_dir)
    graph = graph if graph is not None else Graph.load(pack_dir)
    m = measure(index, graph, table, qs, gs, mtable=mtable)
    meta = _pack_meta(pack_dir)
    todo: list[tuple[str, Path | None, Graph | None, object]] = []
    if baseline_pack is not None or baseline_graph is not None:
        todo.append((BASELINE, Path(baseline_pack) if baseline_pack is not None else None, baseline_graph, baseline_index))
    for name, bdir in baselines or []:
        todo.append((name, Path(bdir), None, baseline_index))
    if len({t[0] for t in todo}) != len(todo):
        raise EvalGraphError("기준선 이름이 겹친다(--baseline-pack 이름=폴더로 이름을 붙인다)")
    bases = []
    for name, bdir, bgraph, bindex in todo:
        if bdir is not None and not (bdir / "manifest.json").exists():
            raise EvalGraphError(f"기준선 kb-pack이 없다: {bdir}")
        b_index = bindex if bindex is not None else (Index.load(bdir) if bdir is not None else index)
        b_graph = bgraph if bgraph is not None else Graph.load(bdir)
        bases.append({"name": name, **(_pack_meta(bdir) if bdir is not None else {}), **measure(b_index, b_graph, table, qs, gs, mtable=mtable)})
    if bases:
        out(f"[고친 판] graph_hash {str(meta.get('graph_hash'))[:12]} · (기법, 기록 요소) 짝 {meta.get('pairs', 0)}개")
    _fmt(m, out)
    for b in bases:
        out(f"[{b['name']}] graph_hash {str(b.get('graph_hash'))[:12]} · (기법, 기록 요소) 짝 {b.get('pairs', 0)}개")
        _fmt(b, out)
    if len(bases) == 1 and bases[0]["name"] == BASELINE:
        base = bases[0]
        out(f"나란히: 그래프 맞음(4차 규칙) {m['graph_ok4']} ↔ 기준선 {base['graph_ok4']} · 더 나온 문제 {m['extra_n']} ↔ 기준선 {base['extra_n']} · "
            f"그래프 맞음(3차 규칙) {m['graph_ok']} ↔ 기준선 {base['graph_ok']} · 변경 판정 {m['change_ok']} ↔ 기준선 {base['change_ok']}")
    elif bases:
        out("나란히(판: 그래프 맞음 4차 규칙 · 더 나온 문제 · 그래프 맞음 3차 규칙 · 변경 판정 · 끝까지 맞음 4차 규칙)")
        for name, x in [*((b["name"], b) for b in bases), ("고친 판", m)]:
            out(f"  {name}: {x['graph_ok4']} · {x['extra_n']} · {x['graph_ok']} · {x['change_ok']}/{x['questions']} · {x['end_ok4']}")
    rdir = eval_dir / "results"
    rdir.mkdir(parents=True, exist_ok=True)
    path = rdir / f"graph{'' if round_no == 3 else round_no}-{now().strftime('%Y%m%d-%H%M%S')}.json"
    qn, gn = set_files(round_no)
    path.write_text(json.dumps({"time": now().isoformat(timespec="seconds"), "search": {"area": AREA, "top_k": TOP_K, "min_score": DEFAULT_MIN_SCORE},
                                "pack_hash": meta.get("pack_hash"), "graph_hash": meta.get("graph_hash"),
                                "sysgraph_hash": (doc or {}).get("graph_hash"), "round": round_no, "files": [qn, gn], **m,
                                **({"baseline": bases[0], "baselines": bases} if bases else {})}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out(f"결과 파일: {path.name}")
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("eval-graph", help="그래프 연결 시험(eval/ROUND3.md·ROUND4.md·ROUND5.md). --final이 있어야 돈다")
    p.add_argument("--graph-json", required=True, help="수집기가 만든 구성 정보 파일(plantcollect graph build --demo --out)")
    p.add_argument("--final", action="store_true", help="이 질문은 한 번만 쓴다. 반드시 함께 준다")
    p.add_argument("--round", type=int, default=3, dest="round_no",
                   help="질문·정답 차수. 3(기본)은 questions-graph.toml·gold-graph.toml, 4·5는 questions-graph4.toml·gold-graph4.toml처럼 번호가 붙는다")
    p.add_argument("--baseline-pack", action="append", default=None,
                   help="견줄 kb-pack 폴더. `이름=폴더`로 이름을 붙여 여러 번 줄 수 있다(옛 짝 표의 판, `plantkb build --map … --out …`으로 만든다)")


def run_cli(a, out) -> int:
    try:
        bl = [parse_baseline(v) for v in a.baseline_pack or []]
        if len(bl) == 1 and bl[0][0] == BASELINE:  # 한 판만, 이름 없이: 지금까지의 꼴
            return run_eval_graph(Path(a.graph_json), final=a.final, out=out, round_no=a.round_no, baseline_pack=bl[0][1])
        return run_eval_graph(Path(a.graph_json), final=a.final, out=out, round_no=a.round_no, baselines=bl)
    except EvalGraphError as ex:
        out(f"실패: {ex}")
        return 1
