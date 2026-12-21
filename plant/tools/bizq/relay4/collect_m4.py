"""4차 측정(m4, 설계 AI 36)의 채점과 판정(설계 6절).

실행(results/m4/runs/<실행id>/)마다 정답과 견주고(`score.judge_one`), 첫 답(answer_first.json)도 따로 견준다.
- 2부 m4 겨냥 16문항: 문항별 맞힌 비율의 차이 d = D - A2, 평균 d, 문항 단위 부호 뒤집기 순열 검정, 문턱 판정(주 판정)
- 2부 함정 8문항: 평균 d와 p만
- 3부 m2 44문항: 평균 d. -0.05 이상이면 "범위 밖을 해치지 않는다". 범위 안 13·밖 31도 나눠 적는다(판정 없음)
- 1부 m3 24문항(개발 세트): 평균 d만. 판정하지 않는다
- 함께: 비용·요청·시간·조회 수, 검토가 바꾼 답, 검사 알림과 헛알림, 틀린 답의 갈래, 스키마 환각, 지어낸 답, 답 없음

    uv run python relay4/collect_m4.py [--results results/m4] [--order relay4/order_m4.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.append(str(HERE))
sys.path.append(str(BIZQ / "relay3"))

import score  # noqa: E402
from sqltool import SqlTool  # noqa: E402

import collect_m3  # noqa: E402
import run_m4  # noqa: E402

RESULTS = run_m4.RESULTS
GOLD_M2 = BIZQ / "questions" / "m2" / "gold.json"
GOLD_M3 = BIZQ / "questions" / "m3" / "gold.json"
GOLD_M4 = BIZQ / "questions" / "m4" / "gold.json"
CONDS = run_m4.CONDS  # ("A2", "D")
CORRECT = score.CORRECT
LOOK_CMDS = ("tables", "describe", "sample")
CONCEPT_CMDS = ("concept_search", "concept_get")
ANSWER_CMDS = ("sql", "answer-sql")
IN_SCOPE = ["N01", "N09", "N14", "N16", "N18", "N20", "N23", "N24", "N28", "N34", "N35", "N39", "N40"]  # 3부 범위 안 13문항
D_WIN_MEAN, SAME_MEAN, ALPHA = collect_m3.B_WIN_MEAN, collect_m3.SAME_MEAN, collect_m3.ALPHA
HARM_FLOOR = Fraction(-1, 20)  # 3부: 평균 d가 -0.05 이상이면 해치지 않는다
CODE7 = re.compile(r"^\d{7}$")
BRANCHES = ("naive와 같음", "코드값 미해석", "0·빈 행을 더함", "그 밖")


def decide(mean, p) -> str:
    """설계 6절: 평균 d 0.2 이상이고 p<0.05면 "D가 낫다", -0.2 이하이고 p<0.05면 "A2가 낫다", |평균 d|<0.1이면 "같다", 나머지 "가를 수 없다"."""
    if mean is None:
        return "가를 수 없다"
    if mean >= D_WIN_MEAN and p < ALPHA:
        return "D가 낫다"
    if mean <= -D_WIN_MEAN and p < ALPHA:
        return "A2가 낫다"
    if abs(mean) < SAME_MEAN:
        return "같다"
    return "가를 수 없다"


def _f(x):
    return None if x is None else round(float(x), 6)


def group_stat(qids: list[str], per_q: dict, with_verdict: bool = True) -> dict:
    have = [q for q in qids if per_q.get(q) and per_q[q]["d"] is not None]
    t = collect_m3.permutation_test([per_q[q]["d"] for q in have])
    k = len(have)
    out = {"questions": len(qids), "used": t["k"], "mean_d": _f(t["mean"]), "p": _f(t["p"]),
           "mean_rate_A2": _f(sum(per_q[q]["rate"]["A2"] for q in have) / k) if k else None,
           "mean_rate_D": _f(sum(per_q[q]["rate"]["D"] for q in have) / k) if k else None}
    if with_verdict:
        out["verdict"] = decide(t["mean"], t["p"])
    return out


def _jsonl(path: Path) -> list[dict]:
    return collect_m3._jsonl(path)


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def load_golds(m2: Path = GOLD_M2, m3: Path = GOLD_M3, m4: Path = GOLD_M4) -> dict[str, dict]:
    g = {}
    for p in (m2, m3, m4):
        if p.is_file():
            g.update(score.load_gold(p))
    return g


def load_kinds(*paths: Path) -> dict[str, str]:
    out = {}
    for path in paths or (run_m4.Q_M3, run_m4.Q_M4):
        if path.is_file():
            with open(path, "rb") as f:
                out.update({q["id"]: q.get("kind") for q in tomllib.load(f)["question"]})
    return out


# ───────────── 틀린 답의 갈래 ─────────────

def classify_wrong(gold: dict, got: dict, naive: dict | None) -> str:
    """결과가 정답과 다른 답(wrong_result)을 네 갈래로 나눈다(35번 사후 분석과 같은 기준, 스크립트로).
    naive와 같음 > 코드값 미해석(정답에 없는 7자리 코드값이 나옴) > 0·빈 행을 더함(행이 더 많고 0·NULL·빈 칸 행이 늘었음) > 그 밖."""
    if naive and naive.get("ok") and not naive.get("truncated") and score.compare({"columns": naive["columns"], "rows": naive["rows"]}, got)[0]:
        return BRANCHES[0]

    def cells(res):
        return [v for r in res["rows"] for v in r]

    g_codes = sum(1 for v in cells(gold) if isinstance(v, str) and CODE7.match(v))
    m_codes = sum(1 for v in cells(got) if isinstance(v, str) and CODE7.match(v))
    if m_codes > g_codes:
        return BRANCHES[1]

    def empties(res):
        return sum(1 for r in res["rows"] if any(v is None or v == "" or (isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0) for v in r))

    if len(got["rows"]) > len(gold["rows"]) and empties(got) > empties(gold):
        return BRANCHES[2]
    return BRANCHES[3]


# ───────────── 수집 ─────────────

def collect(results: Path = RESULTS, order_path: Path = run_m4.ORDER, db_dir: Path | None = None, gold: dict | None = None,
            kinds: dict | None = None, parts: dict[int, list[str]] | None = None, runs_dir: Path | None = None) -> dict:
    runs_dir = runs_dir or results / "runs"
    order = run_m4.load_order(order_path)
    gold = gold or load_golds()
    kinds = kinds if kinds is not None else load_kinds()
    parts = parts or run_m4.part_ids()
    part_of = {q: p for p, ids in parts.items() for q in ids}
    tool = SqlTool(db_dir) if db_dir else SqlTool()
    sql_cache: dict[str, dict] = {}

    def run_sql(sql):
        if sql not in sql_cache:
            sql_cache[sql] = tool.run_sql(sql)
        return sql_cache[sql]

    def new_pc():
        return {"n": 0, "verdicts": Counter(), "status": Counter(), "queries": [], "answer_q": [], "look": [], "concept": [],
                "tok": Counter(), "cost": 0.0, "requests": 0, "seconds": 0.0, "final_halluc": 0, "unfinished": 0, "no_answer_runs": 0,
                "review": Counter(), "reviewed_runs": 0, "alert_runs": 0, "alerts": 0, "alert_kinds": Counter(), "false_alert_runs": 0,
                "false_alert_kinds": Counter(), "branches": Counter(), "first_wrong_final_wrong": 0}

    per_cond = {c: new_pc() for c in CONDS}
    correct: dict[tuple[str, str], list[int]] = {}
    runs, clients = [], Counter()
    try:
        for r in order:
            d = runs_dir / r["run_id"]
            if not d.is_dir() or r["id"] not in gold:
                continue
            st = _load_json(d / "status.json")
            clients[(st or {}).get("client", "?")] += 1
            ans = _load_json(d / "answer.json")
            first = _load_json(d / "answer_first.json")
            g = gold[r["id"]]
            v = score.judge_one(r["id"], g, ans, tool)
            vf = score.judge_one(r["id"], g, first, tool) if first is not None else None
            c = r["cond"]
            pc = per_cond[c]
            pc["n"] += 1
            pc["verdicts"][v["verdict"]] += 1
            pc["status"][(st or {}).get("status", "미완")] += 1
            if st is None:
                pc["unfinished"] += 1
            else:
                pc["requests"] += st.get("requests") or 0
                pc["seconds"] += st.get("seconds") or 0.0
            if ans is None or ans.get("no_answer"):
                pc["no_answer_runs"] += 1
            if v.get("error") and score._HALLUCINATION.search(v["error"]):
                pc["final_halluc"] += 1
            n_sql = n_look = n_con = 0
            for q in _jsonl(d / "log.jsonl"):
                if q["refused"]:
                    continue
                if q["cmd"] in ANSWER_CMDS:
                    pc["queries"].append({"id": r["id"], "sql": q.get("sql"), "error": q.get("error")})
                if q["cmd"] == "sql":
                    n_sql += 1
                if q["cmd"] in LOOK_CMDS:
                    n_look += 1
                if q["cmd"] in CONCEPT_CMDS:
                    n_con += 1
            pc["answer_q"].append(n_sql)
            pc["look"].append(n_look)
            pc["concept"].append(n_con)
            for a in _jsonl(d / "api.jsonl"):
                u = a.get("usage")
                if not u:
                    continue
                pc["tok"]["input"] += u.get("input_tokens") or 0
                pc["tok"]["cache_write"] += u.get("cache_creation_input_tokens") or 0
                pc["tok"]["cache_read"] += u.get("cache_read_input_tokens") or 0
                pc["tok"]["output"] += u.get("output_tokens") or 0
                pc["cost"] += a.get("cost_usd") or run_m4.cost_usd(u)
            ok_final = v["verdict"] in CORRECT
            # 검토가 바꾼 답
            if (st or {}).get("review_sent") and vf is not None:
                pc["reviewed_runs"] += 1
                ok_first = vf["verdict"] in CORRECT
                key = "맞음→틀림" if ok_first and not ok_final else "틀림→맞음" if not ok_first and ok_final else "그대로"
                pc["review"][key] += 1
            else:
                ok_first = None
            # 온톨로지 검사 알림(D)
            oc = _load_json(d / "onto_check.json")
            if oc is not None:
                kinds_here = Counter(a["kind"] for a in oc["alerts"])
                if oc["alerts"]:
                    pc["alert_runs"] += 1
                    pc["alerts"] += len(oc["alerts"])
                    pc["alert_kinds"].update(kinds_here)
                    if ok_first:  # 알림이 붙었는데 첫 답이 이미 맞았다
                        pc["false_alert_runs"] += 1
                        pc["false_alert_kinds"].update(kinds_here)
            # 틀린 답의 갈래
            if v["verdict"] == "wrong_result":
                got = run_sql((ans.get("final_sql") or "").strip())
                naive_sql = g.get("naive_sql")
                naive = run_sql(naive_sql.strip()) if naive_sql else None
                pc["branches"][classify_wrong(g, got, naive)] += 1
            correct.setdefault((r["id"], c), []).append(int(ok_final))
            runs.append({"run_id": r["run_id"], "id": r["id"], "cond": c, "rep": r["rep"], "verdict": v["verdict"],
                         "first_verdict": (vf or {}).get("verdict"), "status": (st or {}).get("status")})
    finally:
        tool.close()

    per_q: dict[str, dict] = {}
    for qid in {q for q, _ in correct}:
        n = {c: len(correct.get((qid, c), [])) for c in CONDS}
        k = {c: sum(correct.get((qid, c), [])) for c in CONDS}
        if not all(n.values()):
            per_q[qid] = {"correct": k, "n": n, "rate": {c: Fraction(0) for c in CONDS}, "d": None}
            continue
        rate = {c: Fraction(k[c], n[c]) for c in CONDS}
        per_q[qid] = {"correct": k, "n": n, "rate": rate, "d": rate["D"] - rate["A2"]}

    def clean(pq):
        return {q: {"correct": v["correct"], "n": v["n"], "rate": {c: _f(v["rate"][c]) for c in CONDS}, "d": _f(v["d"])}
                for q, v in sorted(pq.items())}

    p2 = parts.get(2, [])
    target = [q for q in p2 if kinds.get(q) == "target"]
    trap = [q for q in p2 if kinds.get(q) == "trap"]
    p3, p1 = parts.get(3, []), parts.get(1, [])
    inside = [q for q in p3 if q in IN_SCOPE]
    outside = [q for q in p3 if q not in IN_SCOPE]
    part3_all = group_stat(p3, per_q, with_verdict=False)
    part3_all["verdict"] = ("범위 밖을 해치지 않는다" if part3_all["mean_d"] >= float(HARM_FLOOR) - 1e-9 else "해친다") if part3_all["used"] else "가를 수 없다"
    conds = {}
    for c, pc in per_cond.items():
        n = pc["n"]
        conds[c] = {
            "runs": n, "unfinished_runs": pc["unfinished"], "verdicts": dict(pc["verdicts"]), "status": dict(pc["status"]),
            "no_answer_or_missing_runs": pc["no_answer_runs"], "fabricated": pc["verdicts"].get("fabricated", 0),
            "schema_hallucination_query_log": score.count_schema_hallucinations(pc["queries"]),
            "final_sql_schema_hallucination": pc["final_halluc"],
            "per_run": {"cost_usd": round(pc["cost"] / n, 6) if n else 0.0, "requests": round(pc["requests"] / n, 2) if n else 0.0,
                        "seconds": round(pc["seconds"] / n, 2) if n else 0.0,
                        "sql": round(sum(pc["answer_q"]) / n, 2) if n else 0.0, "looks": round(sum(pc["look"]) / n, 2) if n else 0.0,
                        "concept": round(sum(pc["concept"]) / n, 2) if n else 0.0,
                        "db_queries(sql+tables+describe+sample)": round((sum(pc["answer_q"]) + sum(pc["look"])) / n, 2) if n else 0.0},
            "tokens": dict(pc["tok"]), "cost_usd": round(pc["cost"], 4),
            "review": {"reviewed_runs": pc["reviewed_runs"], **{k: pc["review"].get(k, 0) for k in ("맞음→틀림", "틀림→맞음", "그대로")}},
            "alerts": {"runs_with_alerts": pc["alert_runs"], "alerts": pc["alerts"], "by_kind": dict(pc["alert_kinds"]),
                       "false_alert_runs(첫 답이 이미 맞음)": pc["false_alert_runs"], "false_alert_by_kind": dict(pc["false_alert_kinds"])},
            "wrong_branches": {k: pc["branches"].get(k, 0) for k in BRANCHES},
        }
    return {
        "runs_collected": len(runs), "runs_expected": len(order), "clients": dict(clients),
        "part2_target16": group_stat(target, per_q), "part2_trap8": group_stat(trap, per_q, with_verdict=False),
        "part3_all44": part3_all, "part3_inside13": group_stat(inside, per_q, with_verdict=False),
        "part3_outside31": group_stat(outside, per_q, with_verdict=False),
        "part1_dev24": group_stat(p1, per_q, with_verdict=False),
        "trap_note": ("D가 함정에서 A2보다 낮음: 온톨로지 검사가 비슷한 정의를 밀어 넣는다"
                      if (group_stat(trap, per_q, with_verdict=False)["mean_d"] or 0) < 0 else None),
        "per_question": clean(per_q), "by_cond": conds,
        "total_cost_usd": round(sum(c["cost_usd"] for c in conds.values()), 4), "runs": runs,
    }


def summary(rep: dict) -> str:
    L = []
    if set(rep["clients"]) - {"live"}:
        L.append(f"[주의] 실제 API가 아닌 실행이 섞여 있습니다: {rep['clients']}")
    L.append(f"실행 {rep['runs_collected']}/{rep['runs_expected']}개 수집")
    for key, name, vd in (("part2_target16", "2부 m4 겨냥 16문항(주 판정)", True), ("part2_trap8", "2부 m4 함정 8문항(숫자만)", False),
                          ("part3_all44", "3부 m2 44문항(범위 밖을 해치는지)", True), ("part3_inside13", "3부 범위 안 13", False),
                          ("part3_outside31", "3부 범위 밖 31", False), ("part1_dev24", "1부 m3 24문항(개발 세트, 판정 안 함)", False)):
        g = rep[key]
        L.append(f"{name}: 문항 {g['used']}/{g['questions']}, 평균 d {g['mean_d']}, p {g['p']}, A2 비율 {g['mean_rate_A2']} / D 비율 {g['mean_rate_D']}"
                 + (f" => {g['verdict']}" if vd and "verdict" in g else ""))
    bc = rep["by_cond"]
    L.append("| 지표 | A2 | D |\n|---|---|---|")
    simple = [("실행 수", "runs"), ("미완 실행", "unfinished_runs"), ("답 없음·미제출 실행", "no_answer_or_missing_runs"),
              ("지어낸 답", "fabricated"), ("최종 SQL 스키마 환각", "final_sql_schema_hallucination"), ("비용(달러)", "cost_usd")]
    for name, key in simple:
        L.append(f"| {name} | {bc['A2'][key]} | {bc['D'][key]} |")
    for k in bc["A2"]["per_run"]:
        L.append(f"| 실행당 {k} | {bc['A2']['per_run'][k]} | {bc['D']['per_run'][k]} |")
    L.append(f"| 스키마 환각(질의 기록) | {bc['A2']['schema_hallucination_query_log']['schema_hallucination']} | {bc['D']['schema_hallucination_query_log']['schema_hallucination']} |")
    L.append(f"| 검토가 바꾼 답 | {bc['A2']['review']} | {bc['D']['review']} |")
    L.append(f"| 검사 알림 | - | {bc['D']['alerts']} |")
    L.append(f"| 틀린 답 갈래 | {bc['A2']['wrong_branches']} | {bc['D']['wrong_branches']} |")
    L.append(f"| 판정 | {bc['A2']['verdicts']} | {bc['D']['verdicts']} |")
    L.append(f"| 토큰 | {bc['A2']['tokens']} | {bc['D']['tokens']} |")
    L.append(f"총 비용 ${rep['total_cost_usd']}")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--order", type=Path, default=run_m4.ORDER)
    args = ap.parse_args(argv)
    rep = collect(args.results, args.order)
    args.results.mkdir(parents=True, exist_ok=True)
    (args.results / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(summary(rep))
    print(f"결과: {args.results / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
