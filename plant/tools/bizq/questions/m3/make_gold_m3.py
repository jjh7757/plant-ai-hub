"""업무 질의 측정 3차(m3, 설계 AI 35)의 정답 만들기·검사.

`questions/make_gold.py`의 함수(`load_questions`, `load_volatile`, `build`)를 불러 쓰는 얇은 감싸개다. make_gold.py는 고치지 않는다.
m2와 다른 점:
- `build`가 내는 오류 가운데 개수 규칙(질문 수 44개, 분면별 개수, 영역 상한)은 걸러 낸다. m3는 겨냥 16 + 함정 8 = 24개다.
  나머지(정답 SQL 오류, 행 수 1~200, 바뀌는 칸, 분면 불일치, 빠진 칸)는 그대로 둔다.
- m3만의 검사: id(G01~G16 겨냥, H01~H08 함정), 칸 kind·rule·naive_sql, naive_sql이 오류 없이 돌고 결과가 정답과 다른지,
  같은 rule 3개 이상 금지, 겨냥의 rule 분포(R01~R20에서 12가지 이상, R21 이상에서 4개 이상).

    uv run python questions/m3/make_gold_m3.py [질문파일]            # questions/m3/gold.json을 쓰고 검사 결과를 보인다
    uv run python questions/m3/make_gold_m3.py --check               # 쓰지 않고 검사만(실패가 있으면 종료 코드 1)
    uv run python questions/m3/make_gold_m3.py --show                # 질문마다 정답 행과 naive 행을 보인다
    --rules-dir 폴더                                                  # 쓸 수 있는 rule 번호를 폴더의 R*.md에서 읽는다
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE.parent
BIZQ = QDIR.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(QDIR))

from make_gold import build, load_questions, load_volatile  # noqa: E402
from score import compare  # noqa: E402
from sqltool import SqlTool  # noqa: E402

QUESTIONS = HERE / "questions.toml"
GOLD = HERE / "gold.json"

N_TARGET, N_TRAP = 16, 8
STATE_MAX = 20          # R01~R20 = 상태·판정 규칙, R21 이상 = 업무 번호 규칙
STATE_MIN_DISTINCT = 12
IDENT_MIN = 4
RULE_REUSE_MAX = 2
EXTRA_FIELDS = ("kind", "rule", "naive_sql")

# make_gold.build가 내는 개수 규칙 오류의 글(앞부분). 이것만 걸러 낸다.
_COUNT_ERROR_PATTERNS = (
    re.compile(r"^질문 수가 \d+개입니다\(기대 \d+개\)\.$"),
    re.compile(r"^분면 \S+가 \d+개입니다\(기대 \d+개\)\.$"),
    re.compile(r"^영역 .+가 \d+개로 \d+개를 넘습니다\.$"),
)


def filter_count_errors(errors: list[str]) -> list[str]:
    """개수 규칙 오류(질문 수·분면별 개수·영역 상한)를 뺀 나머지."""
    return [e for e in errors if not any(p.match(e) for p in _COUNT_ERROR_PATTERNS)]


def rule_ids_from_ontology() -> set[str]:
    """저장소 안 온톨로지 파일에서 R 번호 범위를 센다(상태 정의 수 + 서로 다른 업무 번호 근거 위치 수)."""
    ont = BIZQ / "ontology"
    defs = tomllib.loads((ont / "definitions.toml").read_text(encoding="utf-8")).get("definition", [])
    mp = tomllib.loads((ont / "mapping.toml").read_text(encoding="utf-8"))
    seen = {(i["source"], str(i["lines"])) for i in mp.get("identity", [])}
    seen |= {(c["source"], str(c["lines"])) for c in mp.get("class_map", []) if c.get("ident")}
    return {f"R{n:02d}" for n in range(1, len(defs) + len(seen) + 1)}


def rule_ids_from_dir(path: Path) -> set[str]:
    return {p.stem for p in Path(path).glob("R*.md") if re.fullmatch(r"R\d+", p.stem)}


def rule_number(rule: str) -> int:
    return int(rule[1:])


def check_m3(questions: list[dict], tool: SqlTool, gold: dict, rule_ids: set[str]) -> tuple[list[str], dict]:
    """m3만의 검사. (오류 목록, naive 결과 {id: 결과})."""
    errors: list[str] = []
    naive_out: dict[str, dict] = {}
    ids = [q.get("id", "?") for q in questions]
    g_ids = [i for i in ids if re.fullmatch(r"G\d{2}", str(i))]
    h_ids = [i for i in ids if re.fullmatch(r"H\d{2}", str(i))]
    if g_ids != [f"G{n:02d}" for n in range(1, N_TARGET + 1)]:
        errors.append(f"겨냥 id가 G01~G{N_TARGET:02d} {N_TARGET}개가 아닙니다: {g_ids}")
    if h_ids != [f"H{n:02d}" for n in range(1, N_TRAP + 1)]:
        errors.append(f"함정 id가 H01~H{N_TRAP:02d} {N_TRAP}개가 아닙니다: {h_ids}")
    other = [i for i in ids if i not in g_ids and i not in h_ids]
    if other:
        errors.append(f"G·H 꼴이 아닌 id가 있습니다: {other}")

    for q in questions:
        qid = q.get("id", "?")
        if q.get("quadrant") == "none" or q.get("no_answer"):
            errors.append(f"{qid}: 답 없음 질문은 쓰지 않습니다.")
        missing = [f for f in EXTRA_FIELDS if not str(q.get(f, "")).strip()]
        if missing:
            errors.append(f"{qid}: 칸이 빠졌습니다 {missing}")
            continue
        want = "target" if str(qid).startswith("G") else "trap" if str(qid).startswith("H") else None
        if want and q["kind"] != want:
            errors.append(f"{qid}: kind가 {q['kind']!r}입니다({want}여야 합니다).")
        if q["kind"] not in ("target", "trap"):
            errors.append(f"{qid}: kind {q['kind']!r}은 target 또는 trap이어야 합니다.")
        if not re.fullmatch(r"R\d+", str(q["rule"])) or q["rule"] not in rule_ids:
            errors.append(f"{qid}: rule {q['rule']!r}은 rules 목록에 없는 번호입니다.")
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
            errors.append(f"{qid}: naive_sql 결과가 정답과 같습니다(규칙을 몰라도 맞는 질문은 쓸 수 없습니다).")

    counts = Counter(q.get("rule") for q in questions if q.get("rule"))
    for rule, n in sorted(counts.items()):
        if n > RULE_REUSE_MAX:
            errors.append(f"rule {rule}을 {n}개 질문이 씁니다(최대 {RULE_REUSE_MAX}개).")

    targets = [q for q in questions if str(q.get("id", "")).startswith("G") and str(q.get("rule", "")) in rule_ids]
    state = {q["rule"] for q in targets if rule_number(q["rule"]) <= STATE_MAX}
    ident_n = sum(1 for q in targets if rule_number(q["rule"]) > STATE_MAX)
    if len(state) < STATE_MIN_DISTINCT:
        errors.append(f"겨냥의 R01~R{STATE_MAX} rule이 {len(state)}가지입니다({STATE_MIN_DISTINCT}가지 이상이어야 합니다).")
    if ident_n < IDENT_MIN:
        errors.append(f"겨냥의 R{STATE_MAX + 1} 이상 rule이 {ident_n}개입니다({IDENT_MIN}개 이상이어야 합니다).")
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
    ap = argparse.ArgumentParser(description="m3 정답 SQL·naive SQL을 돌려 questions/m3/gold.json을 만들고 질문 묶음을 검사한다.")
    ap.add_argument("questions", nargs="?", default=str(QUESTIONS), help="질문 파일(기본 questions/m3/questions.toml)")
    ap.add_argument("--check", action="store_true", help="gold.json을 쓰지 않고 검사만 한다")
    ap.add_argument("--show", action="store_true", help="질문마다 정답 행과 naive 행을 보인다")
    ap.add_argument("--rules-dir", help="쓸 수 있는 rule 번호를 이 폴더의 R*.md에서 읽는다(기본은 저장소 온톨로지에서 센다)")
    args = ap.parse_args(argv)

    questions = load_questions(Path(args.questions))
    rule_ids = rule_ids_from_dir(Path(args.rules_dir)) if args.rules_dir else rule_ids_from_ontology()
    tool = SqlTool()
    try:
        gold, errors, notes = build(questions, tool, load_volatile())
        errors = filter_count_errors(errors)
        m3_errors, naive = check_m3(questions, tool, gold, rule_ids)
        errors += m3_errors
    finally:
        tool.close()

    if args.show:
        for q in questions:
            qid = q.get("id")
            g = gold.get(qid, {})
            print(f"[{qid}] {q.get('kind')} {q.get('rule')} {q.get('quadrant')}/{g.get('auto_quadrant', '-')} {q.get('question')}")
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
    c = Counter(q.get("kind") for q in questions)
    print(f"겨냥 {c.get('target', 0)}개, 함정 {c.get('trap', 0)}개, 분면별 수: " +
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
            g.update({"kind": q["kind"], "rule": q["rule"], "naive_sql": q["naive_sql"]})
        out = {"source": "questions/m3/questions.toml", "demo_today": "2026-12-19", "questions": gold}
        GOLD.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
        print(f"썼습니다: {GOLD}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
