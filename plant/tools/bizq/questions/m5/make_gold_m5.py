"""업무 질의 측정 5차(m5)의 정답 만들기·검사: 답에 필요한 업무 지식이 온톨로지에만 있는 질문(onto_only) 10~12개.

`questions/make_gold.py`의 `build`와 `questions/m3/make_gold_m3.py`의 개수 오류 거르기를 불러 쓴다(둘 다 고치지 않는다).
m5만의 검사: id O01~O12(10~12개, 빠진 번호 없이 앞에서부터), kind=onto_only, 답 없음 금지,
naive_sql이 오류 없이 돌고 결과가 정답과 달라야 함, 필수 칸 onto_ref(온톨로지 위치)·not_in_data(DB에 없다는 근거).

    uv run python questions/m5/make_gold_m5.py [질문파일]   # questions/m5/gold.json을 쓰고 검사 결과를 보인다
    uv run python questions/m5/make_gold_m5.py --check      # 쓰지 않고 검사만(실패가 있으면 종료 코드 1)
    uv run python questions/m5/make_gold_m5.py --show       # 질문마다 정답 행과 naive 행을 보인다
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE.parent
BIZQ = QDIR.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(QDIR))
sys.path.insert(0, str(QDIR / "m3"))

from make_gold import build, load_questions, load_volatile  # noqa: E402
from make_gold_m3 import filter_count_errors  # noqa: E402
from score import compare  # noqa: E402
from sqltool import SqlTool  # noqa: E402

QUESTIONS = HERE / "questions.toml"
GOLD = HERE / "gold.json"

N_MIN, N_MAX = 10, 12
KIND = "onto_only"
EXTRA_FIELDS = ("kind", "naive_sql", "onto_ref", "not_in_data")


def check_m5(questions: list[dict], tool: SqlTool, gold: dict) -> tuple[list[str], dict]:
    """m5만의 검사. (오류 목록, naive 결과 {id: 결과})."""
    errors: list[str] = []
    naive_out: dict[str, dict] = {}
    ids = [str(q.get("id", "?")) for q in questions]
    o_ids = [i for i in ids if re.fullmatch(r"O\d{2}", i)]
    if not (N_MIN <= len(o_ids) <= N_MAX) or o_ids != [f"O{n:02d}" for n in range(1, len(o_ids) + 1)]:
        errors.append(f"id가 O01부터 빠짐없이 {N_MIN}~{N_MAX}개가 아닙니다: {o_ids}")
    other = [i for i in ids if i not in o_ids]
    if other:
        errors.append(f"O 꼴이 아닌 id가 있습니다: {other}")

    for q in questions:
        qid = q.get("id", "?")
        if q.get("quadrant") == "none" or q.get("no_answer"):
            errors.append(f"{qid}: 답 없음 질문은 쓰지 않습니다.")
        missing = [f for f in EXTRA_FIELDS if not str(q.get(f, "")).strip()]
        if missing:
            errors.append(f"{qid}: 칸이 빠졌습니다 {missing}")
        if str(q.get("kind", "")).strip() and q["kind"] != KIND:
            errors.append(f"{qid}: kind가 {q['kind']!r}입니다({KIND}여야 합니다).")
        if "naive_sql" in missing:
            continue
        g = gold.get(qid)
        if not g or "rows" not in g:
            continue  # 정답 SQL 오류는 build가 이미 알렸다
        r = tool.run_sql(q["naive_sql"].strip())
        if not r["ok"]:
            errors.append(f"{qid}: naive_sql 오류 {r['error']}")
            continue
        naive_out[qid] = r
        same, _why = compare({"columns": g["columns"], "rows": g["rows"]}, {"columns": r["columns"], "rows": r["rows"]})
        if same:
            errors.append(f"{qid}: naive_sql 결과가 정답과 같습니다(온톨로지 없이도 맞는 질문은 쓸 수 없습니다).")
    return errors, naive_out


def _print_rows(cols, rows, n=12):
    print("    " + " | ".join(cols))
    for row in rows[:n]:
        print("    " + " | ".join(str(x) for x in row))
    if len(rows) > n:
        print(f"    … 모두 {len(rows)}행")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="m5 정답 SQL·naive SQL을 돌려 questions/m5/gold.json을 만들고 질문 묶음을 검사한다.")
    ap.add_argument("questions", nargs="?", default=str(QUESTIONS), help="질문 파일(기본 questions/m5/questions.toml)")
    ap.add_argument("--check", action="store_true", help="gold.json을 쓰지 않고 검사만 한다")
    ap.add_argument("--show", action="store_true", help="질문마다 정답 행과 naive 행을 보인다")
    args = ap.parse_args(argv)

    questions = load_questions(Path(args.questions))
    tool = SqlTool()
    try:
        gold, errors, notes = build(questions, tool, load_volatile())
        errors = filter_count_errors(errors)
        m5_errors, naive = check_m5(questions, tool, gold)
        errors += m5_errors
    finally:
        tool.close()

    if args.show:
        for q in questions:
            qid = q.get("id")
            g = gold.get(qid, {})
            print(f"[{qid}] {q.get('kind')} {q.get('quadrant')}/{g.get('auto_quadrant', '-')} {q.get('question')}")
            if "rows" in g:
                print("  정답")
                _print_rows(g["columns"], g["rows"])
            if qid in naive:
                print("  naive")
                _print_rows(naive[qid]["columns"], naive[qid]["rows"])
    for n in notes:
        if n.startswith(("분면별 수", "영역별 수")) or "질문이 없습니다" in n:
            continue
        print(n)
    print(f"질문 {len(questions)}개, 분면별 수: " +
          ", ".join(f"{k} {sum(1 for q in questions if q.get('quadrant') == k)}" for k in ("ll", "lh", "hl", "hh")))
    if errors:
        print(f"실패 {len(errors)}건")
        for e in errors:
            print(" - " + e)
    else:
        print("검사 통과")
    if not args.check and not errors:
        for qid, g in gold.items():
            q = next(x for x in questions if x["id"] == qid)
            g.update({"kind": q["kind"], "onto_ref": q["onto_ref"], "naive_sql": q["naive_sql"]})
        out = {"source": "questions/m5/questions.toml", "demo_today": "2026-12-19", "questions": gold}
        GOLD.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
        print(f"썼습니다: {GOLD}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
