"""중계 측정의 답과 질의 기록을 모아 채점한다(설계 AI 33, 7절 3단계).

작업 폴더들의 answer.json·log.jsonl을 조건별로 모아 answers_A.jsonl, queries_A.jsonl(B도 같음)을 쓰고
questions/score.py로 채점해 report_A.json, report_B.json을 만든다. 답이 없는 쌍은 "답을 내지 않음"으로 센다.

    uv run python relay/collect.py --run r1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))

import score  # noqa: E402
from sqltool import SqlTool  # noqa: E402

DEFAULT_BASE = Path("C:/Users/jjh7757/AppData/Local/Temp/claude/s/227252159786/scratchpad/bizq-run")
RESULTS = BIZQ / "results"


def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def collect(run: str, base: Path = DEFAULT_BASE, results: Path = RESULTS, gold_path: Path = score.GOLD,
            db_dir: Path | None = None) -> dict:
    order = json.loads((HERE / "order.json").read_text(encoding="utf-8"))["pairs"]
    out_dir = results / run
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = score.load_gold(gold_path)
    meta = score.load_meta()
    reports = {}
    for cond in "AB":
        answers, queries, sql_counts, no_answer_given = [], [], [], 0
        for p in (p for p in order if p["cond"] == cond):
            d = base / run / f"{p['seq']:02d}-{p['id']}-{cond}"
            if not d.is_dir():
                continue  # 아직 만들지 않은 쌍(마른 실행 등). 채점에서는 답을 내지 않음으로 센다
            ans = d / "answer.json"
            if ans.is_file():
                a = json.loads(ans.read_text(encoding="utf-8"))
                a["id"] = p["id"]
                answers.append(a)
            n = 0
            for r in _jsonl(d / "log.jsonl"):
                if r["cmd"] in ("sql", "answer-sql") and not r["refused"]:
                    queries.append({"id": p["id"], "sql": r.get("sql"), "error": r.get("error")})
                if r["cmd"] == "sql" and not r["refused"]:
                    n += 1
            sql_counts.append(n)
        (out_dir / f"answers_{cond}.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in answers), encoding="utf-8", newline="\n")
        (out_dir / f"queries_{cond}.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in queries), encoding="utf-8", newline="\n")
        tool = SqlTool(db_dir) if db_dir else SqlTool()
        try:
            rep = score.score(answers, gold, tool, queries, meta)
        finally:
            tool.close()
        rep["avg_sql_per_pair"] = round(sum(sql_counts) / len(sql_counts), 2) if sql_counts else 0.0
        rep["pairs_run"] = len(sql_counts)
        rep["answers_given"] = len(answers)
        (out_dir / f"report_{cond}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        reports[cond] = rep
    return reports


def table(reports: dict) -> str:
    a, b = reports["A"], reports["B"]
    quads = sorted(set(a["by_quadrant"]) | set(b["by_quadrant"]))

    def acc(r, q=None):
        g = r if q is None else r["by_quadrant"].get(q, {"correct": 0, "total": 0})
        return f"{g['correct']}/{g['total']}" + (f" ({g['correct'] / g['total']:.1%})" if g["total"] else "")

    rows = [("정답(전체)", acc(a), acc(b))]
    rows += [(f"정답(분면 {q})", acc(a, q), acc(b, q)) for q in quads]
    rows += [("스키마 환각(질의 기록)", a["query_log"]["schema_hallucination"], b["query_log"]["schema_hallucination"]),
             ("스키마 환각(최종 SQL)", a["final_sql_schema_hallucination"], b["final_sql_schema_hallucination"]),
             ("지어낸 답", a["fabricated"], b["fabricated"]),
             ("답을 내지 않음", a["verdicts"]["missing"], b["verdicts"]["missing"]),
             ("질의 수 평균(sql, 쌍당)", a["avg_sql_per_pair"], b["avg_sql_per_pair"])]
    lines = ["| 지표 | A | B |", "|---|---|---|"] + [f"| {n} | {x} | {y} |" for n, x, y in rows]
    return "\n".join(lines)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--base", type=Path, default=DEFAULT_BASE)
    ap.add_argument("--results", type=Path, default=RESULTS)
    args = ap.parse_args()
    reports = collect(args.run, args.base, args.results)
    print(table(reports))
    print(f"결과: {args.results / args.run}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
