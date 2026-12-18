"""`plantkb eval`: 검색 시험 실행기(설계 AI 16의 8.2절). 모델 요금 없음.

질문 `eval/questions-<split>.toml`의 `[[q]]`(id, bucket, ko, en, want)와 정답 `eval/gold-<split>.toml`의 `[[g]]`(id, cards, children)로
언어마다 따로 잰다. `--split test`는 `--final`이 있어야만 돌고, 돌리면 `eval/results/`에 시각이 든 결과 파일을 남긴다(몇 번 돌렸는지 남게).
"""

from __future__ import annotations

import json
import time
import tomllib
from datetime import datetime
from pathlib import Path

from .paths import EVAL_DIR, PACK_DIR
from .search import Index

NONE_BUCKET = "없음"
AREAS = ("보안", "운영")


class EvalError(Exception):
    pass


def load_split(split: str, eval_dir: Path = EVAL_DIR) -> tuple[list[dict], dict[str, dict]]:
    qp, gp = eval_dir / f"questions-{split}.toml", eval_dir / f"gold-{split}.toml"
    for p in (qp, gp):
        if not p.exists():
            raise EvalError(f"파일이 없다: {p.name}")
    with open(qp, "rb") as f:
        qs = tomllib.load(f).get("q", [])
    with open(gp, "rb") as f:
        gs = {g["id"]: g for g in tomllib.load(f).get("g", [])}
    missing = [q["id"] for q in qs if q["id"] not in gs]
    if missing:
        raise EvalError(f"정답이 없는 질문: {', '.join(missing[:10])}")
    return qs, gs


def is_hit(card_id: str, gold: dict) -> bool:
    cards = gold.get("cards", [])
    if card_id in cards:
        return True
    return bool(gold.get("children")) and any(card_id.startswith(c + ".") for c in cards)


def first_rank(results: list[dict], gold: dict) -> int:
    """첫 정답의 순위(1부터). 없으면 0."""
    for n, r in enumerate(results, 1):
        if is_hit(r["id"], gold):
            return n
    return 0


def _ratio(a: float, b: int) -> float:
    return a / b if b else 0.0


def compute_metrics(index: Index, questions: list[dict], gold: dict[str, dict], lang: str, k: int = 5,
                    min_score: float | None = None, area_hint: bool = False) -> dict:
    per: list[dict] = []
    t_total = 0.0
    questions = [q for q in questions if not gold[q["id"]].get("skip")]
    for q in questions:
        query = q.get(lang, "")
        area = q["bucket"] if area_hint and q["bucket"] in AREAS else None
        t0 = time.perf_counter()
        res = index.search(query, area=area, top_k=k, min_score=min_score)
        t_total += time.perf_counter() - t0
        rank = 0 if q["bucket"] == NONE_BUCKET else first_rank(res, gold[q["id"]])
        per.append({"id": q["id"], "bucket": q["bucket"], "rank": rank, "n": len(res),
                    "top": [(r["id"], r["score"], r["title"]) for r in res[:3]]})

    def agg(rows: list[dict]) -> dict:
        ans = [r for r in rows if r["bucket"] != NONE_BUCKET]
        non = [r for r in rows if r["bucket"] == NONE_BUCKET]
        return {"answerable": len(ans), f"hit@{k}": _ratio(sum(1 for r in ans if r["rank"]), len(ans)),
                "hit@1": _ratio(sum(1 for r in ans if r["rank"] == 1), len(ans)),
                "mrr": _ratio(sum(1 / r["rank"] for r in ans if r["rank"]), len(ans)),
                "none_total": len(non), "none_answered": sum(1 for r in non if r["n"] > 0)}

    out = {"lang": lang, "k": k, "min_score": min_score, "area_hint": area_hint, "all": agg(per),
           "buckets": {b: agg([r for r in per if r["bucket"] == b]) for b in (*AREAS, NONE_BUCKET)
                       if any(r["bucket"] == b for r in per)},
           "avg_ms": 1000 * t_total / len(per) if per else 0.0,
           "misses": [{"id": r["id"], "bucket": r["bucket"], "top": r["top"]} for r in per
                      if r["bucket"] != NONE_BUCKET and not r["rank"]]}
    return out


