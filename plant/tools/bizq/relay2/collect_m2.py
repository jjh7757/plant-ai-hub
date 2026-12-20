"""2차 측정(m2)의 답과 질의 기록을 모아 조건별로 채점한다(설계 AI 34, 5절).

작업 폴더들의 answer.json·log.jsonl을 조건(A·B·C)별로 모아 results/<run>/에 answers_X.jsonl, queries_X.jsonl,
report_X.json을 쓰고 표를 찍는다. 채점은 questions/score.py 그대로, 정답은 questions/m2/gold.json.

    uv run python relay2/collect_m2.py --run m2
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))

import score  # noqa: E402
from sqltool import SqlTool  # noqa: E402

DEFAULT_BASE = Path("C:/Users/jjh7757/AppData/Local/Temp/claude/s/227252159786/scratchpad/bizq-run")
RESULTS = BIZQ / "results"
ORDER = HERE / "order_m2.json"
GOLD = BIZQ / "questions" / "m2" / "gold.json"
QUESTIONS = BIZQ / "questions" / "m2" / "questions.toml"
CONDS = "ABC"
REJECT_CODES = ("unknown_class", "unknown_property", "not_on_class")
ANSWER_CMDS = {"A": ("sql", "answer-sql"), "B": ("sql", "answer-sql"), "C": ("query", "answer-query")}
LOOK_CMDS = {"A": ("tables", "describe", "sample"), "B": ("tables", "describe", "sample"),
             "C": ("classes", "describe-class", "sample")}


def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def collect(run: str, base: Path = DEFAULT_BASE, results: Path = RESULTS, gold_path: Path = GOLD,
            questions_path: Path = QUESTIONS, order_path: Path = ORDER, db_dir: Path | None = None) -> dict:
    order = json.loads(order_path.read_text(encoding="utf-8"))["pairs"]
    out_dir = results / run
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = score.load_gold(gold_path)
    meta = score.load_meta(questions_path)
    reports = {}
    for cond in CONDS:
        answers, queries = [], []
        ans_counts, look_counts = [], []
        reject = Counter()
        for p in (p for p in order if p["cond"] == cond):
            d = base / run / f"{p['seq']:03d}-{p['id']}-{cond}"
            if not d.is_dir():
                continue
            ans = d / "answer.json"
            if ans.is_file():
                a = json.loads(ans.read_text(encoding="utf-8"))
                a["id"] = p["id"]
                answers.append(a)
            n_ans = n_look = 0
            for r in _jsonl(d / "log.jsonl"):
                if r["refused"]:
                    continue
                if r["cmd"] in ANSWER_CMDS[cond]:
                    queries.append({"id": p["id"], "sql": r.get("sql"), "error": r.get("error")})
                if r["cmd"] == ANSWER_CMDS[cond][0]:
                    n_ans += 1
                if r["cmd"] in LOOK_CMDS[cond]:
                    n_look += 1
                if cond == "C" and r.get("reason_code"):
                    reject[r["reason_code"]] += 1
            ans_counts.append(n_ans)
            look_counts.append(n_look)
        (out_dir / f"answers_{cond}.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in answers), encoding="utf-8", newline="\n")
        (out_dir / f"queries_{cond}.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in queries), encoding="utf-8", newline="\n")
        tool = SqlTool(db_dir) if db_dir else SqlTool()
        try:
            rep = score.score(answers, gold, tool, queries, meta)
        finally:
            tool.close()
        n = len(ans_counts)
        rep["pairs_run"] = n
        rep["answers_given"] = len(answers)
        rep["avg_answer_queries_per_pair"] = round(sum(ans_counts) / n, 2) if n else 0.0
        rep["avg_looks_per_pair"] = round(sum(look_counts) / n, 2) if n else 0.0
        if cond == "C":
            rep["reject_by_reason"] = dict(sorted(reject.items()))
            rep["schema_hallucination_c"] = sum(reject[c] for c in REJECT_CODES)
        # 표현 범위: 답이 있는 문항 중 no-answer로 냈거나 답을 내지 않은 수(답 없음 문항은 따로)
        by_id = {r["id"]: r["verdict"] for r in rep["results"]}
        ans_ids = [q for q, g in gold.items() if not g.get("no_answer")]
        none_ids = [q for q, g in gold.items() if g.get("no_answer")]
        rep["range"] = {
            "answerable": len(ans_ids),
            "no_answer_or_missing": sum(by_id.get(q) in ("no_answer_on_answerable", "missing") for q in ans_ids),
            "no_answer_questions": len(none_ids),
            "no_answer_questions_correct": sum(by_id.get(q) == "correct_no_answer" for q in none_ids),
        }
        (out_dir / f"report_{cond}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        reports[cond] = rep
    return reports


def table(reports: dict) -> str:
    def acc(r, q=None):
        g = r if q is None else r["by_quadrant"].get(q, {"correct": 0, "total": 0})
        return f"{g['correct']}/{g['total']}" + (f" ({g['correct'] / g['total']:.1%})" if g["total"] else "")

    quads = sorted({q for r in reports.values() for q in r["by_quadrant"]})
    rows = [("정답(전체)", [acc(reports[c]) for c in CONDS])]
    rows += [(f"정답(분면 {q})", [acc(reports[c], q) for c in CONDS]) for q in quads]
    c = reports["C"]
    rows += [
        ("스키마 환각(A·B 질의 기록 / C 거절 수)", [reports["A"]["query_log"]["schema_hallucination"],
                                           reports["B"]["query_log"]["schema_hallucination"], c["schema_hallucination_c"]]),
        ("스키마 환각(최종 SQL)", [reports[x]["final_sql_schema_hallucination"] for x in CONDS]),
        ("표현 범위: 답 있는 문항 중 no-answer·미제출", [f"{reports[x]['range']['no_answer_or_missing']}/{reports[x]['range']['answerable']}" for x in CONDS]),
        ("답 없음 문항 정답", [f"{reports[x]['range']['no_answer_questions_correct']}/{reports[x]['range']['no_answer_questions']}" for x in CONDS]),
        ("지어낸 답", [reports[x]["fabricated"] for x in CONDS]),
        ("답을 내지 않음", [reports[x]["verdicts"]["missing"] for x in CONDS]),
        ("답 질의 수 평균(A·B sql, C query, 쌍당)", [reports[x]["avg_answer_queries_per_pair"] for x in CONDS]),
        ("탐색 수 평균(쌍당)", [reports[x]["avg_looks_per_pair"] for x in CONDS]),
    ]
    lines = ["| 지표 | A | B | C |", "|---|---|---|---|"] + [f"| {n} | " + " | ".join(str(v) for v in vals) + " |" for n, vals in rows]
    lines += ["", "C 거절 까닭별 수: " + (", ".join(f"{k} {v}" for k, v in c["reject_by_reason"].items()) or "없음")]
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
