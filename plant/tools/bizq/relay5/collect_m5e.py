"""조건 E의 채점과 판정(설계 AI 37, 6절). 36번 6절과 같은 방법·문턱으로 E 대 A2를 본다.

E 실행: results/m5e/runs/<id>-E-<rep>. A2 실행: results/m4/runs/<id>-A2-<rep>(36번 본 측정, 읽기만 한다).
- m4 겨냥 16문항(주 판정): d = E 비율 - A2 비율, 평균 d, 문항 단위 부호 뒤집기 순열 검정(정확 계산).
  평균 d 0.2 이상이고 p<0.05면 "E가 낫다", -0.2 이하이고 p<0.05면 "A2가 낫다", |평균 d|<0.1이면 "같다", 나머지 "가를 수 없다"
- m4 함정 8문항: 평균 d와 p만(판정 없음). m2 44문항: 평균 d >= -0.05면 "해치지 않는다"(범위 안 13·밖 31도 나눠 적음). m3 24문항: 개발 세트, 판정 안 함.
- 함께: 실행당 비용·시간·조회 수, 붙인 조각 토큰(어림), 정답 조각이 붙은 실행과 안 붙은 실행의 맞힌 비율(설명용, 판정 아님), 틀린 답의 갈래.
A2 결과가 없으면 "A2 결과 없음"으로 멈춘다. 덜 차 있으면 있는 만큼으로 계산하고 [주의]를 적는다.

    uv run python relay5/collect_m5e.py [--results results/m5e] [--a2-results results/m4]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.insert(0, str(HERE))
sys.path.append(str(BIZQ / "relay4"))
sys.path.append(str(BIZQ / "relay3"))

import score  # noqa: E402
from sqltool import SqlTool  # noqa: E402

import collect_m3  # noqa: E402
import collect_m4  # noqa: E402
import run_m5e  # noqa: E402

RESULTS = run_m5e.RESULTS
A2_RESULTS = collect_m4.RESULTS
CONDS = ("A2", "E")
CORRECT = score.CORRECT
E_WIN_MEAN, SAME_MEAN, ALPHA = collect_m3.B_WIN_MEAN, collect_m3.SAME_MEAN, collect_m3.ALPHA
HARM_FLOOR = collect_m4.HARM_FLOOR
IN_SCOPE = collect_m4.IN_SCOPE
BRANCHES = collect_m4.BRANCHES


class NoA2(SystemExit):
    pass


def decide(mean, p) -> str:
    if mean is None:
        return "가를 수 없다"
    if mean >= E_WIN_MEAN and p < ALPHA:
        return "E가 낫다"
    if mean <= -E_WIN_MEAN and p < ALPHA:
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
           "mean_rate_E": _f(sum(per_q[q]["rate"]["E"] for q in have) / k) if k else None}
    if with_verdict:
        out["verdict"] = decide(t["mean"], t["p"])
    return out


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def run_dir_of(cond: str, run_id: str, results: Path, a2_results: Path) -> Path:
    return (a2_results if cond == "A2" else results) / "runs" / run_id


def collect(results: Path = RESULTS, a2_results: Path = A2_RESULTS, order_path: Path = run_m5e.ORDER, db_dir: Path | None = None,
            gold: dict | None = None, kinds: dict | None = None, parts: dict[int, list[str]] | None = None) -> dict:
    order = run_m5e.load_order(order_path)
    runs_spec = [{**r, "cond": c, "run_id": f"{r['id']}-{c}-{r['rep']}"} for r in order for c in CONDS]
    n_a2 = sum(1 for r in runs_spec if r["cond"] == "A2" and (a2_results / "runs" / r["run_id"]).is_dir())
    if n_a2 == 0:
        raise NoA2(f"A2 결과 없음: {a2_results / 'runs'}에 A2 실행이 하나도 없습니다. 36번 본 측정이 끝난 뒤에 판정합니다.")
    gold = gold or collect_m4.load_golds()
    kinds = kinds if kinds is not None else collect_m4.load_kinds()
    parts = parts or run_m5e.run_m4.part_ids()
    tool = SqlTool(db_dir) if db_dir else SqlTool()
    sql_cache: dict[str, dict] = {}

    def run_sql(sql):
        if sql not in sql_cache:
            sql_cache[sql] = tool.run_sql(sql)
        return sql_cache[sql]

    def new_pc():
        return {"n": 0, "verdicts": Counter(), "status": Counter(), "answer_q": [], "look": [], "tok": Counter(), "cost": 0.0, "requests": 0,
                "seconds": 0.0, "unfinished": 0, "no_answer_runs": 0, "branches": Counter(), "review": Counter(), "attached_tokens": []}

    per_cond = {c: new_pc() for c in CONDS}
    correct: dict[tuple[str, str], list[int]] = {}
    gold_attach: dict[str, list[tuple[str, bool, bool]]] = {}  # 문항 id -> [(실행 id, 정답 조각 붙음, 맞힘)] (E 실행)
    clients = Counter()
    try:
        for r in runs_spec:
            d = run_dir_of(r["cond"], r["run_id"], results, a2_results)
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
            n_sql = n_look = 0
            for q in collect_m3._jsonl(d / "log.jsonl"):
                if q["refused"]:
                    continue
                n_sql += q["cmd"] == "sql"
                n_look += q["cmd"] in collect_m4.LOOK_CMDS
            pc["answer_q"].append(n_sql)
            pc["look"].append(n_look)
            for a in collect_m3._jsonl(d / "api.jsonl"):
                u = a.get("usage")
                if not u:
                    continue
                for src, dst in (("input_tokens", "input"), ("cache_creation_input_tokens", "cache_write"), ("cache_read_input_tokens", "cache_read"),
                                 ("output_tokens", "output")):
                    pc["tok"][dst] += u.get(src) or 0
                pc["cost"] += a.get("cost_usd") or run_m5e.run_m4.cost_usd(u)
            ok_final = v["verdict"] in CORRECT
            if (st or {}).get("review_sent") and vf is not None:
                ok_first = vf["verdict"] in CORRECT
                pc["review"]["맞음→틀림" if ok_first and not ok_final else "틀림→맞음" if not ok_first and ok_final else "그대로"] += 1
            if v["verdict"] == "wrong_result":
                got = run_sql((ans.get("final_sql") or "").strip())
                naive_sql = g.get("naive_sql")
                naive = run_sql(naive_sql.strip()) if naive_sql else None
                pc["branches"][collect_m4.classify_wrong(g, got, naive)] += 1
            correct.setdefault((r["id"], c), []).append(int(ok_final))
            if c == "E":
                rt = _load_json(d / "retrieved.json")
                if rt:
                    pc["attached_tokens"].append(rt["est_tokens"])
                    if rt.get("gold_in_top_k") is not None:
                        gold_attach.setdefault(r["id"], []).append((r["run_id"], bool(rt["gold_in_top_k"]), ok_final))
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
        per_q[qid] = {"correct": k, "n": n, "rate": rate, "d": rate["E"] - rate["A2"]}

    p1, p2, p3 = parts.get(1, []), parts.get(2, []), parts.get(3, [])
    target = [q for q in p2 if kinds.get(q) == "target"]
    trap = [q for q in p2 if kinds.get(q) == "trap"]
    inside, outside = [q for q in p3 if q in IN_SCOPE], [q for q in p3 if q not in IN_SCOPE]
    part3_all = group_stat(p3, per_q, with_verdict=False)
    part3_all["verdict"] = ("범위 밖을 해치지 않는다" if part3_all["mean_d"] >= float(HARM_FLOOR) - 1e-9 else "해친다") if part3_all["used"] else "가를 수 없다"

    def gold_split(qids: list[str]) -> dict:
        """E 실행을 정답 조각이 붙은 것/안 붙은 것으로 나눠 맞힌 비율을 센다(같은 문항 묶음의 A2 비율을 참고로 함께)."""
        att, noatt = [], []
        for q in qids:
            for _rid, got_gold, ok in gold_attach.get(q, []):
                (att if got_gold else noatt).append((q, ok))

        def rate(xs):
            return {"runs": len(xs), "correct": sum(ok for _, ok in xs), "rate": _f(Fraction(sum(ok for _, ok in xs), len(xs))) if xs else None}

        def a2_rate(xs):
            qs = {q for q, _ in xs}
            kk = [x for q in qs for x in correct.get((q, "A2"), [])]
            return {"runs": len(kk), "rate": _f(Fraction(sum(kk), len(kk))) if kk else None}
        return {"attached": rate(att), "not_attached": rate(noatt), "A2_same_questions_attached": a2_rate(att), "A2_same_questions_not_attached": a2_rate(noatt),
                "questions_with_gold_always": sorted(q for q in qids if gold_attach.get(q) and all(x[1] for x in gold_attach[q])),
                "questions_with_gold_never": sorted(q for q in qids if gold_attach.get(q) and not any(x[1] for x in gold_attach[q]))}

    conds = {}
    for c, pc in per_cond.items():
        n = pc["n"]
        conds[c] = {
            "runs": n, "unfinished_runs": pc["unfinished"], "verdicts": dict(pc["verdicts"]), "status": dict(pc["status"]),
            "no_answer_or_missing_runs": pc["no_answer_runs"],
            "per_run": {"cost_usd": round(pc["cost"] / n, 6) if n else 0.0, "requests": round(pc["requests"] / n, 2) if n else 0.0,
                        "seconds": round(pc["seconds"] / n, 2) if n else 0.0,
                        "db_queries(sql+tables+describe+sample)": round((sum(pc["answer_q"]) + sum(pc["look"])) / n, 2) if n else 0.0,
                        "sql": round(sum(pc["answer_q"]) / n, 2) if n else 0.0, "looks": round(sum(pc["look"]) / n, 2) if n else 0.0},
            "tokens": dict(pc["tok"]), "cost_usd": round(pc["cost"], 4),
            "review": {k: pc["review"].get(k, 0) for k in ("맞음→틀림", "틀림→맞음", "그대로")},
            "wrong_branches": {k: pc["branches"].get(k, 0) for k in BRANCHES},
        }
    conds["E"]["attached_section_est_tokens_mean"] = round(sum(per_cond["E"]["attached_tokens"]) / len(per_cond["E"]["attached_tokens"]), 1) if per_cond["E"]["attached_tokens"] else None
    return {
        "runs_collected": {c: per_cond[c]["n"] for c in CONDS}, "runs_expected_each": len(order), "clients": dict(clients),
        "a2_complete": per_cond["A2"]["n"] >= len(order),
        "part2_target16": group_stat(target, per_q), "part2_trap8": group_stat(trap, per_q, with_verdict=False),
        "part3_all44": part3_all, "part3_inside13": group_stat(inside, per_q, with_verdict=False),
        "part3_outside31": group_stat(outside, per_q, with_verdict=False), "part1_dev24": group_stat(p1, per_q, with_verdict=False),
        "gold_attached": {"m4_target16": gold_split(target), "m3_target16(개발 세트)": gold_split([q for q in p1 if kinds.get(q) == "target"])},
        "per_question": {q: {"correct": v["correct"], "n": v["n"], "rate": {c: _f(v["rate"][c]) for c in CONDS}, "d": _f(v["d"])} for q, v in sorted(per_q.items())},
        "by_cond": conds, "total_cost_usd": round(sum(c["cost_usd"] for c in conds.values()), 4),
    }


def summary(rep: dict) -> str:
    L = []
    if set(rep["clients"]) - {"live"}:
        L.append(f"[주의] 실제 API가 아닌 실행이 섞여 있습니다: {rep['clients']}")
    if not rep["a2_complete"]:
        L.append(f"[주의] A2 결과가 덜 찼습니다: {rep['runs_collected']['A2']}/{rep['runs_expected_each']}개. 있는 만큼으로 계산했으니 판정으로 쓰지 마십시오.")
    L.append(f"실행 수집 {rep['runs_collected']} (조건별 {rep['runs_expected_each']}개 예정)")
    for key, name, vd in (("part2_target16", "m4 겨냥 16문항(주 판정)", True), ("part2_trap8", "m4 함정 8문항(숫자만)", False),
                          ("part3_all44", "m2 44문항(범위 밖을 해치는지)", True), ("part3_inside13", "m2 범위 안 13", False),
                          ("part3_outside31", "m2 범위 밖 31", False), ("part1_dev24", "m3 24문항(개발 세트, 판정 안 함)", False)):
        g = rep[key]
        L.append(f"{name}: 문항 {g['used']}/{g['questions']}, 평균 d {g['mean_d']}, p {g['p']}, A2 {g['mean_rate_A2']} / E {g['mean_rate_E']}"
                 + (f" => {g['verdict']}" if vd and "verdict" in g else ""))
    for key, g in rep["gold_attached"].items():
        L.append(f"정답 조각 붙음({key}): 붙은 실행 {g['attached']}, 안 붙은 실행 {g['not_attached']}; 같은 문항 A2 {g['A2_same_questions_attached']} / {g['A2_same_questions_not_attached']}")
    bc = rep["by_cond"]
    L.append("| 지표 | A2 | E |\n|---|---|---|")
    for name, key in (("실행 수", "runs"), ("미완 실행", "unfinished_runs"), ("답 없음·미제출", "no_answer_or_missing_runs"), ("비용(달러)", "cost_usd")):
        L.append(f"| {name} | {bc['A2'][key]} | {bc['E'][key]} |")
    for k in bc["A2"]["per_run"]:
        L.append(f"| 실행당 {k} | {bc['A2']['per_run'][k]} | {bc['E']['per_run'][k]} |")
    L.append(f"| 붙인 조각 토큰(어림, 평균) | - | {bc['E']['attached_section_est_tokens_mean']} |")
    L.append(f"| 검토가 바꾼 답 | {bc['A2']['review']} | {bc['E']['review']} |")
    L.append(f"| 틀린 답 갈래 | {bc['A2']['wrong_branches']} | {bc['E']['wrong_branches']} |")
    L.append(f"| 판정 | {bc['A2']['verdicts']} | {bc['E']['verdicts']} |")
    L.append(f"| 토큰 | {bc['A2']['tokens']} | {bc['E']['tokens']} |")
    L.append(f"총 비용 ${rep['total_cost_usd']}")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--a2-results", type=Path, default=A2_RESULTS)
    ap.add_argument("--order", type=Path, default=run_m5e.ORDER)
    args = ap.parse_args(argv)
    try:
        rep = collect(args.results, args.a2_results, args.order)
    except NoA2 as ex:
        print(str(ex))
        return 1
    args.results.mkdir(parents=True, exist_ok=True)
    (args.results / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(summary(rep))
    print(f"결과: {args.results / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
