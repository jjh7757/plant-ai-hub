"""업무 질의 측정 2차(m2, 설계 AI 34)의 정답 만들기.

`questions/make_gold.py`의 함수(`load_questions`, `load_volatile`, `build`)를 그대로 불러 쓰는 얇은 감싸개다.
규칙(분면 자동 계산, 행 수 1~200, 만들 때마다 바뀌는 칸 금지, 44개·분면별 10개·답 없음 4개)은 make_gold.py와 같고,
읽는 질문 파일과 쓰는 정답 파일만 `questions/m2/` 아래로 바꾼다. make_gold.py는 고치지 않는다.

    uv run python questions/m2/make_gold_m2.py            # questions/m2/gold.json을 쓰고 검사 결과를 보인다
    uv run python questions/m2/make_gold_m2.py --check    # 쓰지 않고 검사만(실패가 있으면 종료 코드 1)
    uv run python questions/m2/make_gold_m2.py --show     # 질문마다 정답 행을 보인다
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE.parent
BIZQ = QDIR.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(QDIR))

from make_gold import build, load_questions, load_volatile  # noqa: E402
from sqltool import SqlTool  # noqa: E402

QUESTIONS = HERE / "questions.toml"
GOLD = HERE / "gold.json"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="m2 정답 SQL을 돌려 questions/m2/gold.json을 만들고 질문 묶음을 검사한다.")
    ap.add_argument("--check", action="store_true", help="gold.json을 쓰지 않고 검사만 한다")
    ap.add_argument("--show", action="store_true", help="질문마다 정답 행을 보인다")
    args = ap.parse_args(argv)

    questions = load_questions(QUESTIONS)
    tool = SqlTool()
    try:
        gold, errors, notes = build(questions, tool, load_volatile())
    finally:
        tool.close()

    if args.show:
        for q in questions:
            g = gold.get(q.get("id"), {})
            print(f"[{q.get('id')}] {q.get('quadrant')}/{g.get('auto_quadrant', '-')} {q.get('question')}")
            if g.get("no_answer"):
                print("    (자료에 없음)")
                continue
            print("    " + " | ".join(g.get("columns", [])))
            for row in g.get("rows", [])[:12]:
                print("    " + " | ".join(str(x) for x in row))
            if g.get("row_count", 0) > 12:
                print(f"    … 모두 {g['row_count']}행")
    for n in notes:
        print(n)
    if errors:
        print(f"실패 {len(errors)}건")
        for e in errors:
            print(" - " + e)
    else:
        print("검사 통과")
    if not args.check and not errors:
        out = {"source": "questions/m2/questions.toml", "demo_today": "2026-12-19", "questions": gold}
        GOLD.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
        print(f"썼습니다: {GOLD}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
