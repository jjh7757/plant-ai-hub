"""`plantkb eval-graph`: 그래프 연결 시험 실행기(설계 AI 16의 5절, `eval/ROUND3.md`). 모델 요금 없음.

질문 `eval/questions-graph.toml`(id, host, ko, en)과 정답 `eval/gold-graph.toml`(id, techniques, must, states, why_none)을 읽고,
수집기가 만든 구성 정보 파일(`plantcollect graph build --demo --out`)에서 서버별 수집 상태를 만들어 잰다.

| 값 | 재는 법 |
|---|---|
| 기법 찾기 | `en`으로 글자 검색(영역 보안, 다섯 장, 문턱 9.0)해 `techniques` 가운데 하나가 나오나 |
| 기록 종류 | `techniques`의 첫 번호로 `Graph.related` → 우리 기록 종류의 집합(`없음`·`미정` 제외). `must`가 있으면 `must ⊆ 나온 종류`, 비면 나온 종류도 비어야 맞음 |
| 수집 상태 | `must`의 종류마다 그 `host`의 상태가 `states`와 같나(`must`가 비면 맞음) |
| 그래프 맞음 | 기록 종류와 수집 상태가 모두 맞음 |
| 끝까지 맞음 | 기법 찾기에서 가장 위에 나온 맞는 기법으로 기록 종류·수집 상태를 다시 했을 때 맞음 |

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


def load_set(eval_dir: Path = EVAL_DIR) -> tuple[list[dict], dict[str, dict]]:
    qs = _rows(eval_dir / "questions-graph.toml")
    gs = {g["id"]: g for g in _rows(eval_dir / "gold-graph.toml")}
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

def kinds_of(graph: Graph, tid: str) -> list[str] | None:
    r = graph.related(tid)
    if r is None:
        return None
    return sorted({x["record"] for x in r["look_at"] if x["record"] not in NOT_RECORDS})


def judge(graph: Graph, table: dict, q: dict, g: dict, tid: str) -> dict:
    """번호 하나로 기록 종류와 수집 상태를 잰다."""
    must = list(g.get("must") or [])
    kinds = kinds_of(graph, tid)
    out: dict = {"tech": tid, "kinds": kinds, "extra": sorted(set(kinds or []) - set(must)) if kinds is not None else None}
    if kinds is None:
        return out | {"kinds_ok": False, "states_ok": False, "states": {}, "why": f"없는 번호 {tid}"}
    kinds_ok = set(must) <= set(kinds) if must else not kinds
    got = {k: state_of(table, q["host"], k) for k in must}
    bad = {k: (got[k], _want_state(g, k)) for k in must if got[k] != _want_state(g, k)}
    why = []
    if not kinds_ok:
        why.append(f"기록 종류: 정답 {must or '없음'}, 나옴 {kinds or '없음'}")
    if bad:
        why.append("수집 상태: " + ", ".join(f"{k} 나옴 {a} 정답 {b}" for k, (a, b) in bad.items()))
    return out | {"kinds_ok": kinds_ok, "states": got, "states_ok": not bad, "why": "; ".join(why)}


def measure(index, graph: Graph, table: dict, qs: list[dict], gs: dict[str, dict], min_score: float = DEFAULT_MIN_SCORE) -> dict:
    per = []
    for q in qs:
        g = gs[q["id"]]
        techs = list(g.get("techniques") or [])
        found = index.search(q.get("en", ""), area=AREA, top_k=TOP_K, min_score=min_score)
        ids = [r["id"] for r in found]
        hit = next((i for i in ids if i in techs), None)
        base = judge(graph, table, q, g, techs[0]) if techs else {"kinds_ok": False, "states_ok": False, "why": "정답에 기법 번호가 없다"}
        graph_ok = bool(base["kinds_ok"] and base["states_ok"])
        end = judge(graph, table, q, g, hit) if hit else None
        per.append({"id": q["id"], "host": q.get("host"), "found": ids, "search_ok": hit is not None, "search_hit": hit, **{f"graph_{k}": v for k, v in base.items()},
                    "graph_ok": graph_ok, "end_ok": bool(end and end["kinds_ok"] and end["states_ok"]),
                    **({"end_why": end["why"]} if end and not (end["kinds_ok"] and end["states_ok"]) else {})})
    n = len(per)
    return {"questions": n, "search_ok": sum(r["search_ok"] for r in per), "kinds_ok": sum(r["graph_kinds_ok"] for r in per),
            "states_ok": sum(r["graph_states_ok"] for r in per), "graph_ok": sum(r["graph_ok"] for r in per),
            "end_ok": sum(r["end_ok"] for r in per), "per": per}


def _fmt(m: dict, out) -> None:
    n = m["questions"]
    out(f"질문 {n}개 · 기법 찾기 {m['search_ok']} · 기록 종류 {m['kinds_ok']} · 수집 상태 {m['states_ok']} · "
        f"그래프 맞음 {m['graph_ok']} · 끝까지 맞음 {m['end_ok']}")
    for r in m["per"]:
        mark = lambda b: "O" if b else "X"  # noqa: E731
        line = (f"  {r['id']:<10} {str(r['host']):<8} 찾기 {mark(r['search_ok'])} 종류 {mark(r['graph_kinds_ok'])} 상태 {mark(r['graph_states_ok'])} "
                f"그래프 {mark(r['graph_ok'])} 끝까지 {mark(r['end_ok'])} · 나온 종류 {r.get('graph_kinds')} 더 나옴 {r.get('graph_extra')}")
        reasons = [x for x in (r.get("graph_why"), "찾기: 맞는 기법이 다섯 장 안에 없음" if not r["search_ok"] else "",
                               f"끝까지: {r['end_why']}" if r.get("end_why") else "") if x]
        out(line + (f" · 까닭: {' | '.join(reasons)}" if reasons else ""))


def run_eval_graph(graph_json: Path | None, final: bool = False, out=print, pack_dir: Path = PACK_DIR, eval_dir: Path = EVAL_DIR,
                   now=datetime.now, index=None, graph: Graph | None = None) -> int:
    if not final:
        raise EvalGraphError("eval-graph는 --final을 함께 줘야 돈다(이 질문은 한 번만 쓴다)")
    doc = None
    if graph_json is not None:
        try:
            doc = json.loads(Path(graph_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise EvalGraphError(f"구성 정보 파일을 읽지 못했다: {type(e).__name__}") from None
    qs, gs = load_set(eval_dir)
    index = index if index is not None else Index.load(pack_dir)
    graph = graph if graph is not None else Graph.load(pack_dir)
    m = measure(index, graph, collect_states(doc), qs, gs)
    _fmt(m, out)
    rdir = eval_dir / "results"
    rdir.mkdir(parents=True, exist_ok=True)
    path = rdir / f"graph-{now().strftime('%Y%m%d-%H%M%S')}.json"
    manifest = {}
    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    path.write_text(json.dumps({"time": now().isoformat(timespec="seconds"), "search": {"area": AREA, "top_k": TOP_K, "min_score": DEFAULT_MIN_SCORE},
                                "pack_hash": manifest.get("pack_hash"), "graph_hash": (manifest.get("graph") or {}).get("graph_hash"),
                                "sysgraph_hash": (doc or {}).get("graph_hash"), **m}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out(f"결과 파일: {path.name}")
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("eval-graph", help="그래프 연결 시험(eval/ROUND3.md). --final이 있어야 돈다")
    p.add_argument("--graph-json", required=True, help="수집기가 만든 구성 정보 파일(plantcollect graph build --demo --out)")
    p.add_argument("--final", action="store_true", help="이 질문은 한 번만 쓴다. 반드시 함께 준다")


def run_cli(a, out) -> int:
    try:
        return run_eval_graph(Path(a.graph_json), final=a.final, out=out)
    except EvalGraphError as ex:
        out(f"실패: {ex}")
        return 1
