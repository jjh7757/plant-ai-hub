"""온톨로지 검사기 보고(설계 AI 36, 8절 2단계): m3 정답 SQL 24개와 35번 틀린 답에 `onto_check`를 돌려 표로 보인다. API 호출 없음.

    uv run python relay4/check_report.py
"""
from __future__ import annotations

import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(HERE))

import onto_check  # noqa: E402

M3 = BIZQ / "questions" / "m3" / "questions.toml"
REPORT = BIZQ / "results" / "m3" / "report.json"
RUNS = BIZQ / "results" / "m3" / "runs"


def gold_rows() -> list[dict]:
    with open(M3, "rb") as f:
        qs = tomllib.load(f)["question"]
    return [{"id": q["id"], "kind": q["kind"], "alerts": onto_check.check(q["gold_sql"])} for q in qs]


def wrong_rows() -> list[dict]:
    rep = json.loads(REPORT.read_text(encoding="utf-8"))
    out = []
    for r in rep["runs"]:
        if r["verdict"] in ("correct", "correct_no_answer"):
            continue
        a = RUNS / r["run_id"] / "answer.json"
        if not a.is_file():
            continue
        ans = json.loads(a.read_text(encoding="utf-8"))
        sql = ans.get("final_sql")
        if not sql:
            continue
        out.append({"run_id": r["run_id"], "verdict": r["verdict"], "alerts": onto_check.check(sql), "sql": sql})
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    g, w = gold_rows(), wrong_rows()
    print("## 알림 종류별 표")
    print("| 종류 | 정답 SQL 24개 중 알림이 붙은 수(헛알림 후보) | 틀린 답 중 알림이 붙은 수 |")
    print("|---|---|---|")
    for k in onto_check.KINDS:
        print(f"| {k} | {sum(1 for x in g if any(a['kind'] == k for a in x['alerts']))} | {sum(1 for x in w if any(a['kind'] == k for a in x['alerts']))} |")
    print(f"| (어느 종류든) | {sum(1 for x in g if x['alerts'])} | {sum(1 for x in w if x['alerts'])} |")
    print(f"\n틀린 답(SQL이 있는 것) {len(w)}개: " + str(Counter(x['verdict'] for x in w)))
    print("\n## 정답 SQL의 알림")
    for x in g:
        if x["alerts"]:
            print(f"- {x['id']}({x['kind']}):")
            for a in x["alerts"]:
                print(f"    [{a['kind']}] {a['text']}")
    print("\n## 틀린 답의 알림")
    for x in w:
        if x["alerts"]:
            print(f"- {x['run_id']}({x['verdict']}): " + "; ".join(f"[{a['kind']}] {a['text'][:90]}" for a in x["alerts"]))
    print("\n## 기대한 셋")
    for rid in ("G06-B-", "H02-A-", "G07-A-1"):
        for x in w:
            if x["run_id"].startswith(rid):
                print(f"- {x['run_id']}: " + (", ".join(a["kind"] for a in x["alerts"]) or "알림 없음"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
