"""3차 측정(m3, 설계 AI 35)의 채점과 판정(설계 6절).

실행(results/m3/runs/<실행id>/)마다 정답과 견주고(`score.judge_one`, 34번 collect와 같은 판정 이름),
- 2부 겨냥 16문항: 문항별 맞힌 비율의 차이 d = B - A, 평균 d, 문항 단위 부호 뒤집기 순열 검정(정확 계산, 양쪽 p), 문턱 판정
- 2부 함정 8문항: 평균 d와 p만
- 1부 13문항: 문항별 A·B 맞힌 횟수, N14·N28 재현 판정
- 함께: 스키마 환각, 답 질의 수, 탐색 수, 답 못 낸 실행, 토큰·비용
을 `results/m3/report.json`에 쓰고 요약을 찍는다.

    uv run python relay3/collect_m3.py [--results results/m3]
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections import Counter
from fractions import Fraction
from math import lcm
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.append(str(HERE))

import score  # noqa: E402
from sqltool import SqlTool  # noqa: E402

import run_m3  # noqa: E402

RESULTS = BIZQ / "results" / "m3"
GOLD_M2 = BIZQ / "questions" / "m2" / "gold.json"
GOLD_M3 = BIZQ / "questions" / "m3" / "gold.json"
Q_M3 = BIZQ / "questions" / "m3" / "questions.toml"
CONDS = run_m3.CONDS
ANSWER_CMDS = ("sql", "answer-sql")
LOOK_CMDS = ("tables", "describe", "sample")
CORRECT = score.CORRECT

# 판정 문턱(설계 6절. 측정 전에 정했고 고치지 않는다)
B_WIN_MEAN = Fraction(1, 5)
SAME_MEAN = Fraction(1, 10)
ALPHA = Fraction(1, 20)


# ───────────── 순열 검정·판정 ─────────────

def permutation_test(ds: list[Fraction]) -> dict:
    """문항 단위 부호 뒤집기 순열 검정(정확 계산). 문항마다 d의 부호를 뒤집는 2^k가지 가운데
    평균의 절댓값이 관측값 이상인 비율이 양쪽 p다. 합의 분포를 정수로 세어 구한다."""
    k = len(ds)
    if k == 0:
        return {"k": 0, "mean": None, "p": None}
    L = lcm(*[d.denominator for d in ds]) if ds else 1
    ints = [int(d * L) for d in ds]
    dist = {0: 1}
    for v in ints:
        nxt: dict[int, int] = {}
        for s, c in dist.items():
            nxt[s + v] = nxt.get(s + v, 0) + c
            nxt[s - v] = nxt.get(s - v, 0) + c
        dist = nxt
    obs = abs(sum(ints))
    hit = sum(c for s, c in dist.items() if abs(s) >= obs)
    p = Fraction(hit, 2 ** k)
    return {"k": k, "mean": sum(ds) / k, "p": p}


def decide(mean: Fraction | None, p: Fraction | None) -> str:
    """설계 6절 문턱: 평균 d 0.2 이상이고 p<0.05면 "B가 낫다", -0.2 이하이고 p<0.05면 "A가 낫다",
    |평균 d|<0.1이면 "같다", 나머지는 "가를 수 없다"."""
    if mean is None:
        return "가를 수 없다"
    if mean >= B_WIN_MEAN and p < ALPHA:
        return "B가 낫다"
    if mean <= -B_WIN_MEAN and p < ALPHA:
        return "A가 낫다"
    if abs(mean) < SAME_MEAN:
        return "같다"
    return "가를 수 없다"


def _f(x: Fraction | None) -> float | None:
    return None if x is None else round(float(x), 6)


def group_stat(qids: list[str], per_q: dict) -> dict:
    have = [q for q in qids if per_q.get(q) and per_q[q]["d"] is not None]
    t = permutation_test([per_q[q]["d"] for q in have])
    k = len(have)
    return {"questions": len(qids), "used": t["k"], "mean_d": _f(t["mean"]), "p": _f(t["p"]),
            "verdict": decide(t["mean"], t["p"]),
            "mean_rate_A": _f(sum(per_q[q]["rate"]["A"] for q in have) / k) if k else None,
            "mean_rate_B": _f(sum(per_q[q]["rate"]["B"] for q in have) / k) if k else None}


# ───────────── 읽기 ─────────────

def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def load_golds(m2: Path = GOLD_M2, m3: Path = GOLD_M3) -> dict[str, dict]:
    g = {k: v for k, v in score.load_gold(m2).items() if k in run_m3.PART1}
    g.update(score.load_gold(m3))
    return g


def load_kinds(path: Path = Q_M3) -> dict[str, str]:
    with open(path, "rb") as f:
        return {q["id"]: q["kind"] for q in tomllib.load(f)["question"]}


def collect(results: Path = RESULTS, order_path: Path = run_m3.ORDER, db_dir: Path | None = None,
            gold: dict | None = None, kinds: dict | None = None, part1: list[str] | None = None) -> dict:
    runs_dir = results / "runs"
    order = run_m3.load_order(order_path)
    gold = gold or load_golds()
    kinds = kinds or load_kinds()
    part1 = part1 if part1 is not None else run_m3.PART1
    target = [q for q, k in kinds.items() if k == "target"]
    trap = [q for q, k in kinds.items() if k == "trap"]
    tool = SqlTool(db_dir) if db_dir else SqlTool()
    runs, per_cond = [], {c: {"queries": [], "answer_q": [], "look": [], "tok": Counter(), "cost": 0.0, "verdicts": Counter(),
                              "final_halluc": 0, "unfinished": 0, "no_answer_runs": 0, "status": Counter(), "n": 0} for c in CONDS}
    correct: dict[tuple[str, str], list[int]] = {}
    clients = Counter()
    try:
        for r in order:
            d = runs_dir / r["run_id"]
            if not d.is_dir():
                continue
            st = json.loads((d / "status.json").read_text(encoding="utf-8")) if (d / "status.json").is_file() else None
            clients[(st or {}).get("client", "?")] += 1
            ans_p = d / "answer.json"
            ans = json.loads(ans_p.read_text(encoding="utf-8")) if ans_p.is_file() else None
            v = score.judge_one(r["id"], gold[r["id"]], ans, tool)
            c = r["cond"]
            pc = per_cond[c]
            pc["n"] += 1
            pc["verdicts"][v["verdict"]] += 1
            pc["status"][(st or {}).get("status", "미완")] += 1
            if st is None:
                pc["unfinished"] += 1
            if ans is None or ans.get("no_answer"):
                pc["no_answer_runs"] += 1
            if v.get("error") and score._HALLUCINATION.search(v["error"]):
                pc["final_halluc"] += 1
            n_ans = n_look = 0
            for q in _jsonl(d / "log.jsonl"):
                if q["refused"]:
                    continue
                if q["cmd"] in ANSWER_CMDS:
                    pc["queries"].append({"id": r["id"], "sql": q.get("sql"), "error": q.get("error")})
                if q["cmd"] == "sql":
                    n_ans += 1
                if q["cmd"] in LOOK_CMDS:
                    n_look += 1
            pc["answer_q"].append(n_ans)
            pc["look"].append(n_look)
            for a in _jsonl(d / "api.jsonl"):
                u = a.get("usage")
                if not u:
                    continue
                pc["tok"]["input"] += u.get("input_tokens") or 0
                pc["tok"]["cache_write"] += u.get("cache_creation_input_tokens") or 0
                pc["tok"]["cache_read"] += u.get("cache_read_input_tokens") or 0
                pc["tok"]["output"] += u.get("output_tokens") or 0
                pc["cost"] += a.get("cost_usd") or run_m3.cost_usd(u)
            correct.setdefault((r["id"], c), []).append(int(v["verdict"] in CORRECT))
            runs.append({"run_id": r["run_id"], "id": r["id"], "cond": c, "rep": r["rep"], "verdict": v["verdict"],
                         "status": (st or {}).get("status")})
    finally:
        tool.close()

    per_q: dict[str, dict] = {}
    for qid in {q for q, _ in correct}:
        n = {c: len(correct.get((qid, c), [])) for c in CONDS}
        k = {c: sum(correct.get((qid, c), [])) for c in CONDS}
        if not (n["A"] and n["B"]):
            per_q[qid] = {"correct": k, "n": n, "rate": {"A": 0, "B": 0}, "d": None}
            continue
        rate = {c: Fraction(k[c], n[c]) for c in CONDS}
        per_q[qid] = {"correct": k, "n": n, "rate": rate, "d": rate["B"] - rate["A"]}

    def clean(pq):
        return {q: {"correct": v["correct"], "n": v["n"], "rate": {c: _f(Fraction(v["rate"][c])) for c in CONDS},
                    "d": _f(v["d"])} for q, v in sorted(pq.items())}

    part1_rows = {q: {"A": per_q[q]["correct"]["A"], "B": per_q[q]["correct"]["B"], "n": per_q[q]["n"]["A"]}
                  for q in part1 if q in per_q}
    repro = {}
    for q in ("N14", "N28"):
        if q in part1_rows:
            repro[q] = part1_rows[q]["B"] >= 4 and part1_rows[q]["A"] <= 1
    reproduced = bool(repro) and len(repro) == 2 and all(repro.values())

    conds = {}
    for c, pc in per_cond.items():
        n = pc["n"]
        conds[c] = {
            "runs": n, "unfinished_runs": pc["unfinished"], "verdicts": dict(pc["verdicts"]), "status": dict(pc["status"]),
            "no_answer_or_missing_runs": pc["no_answer_runs"],
            "fabricated": pc["verdicts"].get("fabricated", 0),
            "schema_hallucination_query_log": score.count_schema_hallucinations(pc["queries"]),
            "final_sql_schema_hallucination": pc["final_halluc"],
            "avg_answer_queries_per_run": round(sum(pc["answer_q"]) / n, 2) if n else 0.0,
            "avg_looks_per_run": round(sum(pc["look"]) / n, 2) if n else 0.0,
            "tokens": dict(pc["tok"]), "cost_usd": round(pc["cost"], 4),
        }
    report = {
        "runs_collected": len(runs), "runs_expected": len(order), "clients": dict(clients),
        "target16": group_stat(target, per_q), "trap8": group_stat(trap, per_q),
        "part1": {"per_question": part1_rows, "n14_n28_repro": repro, "reproduced": reproduced,
                  "text": "34번의 차이가 재현됐다" if reproduced else "34번의 차이는 우연이었을 수 있다"},
        "per_question": clean(per_q), "by_cond": conds,
        "total_cost_usd": round(sum(c["cost_usd"] for c in conds.values()), 4),
        "trap_note": ("B가 함정에서 A보다 낮음: 온톨로지를 참고 자료로 주면 비슷한 개념을 따라가는 실수가 생긴다"
                      if (group_stat(trap, per_q)["mean_d"] or 0) < 0 else None),
        "runs": runs,
    }
    return report


def summary(rep: dict) -> str:
    L = []
    if set(rep["clients"]) - {"live"}:
        L.append(f"[주의] 실제 API가 아닌 실행이 섞여 있습니다: {rep['clients']}")
    L.append(f"실행 {rep['runs_collected']}/{rep['runs_expected']}개 수집")
    for key, name in (("target16", "2부 겨냥 16문항(주 판정)"), ("trap8", "2부 함정 8문항(숫자만)")):
        g = rep[key]
        L.append(f"{name}: 평균 d {g['mean_d']}, p {g['p']}, A 비율 {g['mean_rate_A']} / B 비율 {g['mean_rate_B']}"
                 + (f" => {g['verdict']}" if key == "target16" else ""))
    L.append("1부(맞힌 횟수 A/B): " + ", ".join(f"{q} {v['A']}/{v['B']}" for q, v in rep["part1"]["per_question"].items()))
    L.append(f"1부 N14·N28: {rep['part1']['n14_n28_repro']} => {rep['part1']['text']}")
    L.append("| 지표 | A | B |\n|---|---|---|")
    bc = rep["by_cond"]
    rows = [("실행 수", "runs"), ("미완 실행", "unfinished_runs"), ("답 없음·미제출 실행", "no_answer_or_missing_runs"),
            ("지어낸 답", "fabricated"), ("최종 SQL 스키마 환각", "final_sql_schema_hallucination"),
            ("sql 질의 수 평균(실행당)", "avg_answer_queries_per_run"), ("탐색 수 평균(실행당)", "avg_looks_per_run"),
            ("비용(달러)", "cost_usd")]
    for name, key in rows:
        L.append(f"| {name} | {bc['A'][key]} | {bc['B'][key]} |")
    L.append(f"| 스키마 환각(질의 기록) | {bc['A']['schema_hallucination_query_log']['schema_hallucination']} | {bc['B']['schema_hallucination_query_log']['schema_hallucination']} |")
    L.append(f"| 판정 | {bc['A']['verdicts']} | {bc['B']['verdicts']} |")
    L.append(f"| 토큰 | {bc['A']['tokens']} | {bc['B']['tokens']} |")
    L.append(f"총 비용 ${rep['total_cost_usd']}")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--order", type=Path, default=run_m3.ORDER)
    args = ap.parse_args(argv)
    rep = collect(args.results, args.order)
    args.results.mkdir(parents=True, exist_ok=True)
    (args.results / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(summary(rep))
    print(f"결과: {args.results / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
