"""2차 질문(m2) 132쌍을 haiku로 다시 잰다(설계 AI 34 14절).

모델 자리만 sonnet에서 haiku로 바꾼다. 질문, 정답, 순서(order_m2.json), 작업 폴더, 프롬프트, 번역기,
온톨로지, 채점기는 3단계와 같다. 고정한 prepare_m2.py·collect_m2.py는 고치지 않고 함수만 불러 쓴다.

    uv run python relay2/run_m2h.py --prepare   # 작업 폴더 132개(<base>/m2h/)
    uv run python relay2/run_m2h.py --collect   # 채점 → results/m2h/, 전체와 범위 안 13문항을 함께 보여 준다
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import collect_m2  # noqa: E402
import prepare_m2  # noqa: E402

RUN = "m2h"
# 설계서 12절과 14절에서 정한 범위 안 문항: 정답 SQL의 테이블(코드 표 제외)과 필요한 컬럼이 모두 온톨로지 안에 있는
# 답 있는 문항. sonnet 결과가 아니라 정답 SQL로 정했다.
IN_RANGE = ("N01", "N09", "N14", "N16", "N18", "N20", "N23", "N24", "N28", "N34", "N35", "N39", "N40")


def summary(rep: dict) -> dict:
    keys = ("total", "correct", "accuracy", "verdicts", "by_quadrant", "range", "reject_by_reason",
            "avg_answer_queries_per_pair", "avg_looks_per_pair")
    out = {k: rep[k] for k in keys if k in rep}
    verdict = {r["id"]: r["verdict"] for r in rep.get("results", [])}
    inr = [verdict.get(q) for q in IN_RANGE]
    out["in_range"] = {
        "total": len(IN_RANGE),
        "correct": sum(v == "correct" for v in inr),
        "wrong": [q for q in IN_RANGE if verdict.get(q) != "correct"],
    }
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--collect", action="store_true")
    args = ap.parse_args()
    if args.prepare:
        dirs = prepare_m2.prepare(RUN)
        print(f"작업 폴더 {len(dirs)}개를 만들었습니다")
    if args.collect:
        reps = collect_m2.collect(RUN)
        print(json.dumps({c: summary(reps[c]) for c in "ABC"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