def _fmt(m: dict, out) -> None:
    k = m["k"]
    out(f"[{m['lang']}] 최소 점수 {m['min_score']} · 영역 힌트 {'예' if m['area_hint'] else '아니오'}")
    for name, a in [("전체", m["all"]), *m["buckets"].items()]:
        if name == NONE_BUCKET:
            out(f"  {name}: 질문 {a['none_total']}개 중 결과를 낸 것 {a['none_answered']}개")
        else:
            out(f"  {name}: 정답 있는 질문 {a['answerable']}개 · hit@{k} {a[f'hit@{k}']:.3f} · hit@1 {a['hit@1']:.3f} · MRR {a['mrr']:.3f}"
                + (f" · 없음 묶음 결과 {a['none_answered']}/{a['none_total']}" if name == "전체" else ""))
    out(f"  질의 하나 평균 {m['avg_ms']:.2f}ms")
    if m["misses"]:
        out(f"  놓친 질문 {len(m['misses'])}개:")
        for x in m["misses"]:
            tops = " | ".join(f"{i} ({s})" for i, s, _ in x["top"]) or "결과 없음"
            out(f"    {x['id']} [{x['bucket']}] → {tops}")


def sweep_candidates(index: Index, questions: list[dict], lang: str, k: int, area_hint: bool) -> list[float]:
    tops: list[float] = []
    for q in questions:
        area = q["bucket"] if area_hint and q["bucket"] in AREAS else None
        res = index.search(q.get(lang, ""), area=area, top_k=k)
        tops.append(res[0]["score"] if res else 0.0)
    tops.sort()
    cands = {0.0}
    for i in range(1, 16):
        cands.add(round(tops[min(len(tops) - 1, len(tops) * i // 16)] * 2) / 2 if tops else 0.0)
    return sorted(cands)


def run_eval(split: str = "dev", final: bool = False, lang: str = "both", k: int = 5, min_score: float | None = None,
             area_hint: bool = False, sweep: bool = False, out=print, pack_dir: Path = PACK_DIR,
             eval_dir: Path = EVAL_DIR, now=datetime.now, stem: bool = False, retriever=None, settings: dict | None = None) -> int:
    is_test = split.startswith("test")
    if is_test and not final:
        raise EvalError(f"--split {split}는 --final을 함께 줘야 돌린다(시험용은 방식마다 한 번만 돌린다)")
    if is_test and sweep:
        raise EvalError("--sweep은 dev에서만 쓴다")
    qs, gs = load_split(split, eval_dir)
    index = retriever if retriever is not None else Index.load(pack_dir, stem=stem)
    langs = ["en", "ko"] if lang == "both" else [lang]
    results = []
    for lg in langs:
        if sweep:
            out(f"[{lg}] min_score 후보별 (정답 있는 질문 hit@{k}, 없음에 답을 낸 수)")
            out("  min_score   hit@%d   없음에 답을 냄" % k)
            for ms in sweep_candidates(index, qs, lg, k, area_hint):
                a = compute_metrics(index, qs, gs, lg, k, ms, area_hint)["all"]
                out(f"  {ms:8.1f}   {a[f'hit@{k}']:.3f}   {a['none_answered']}/{a['none_total']}")
        else:
            m = compute_metrics(index, qs, gs, lg, k, min_score, area_hint)
            _fmt(m, out)
            results.append(m)
    if is_test and results:
        rdir = eval_dir / "results"
        rdir.mkdir(parents=True, exist_ok=True)
        stamp = now().strftime("%Y%m%d-%H%M%S")
        path = rdir / f"{split}-{stamp}.json"
        path.write_text(json.dumps({"split": split, "time": now().isoformat(timespec="seconds"), "langs": langs, "k": k,
                                    "min_score": min_score, "area_hint": area_hint, "stem": stem, "settings": settings or {"mode": "text"}, "results": results},
                                   ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        out(f"결과 파일: {path.name}")
    return 0
