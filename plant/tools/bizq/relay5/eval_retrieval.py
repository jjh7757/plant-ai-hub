"""검색 평가(설계 AI 37, 5절). 모델 호출 없음. 겨냥(G) 질문만, 질문 글로 검색해 hit@k·MRR을 글자·뜻·하이브리드별로 센다.

    uv run python relay5/eval_retrieval.py --split m3 --modes text              # 서버 없이 글자 검색만
    uv run python relay5/eval_retrieval.py --split m3 --grid                    # m3 격자(서버 필요): k 4·6·8 x w_vec 0.5·1·2, settings.json을 쓴다
    uv run python relay5/eval_retrieval.py --split m4                           # settings.json의 값으로 단 한 번(결과 파일이 있으면 거절)

- hit@k: 질문의 정답 조각(rule_map) 가운데 하나라도 상위 k개에 있으면 1. MRR: 정답 조각 가운데 가장 앞 순위의 역수(상위 MRR_DEPTH개 안에 없으면 0).
- 설정 선택 규칙(설계 5절): 격자에서 하이브리드 hit@k가 가장 높은 것, 같으면 k가 작은 것. 그래도 같으면(설계에 없음) w_vec은 1, 0.5, 2 순으로 먼저 오는 것.
- m4는 설정을 보고 바꾸지 않는다: 결과 파일 results/m5e/retrieval_m4.json이 있으면 덮어쓰지 않고 거절한다.
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(HERE))

import retrieve  # noqa: E402
import rule_map  # noqa: E402

RESULTS = BIZQ / "results" / "m5e"
QUESTIONS = {"m3": BIZQ / "questions" / "m3" / "questions.toml", "m4": BIZQ / "questions" / "m4" / "questions.toml"}
GRID_K = (4, 6, 8)
GRID_W = (0.5, 1.0, 2.0)
W_PREF = {1.0: 0, 0.5: 1, 2.0: 2}
MRR_DEPTH = 50


class AlreadyMeasured(SystemExit):
    pass


def load_targets(split: str, path: Path | None = None) -> list[dict]:
    with open(path or QUESTIONS[split], "rb") as f:
        qs = tomllib.load(f)["question"]
    return [{"id": q["id"], "question": q["question"], "rule": q["rule"]} for q in qs if q.get("kind") == "target"]


def gold_chunks(rules: dict, rule: str) -> set[str]:
    return set(rules[rule]["chunk_ids"])


def evaluate(retriever: retrieve.Retriever, questions: list[dict], rules: dict, k: int) -> dict:
    """한 방식·설정으로 모든 질문을 검색한다."""
    per, hits, rr = [], 0, 0.0
    for q in questions:
        gold = gold_chunks(rules, q["rule"])
        ranked = [x["id"] for x in retriever.search(q["question"], max(k, MRR_DEPTH))]
        hit = bool(gold & set(ranked[:k]))
        first = next((i for i, c in enumerate(ranked[:MRR_DEPTH], 1) if c in gold), None)
        hits += hit
        rr += (1.0 / first) if first else 0.0
        per.append({"id": q["id"], "rule": q["rule"], "kind": rules[q["rule"]]["kind"], "hit": hit, "first_rank": first, "top": ranked[:k]})
    n = len(questions)
    return {"n": n, "hit_at_k": round(hits / n, 6) if n else None, "hits": hits, "mrr": round(rr / n, 6) if n else None, "per_question": per}


def choose(grid: list[dict]) -> dict:
    """격자 결과 [{k, w_vec, hits, ...}]에서 설계 5절 규칙으로 하나를 고른다."""
    return sorted(grid, key=lambda g: (-g["hits"], g["k"], W_PREF.get(g["w_vec"], 9), g["w_vec"]))[0]


def run_grid(chunks, vectors, embed_query, questions, rules) -> dict:
    text = retrieve.Retriever(chunks, mode="text")
    vec = retrieve.Retriever(chunks, vectors, embed_query, "vector")
    grid = []
    for w in GRID_W:
        hyb = retrieve.Retriever(chunks, vectors, embed_query, "hybrid", w_vec=w)
        for k in GRID_K:
            r = evaluate(hyb, questions, rules, k)
            grid.append({"k": k, "w_vec": w, "hits": r["hits"], "hit_at_k": r["hit_at_k"], "mrr": r["mrr"]})
    best = choose(grid)
    by_k = {str(k): {"text": evaluate(text, questions, rules, k)["hit_at_k"], "vector": evaluate(vec, questions, rules, k)["hit_at_k"]} for k in GRID_K}
    return {"split": "m3", "n": len(questions), "grid": grid, "chosen": {"k": best["k"], "w_vec": best["w_vec"]}, "text_vector_by_k": by_k}


def run_once(chunks, vectors, embed_query, questions, rules, k: int, w_vec: float, modes=retrieve.MODES) -> dict:
    out = {}
    for mode in modes:
        r = retrieve.Retriever(chunks, vectors, embed_query, mode, w_vec=w_vec) if mode != "text" else retrieve.Retriever(chunks, mode="text")
        out[mode] = evaluate(r, questions, rules, k)
    return out


def _fmt(res: dict) -> str:
    return " / ".join(f"{m}: hit@k {v['hits']}/{v['n']} ({v['hit_at_k']:.3f}), MRR {v['mrr']:.3f}" for m, v in res.items())


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=("m3", "m4"), required=True)
    ap.add_argument("--k", type=int)
    ap.add_argument("--w-vec", type=float)
    ap.add_argument("--grid", action="store_true", help="m3 전용 격자 + settings.json 쓰기")
    ap.add_argument("--modes", default="text,vector,hybrid")
    ap.add_argument("--url", default=retrieve.DEFAULT_URL)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--settings", type=Path, default=retrieve.SETTINGS)
    args = ap.parse_args(argv)
    modes = tuple(m for m in args.modes.split(",") if m)
    if args.grid and args.split != "m3":
        ap.error("--grid는 m3 전용입니다(m4는 설정을 정하지 않고 한 번만 잽니다)")
    if args.split == "m4" and set(modes) != set(retrieve.MODES):
        ap.error("m4는 한 번뿐이라 글자·뜻·하이브리드 셋을 모두 잽니다(--modes를 바꿀 수 없습니다)")
    out_path = args.results / f"retrieval_{args.split}.json"
    if args.split == "m4" and out_path.exists():
        raise AlreadyMeasured(f"m4 검색 평가는 한 번만 잽니다. 이미 있습니다: {out_path}. 덮어쓰지 않고 멈춥니다.")
    questions = load_targets(args.split)
    rules = rule_map.load()
    chunks = retrieve.load_chunks()
    need_server = args.grid or any(m != "text" for m in modes)
    try:
        vectors = retrieve.load_vectors(chunks) if need_server else None
        embed_query = retrieve.make_query_embedder(args.url) if need_server else None
        if args.grid:
            res = run_grid(chunks, vectors, embed_query, questions, rules)
            args.settings.write_text(json.dumps({"k": res["chosen"]["k"], "w_vec": res["chosen"]["w_vec"], "rrf_k": retrieve.RRF_K, "candidates": retrieve.CANDIDATES,
                                                 "chosen_on": "m3", "rule": "하이브리드 hit@k 최대, 같으면 k가 작은 것(그다음 w_vec 1, 0.5, 2 순)"},
                                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
            for g in res["grid"]:
                print(f"k={g['k']} w_vec={g['w_vec']}: hit@k {g['hits']}/{res['n']} MRR {g['mrr']:.3f}")
            print(f"고른 값: {res['chosen']} -> {args.settings}")
        else:
            if args.split == "m4":
                s = retrieve.load_settings(args.settings)
                k, w = s["k"], s["w_vec"]
                if (args.k and args.k != k) or (args.w_vec and args.w_vec != w):
                    ap.error("m4는 settings.json의 값으로만 잽니다(--k·--w-vec로 바꿀 수 없습니다)")
            else:
                k, w = args.k or 6, args.w_vec or 1.0
            res = {"split": args.split, "k": k, "w_vec": w, "n": len(questions), "by_mode": run_once(chunks, vectors, embed_query, questions, rules, k, w, modes)}
            print(f"{args.split} 겨냥 {len(questions)}문항, k={k}, w_vec={w}")
            print(_fmt(res["by_mode"]))
    except retrieve.VectorError as ex:
        print(f"멈춥니다: {ex}", file=sys.stderr)
        return 2
    args.results.mkdir(parents=True, exist_ok=True)
    if args.split == "m4":
        with open(out_path, "x", encoding="utf-8", newline="\n") as f:  # x: 이미 있으면 실패(한 번만)
            f.write(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    else:
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"결과: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
