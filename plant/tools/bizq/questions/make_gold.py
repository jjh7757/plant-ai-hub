"""업무 질의 측정의 정답 만들기(설계 AI 33).

`questions.toml`의 `gold_sql`을 읽기 전용 질의 도구(`sqltool`)로 돌려 `gold.json`을 만들고, 질문 묶음이 규칙에 맞는지 검사한다.

- 정답 SQL마다 컬럼 이름과 행을 적는다. 결과가 0행이거나 200행을 넘으면(잘리면) 실패로 본다.
- 분면을 정답 SQL에서 스스로 계산해 손으로 적은 `quadrant`와 견준다.
  - 스키마 쪽: 쓴 테이블 수, 시스템 수, 코드표를 쓰는지(코드표를 조인하거나, 코드 값을 글자로 박았는지).
    낮음 = 한 시스템·테이블 2개 이하·코드 풀이 없음. 높음 = 테이블 4개 이상, 또는 시스템 2개 이상, 또는 코드 풀이.
    둘 다 아니면(한 시스템에서 코드 없이 테이블 3개) 어느 분면에도 넣지 않으므로 실패로 본다.
  - 질문 쪽: 묶어 세기(GROUP BY·HAVING), 여러 단계(하위 질의·WITH), 기간(BETWEEN), WHERE 조건 2개 이상이면 높음, 아니면 낮음.
    정답 SQL은 조인 조건을 모두 `JOIN ... ON`에 쓰고 WHERE에는 거르는 조건만 쓴다는 약속 위에서 센다.
- 정답 SQL이 seed 때마다 바뀌는 칸(`MANIFEST.toml`의 `[volatile.*]`)을 쓰면 실패로 본다.
- 질문 수(44), 분면별 수(10개씩, 답 없음 4), 영역별 상한(12), 필수 칸을 확인한다.

    uv run python questions/make_gold.py            # gold.json을 쓰고 검사 결과를 보인다
    uv run python questions/make_gold.py --check    # 쓰지 않고 검사만(실패가 있으면 종료 코드 1)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))

from sqltool import SqlTool  # noqa: E402

QUESTIONS = HERE / "questions.toml"
GOLD = HERE / "gold.json"
MANIFEST = BIZQ / "MANIFEST.toml"

AREAS = ("생산", "용접·검사·부적합", "자재", "사업", "구매", "사람")
QUADRANTS = ("ll", "lh", "hl", "hh", "none")
QUADRANT_TARGET = {"ll": 10, "lh": 10, "hl": 10, "hh": 10, "none": 4}
TOTAL = 44
AREA_MAX = 12
FIELDS = ("id", "area", "quadrant", "question", "gold_sql", "meaning", "evidence")

# 코드표: 코드 번호의 뜻(이름)을 담은 테이블. 이것을 쓰면 "코드 풀이가 필요한 질문"이다.
CODE_TABLES = {
    ("mes", "sy_code"), ("mes", "sy_code_major"),
    ("erp", "sy_minor_code"), ("erp", "sy_major_code"),
    ("pms", "sy_code"), ("pms", "sy_code_major"),
}
_CODE_VALUE_SQL = {
    "mes": "SELECT code_cd FROM mes.sy_code",
    "erp": "SELECT minor_cd FROM erp.sy_minor_code",
    "pms": "SELECT code_cd FROM pms.sy_code",
}

_TABLE_RE = re.compile(r"\b(erp|mes|pms)\.([A-Za-z_][A-Za-z0-9_]*)", re.I)
_STR_RE = re.compile(r"'((?:[^']|'')*)'")
_NUM_RE = re.compile(r"\b\d{7}\b")


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return data.get("question", [])


def load_volatile(path: Path = MANIFEST) -> dict[tuple[str, str], list[str]]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    out: dict[tuple[str, str], list[str]] = {}
    for system, tables in data.get("volatile", {}).items():
        for table, cols in tables.items():
            out[(system, table)] = list(cols)
    return out


def _strip_strings(sql: str) -> str:
    return _STR_RE.sub("''", sql)


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)


def tables_used(sql: str) -> set[tuple[str, str]]:
    body = _strip_strings(_strip_comments(sql))
    return {(m.group(1).lower(), m.group(2).lower()) for m in _TABLE_RE.finditer(body)}


def code_values(tool: SqlTool) -> set[str]:
    vals: set[str] = set()
    # run_sql은 200행에서 자르므로 코드 번호는 같은 읽기 전용 연결에서 직접 모두 읽는다
    for q in _CODE_VALUE_SQL.values():
        for (v,) in tool.conn.execute(q):
            vals.add(str(v))
    return vals


def literal_codes(sql: str, codes: set[str]) -> set[str]:
    """SQL에 글자로 박은 코드 번호(따옴표 안 문자열, 7자리 숫자)."""
    body = _strip_comments(sql)
    found = {m.group(1) for m in _STR_RE.finditer(body) if m.group(1) in codes}
    found |= {m.group(0) for m in _NUM_RE.finditer(_strip_strings(body)) if m.group(0) in codes}
    return found


def schema_level(sql: str, codes: set[str]) -> dict:
    t = tables_used(sql)
    systems = {s for s, _ in t}
    uses_code = bool(t & CODE_TABLES) or bool(literal_codes(sql, codes))
    if len(t) >= 4 or len(systems) >= 2 or uses_code:
        level = "h"
    elif len(systems) == 1 and len(t) <= 2:
        level = "l"
    else:
        level = "?"
    return {"level": level, "tables": sorted(f"{s}.{n}" for s, n in t), "systems": sorted(systems), "code": uses_code}


def _where_predicates(body: str) -> int:
    """가장 바깥 WHERE의 조건 수(AND·OR로 이어진 수 + 1). BETWEEN의 AND는 세지 않는다."""
    m = re.search(r"\bWHERE\b(.*?)(\bGROUP\s+BY\b|\bHAVING\b|\bORDER\s+BY\b|\bLIMIT\b|$)", body, re.I | re.S)
    if not m:
        return 0
    clause = re.sub(r"\bBETWEEN\b\s+\S+\s+AND\b", "BETWEEN x", m.group(1), flags=re.I)
    return 1 + len(re.findall(r"\b(AND|OR)\b", clause, re.I))


def question_level(sql: str) -> dict:
    body = _strip_strings(_strip_comments(sql))
    reasons = []
    if re.search(r"\bGROUP\s+BY\b", body, re.I):
        reasons.append("묶어 세기")
    if re.search(r"\bHAVING\b", body, re.I):
        reasons.append("묶음 조건")
    if re.search(r"^\s*WITH\b", body, re.I) or len(re.findall(r"\bSELECT\b", body, re.I)) > 1:
        reasons.append("여러 단계")
    if re.search(r"\bBETWEEN\b", body, re.I):
        reasons.append("기간")
    n = _where_predicates(body)
    if n >= 2:
        reasons.append(f"조건 {n}개")
    return {"level": "h" if reasons else "l", "reasons": reasons}


def volatile_hits(sql: str, volatile: dict[tuple[str, str], list[str]]) -> list[str]:
    body = _strip_strings(_strip_comments(sql))
    hits = []
    for t in tables_used(sql):
        for col in volatile.get(t, []):
            if re.search(rf"\b{re.escape(col)}\b", body, re.I):
                hits.append(f"{t[0]}.{t[1]}.{col}")
    return hits


def build(questions: list[dict], tool: SqlTool, volatile: dict) -> tuple[dict, list[str], list[str]]:
    """(gold, 실패 목록, 알림 목록)."""
    errors: list[str] = []
    notes: list[str] = []
    codes = code_values(tool)
    gold: dict[str, dict] = {}

    ids = [q.get("id") for q in questions]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append(f"id가 겹칩니다: {dup}")
    if len(questions) != TOTAL:
        errors.append(f"질문 수가 {len(questions)}개입니다(기대 {TOTAL}개).")

    for q in questions:
        qid = q.get("id", "?")
        missing = [f for f in FIELDS if f not in q]
        if missing:
            errors.append(f"{qid}: 칸이 빠졌습니다 {missing}")
            continue
        if q["area"] not in AREAS:
            errors.append(f"{qid}: 영역 {q['area']!r}은 정한 영역이 아닙니다.")
        if q["quadrant"] not in QUADRANTS:
            errors.append(f"{qid}: 분면 {q['quadrant']!r}은 정한 분면이 아닙니다.")
        if not q["meaning"].strip() or not q["evidence"].strip():
            errors.append(f"{qid}: meaning·evidence가 비었습니다.")
        sql = q["gold_sql"].strip()
        if q["quadrant"] == "none":
            if sql:
                errors.append(f"{qid}: 답 없음 질문인데 gold_sql이 있습니다.")
            gold[qid] = {"no_answer": True}
            continue
        if not sql:
            errors.append(f"{qid}: gold_sql이 비었습니다.")
            continue
        r = tool.run_sql(sql)
        if not r["ok"]:
            errors.append(f"{qid}: 정답 SQL 오류 {r['error']}")
            continue
        if r["truncated"] or r["row_count"] == 0:
            errors.append(f"{qid}: 결과가 {r['row_count']}행{'(잘림)' if r['truncated'] else ''}입니다. 1~200행이어야 합니다.")
        hits = volatile_hits(sql, volatile)
        if hits:
            errors.append(f"{qid}: 만들 때마다 바뀌는 칸을 씁니다 {hits}")
        sch = schema_level(sql, codes)
        qs = question_level(sql)
        auto = f"{qs['level']}{sch['level']}"
        if auto != q["quadrant"]:
            errors.append(f"{qid}: 손으로 적은 분면 {q['quadrant']}와 계산한 분면 {auto}이 다릅니다 "
                          f"(테이블 {sch['tables']}, 코드 {sch['code']}, 질문 {qs['reasons'] or '단순'})")
        gold[qid] = {"columns": r["columns"], "rows": r["rows"], "row_count": r["row_count"],
                     "auto_quadrant": auto, "tables": sch["tables"], "systems": sch["systems"], "code": sch["code"],
                     "question_reasons": qs["reasons"]}

    qc = {k: sum(1 for q in questions if q.get("quadrant") == k) for k in QUADRANTS}
    for k, n in QUADRANT_TARGET.items():
        if qc[k] != n:
            errors.append(f"분면 {k}가 {qc[k]}개입니다(기대 {n}개).")
    ac = {a: sum(1 for q in questions if q.get("area") == a) for a in AREAS}
    for a, n in ac.items():
        if n > AREA_MAX:
            errors.append(f"영역 {a}가 {n}개로 {AREA_MAX}개를 넘습니다.")
        if n == 0:
            notes.append(f"영역 {a}에 질문이 없습니다.")
    notes.append("분면별 수: " + ", ".join(f"{k} {qc[k]}" for k in QUADRANTS))
    notes.append("영역별 수: " + ", ".join(f"{a} {ac[a]}" for a in AREAS))
    return gold, errors, notes


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="정답 SQL을 돌려 gold.json을 만들고 질문 묶음을 검사한다.")
    ap.add_argument("--check", action="store_true", help="gold.json을 쓰지 않고 검사만 한다")
    ap.add_argument("--show", action="store_true", help="질문마다 정답 행을 보인다")
    args = ap.parse_args(argv)

    questions = load_questions()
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
        out = {"source": "questions/questions.toml", "demo_today": "2026-12-19", "questions": gold}
        GOLD.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
        print(f"썼습니다: {GOLD}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
