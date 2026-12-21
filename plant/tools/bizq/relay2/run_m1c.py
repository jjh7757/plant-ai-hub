"""1차 질문(33번) 44개를 C 조건으로만 돌려 참고로 적는다(설계 AI 34 6절 선택 항목, 판정에 넣지 않음).

고정한 2차 실행기(prepare_m2.py, collect_m2.py)는 고치지 않고 함수만 불러 쓴다.
질문·정답은 1차 파일(questions/questions.toml, questions/gold.json)을 쓴다.
번역기 규칙이 1차 Q19를 보고 정해졌으므로 이 결과는 성과로 쓰지 않는다.

    uv run python relay2/run_m1c.py --make-order   # order_m1c.json을 쓴다(시드 20261221, C만)
    uv run python relay2/run_m1c.py --prepare      # 작업 폴더 44개
    uv run python relay2/run_m1c.py --collect      # 채점(report_C만 본다)
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(HERE))

import collect_m2  # noqa: E402
import prepare_m2  # noqa: E402

RUN = "m1c"
ORDER = HERE / "order_m1c.json"
QUESTIONS = BIZQ / "questions" / "questions.toml"
GOLD = BIZQ / "questions" / "gold.json"
SEED = 20261221


def make_order() -> dict:
    qs = [q["id"] for q in prepare_m2.load_questions(QUESTIONS)]
    random.Random(SEED).shuffle(qs)
    return {"seed": SEED, "pairs": [{"seq": i + 1, "id": q, "cond": "C"} for i, q in enumerate(qs)]}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--make-order", action="store_true")
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--collect", action="store_true")
    args = ap.parse_args()
    if args.make_order:
        ORDER.write_text(json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"썼습니다: {ORDER}")
    if args.prepare:
        dirs = prepare_m2.prepare(RUN, order_path=ORDER, questions_path=QUESTIONS)
        print(f"작업 폴더 {len(dirs)}개를 만들었습니다")
        for d in dirs:
            print(" ", d.name)
    if args.collect:
        reps = collect_m2.collect(RUN, gold_path=GOLD, questions_path=QUESTIONS, order_path=ORDER)
        r = reps["C"]
        print(json.dumps({k: r[k] for k in ("total", "correct", "accuracy", "verdicts", "by_quadrant", "range",
                                            "reject_by_reason", "avg_answer_queries_per_pair",
                                            "avg_looks_per_pair") if k in r}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
