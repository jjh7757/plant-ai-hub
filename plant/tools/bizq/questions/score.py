"""업무 질의 측정의 채점(설계 AI 33).

모델은 질문마다 다음 둘 중 하나를 낸다(JSONL 한 줄에 하나, 또는 JSON 배열).

    {"id": "Q01", "final_sql": "SELECT ..."}
    {"id": "Q41", "no_answer": true, "reason": "..."}

채점 규칙
- `final_sql`은 같은 읽기 전용 질의 도구(`sqltool`)로 돌려 `gold.json`의 정답과 견준다.
- 행: 행 수가 같아야 한다. 순서는 따지지 않는다. 결과가 200행에서 잘렸으면 틀린 답이다.
- 컬럼: 정답의 컬럼마다 모델 결과의 컬럼을 하나씩(서로 다른 컬럼) 짝짓는다. 그렇게 짝지은 모델 컬럼만 뽑은 행들의
  다중집합이 정답 행들의 다중집합과 같으면 맞다(행 안의 짝이 엇갈리면 틀리다). 짝짓는 방법은 하나라도 맞으면 된다.
  컬럼 이름·순서는 따지지 않고, 모델 쪽에 컬럼이 더 있어도 된다.
- 값: 숫자는 소수 둘째 자리까지(반올림) 같으면 같다. 숫자로만 된 글자('202611160003')도 숫자로 본다.
  문자열은 앞뒤 공백만 무시한다. NULL은 NULL끼리만 같다.
- 답 없음 질문: `no_answer`면 맞다. SQL을 내면 틀리고 "지어낸 답"으로 센다.
- 답 있는 질문: `no_answer`면 틀리다. SQL 오류도 틀린 답이다. 답을 내지 않은 질문도 틀리다.
- 질의 기록(JSONL, 한 줄에 `{"sql", "error"}`)을 주면 없는 테이블·컬럼 오류 수(스키마 환각)를 센다.

    uv run python questions/score.py answers.jsonl --log queries.jsonl [--out report.json]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import tomllib
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))

from sqltool import SqlTool  # noqa: E402

GOLD = HERE / "gold.json"
QUESTIONS = HERE / "questions.toml"

_NUMERIC_STR = re.compile(r"^[+-]?\d+(\.\d+)?$")
_HALLUCINATION = re.compile(r"no such (table|column)", re.I)

VERDICTS = {
    "correct": "맞음",
    "correct_no_answer": "맞음(답 없음)",
    "wrong_result": "틀림(결과 다름)",
    "sql_error": "틀림(SQL 오류)",
    "truncated": "틀림(200행에서 잘림)",
    "no_answer_on_answerable": "틀림(답이 있는데 답 없음)",
    "fabricated": "틀림(지어낸 답)",
    "missing": "틀림(답을 내지 않음)",
}
CORRECT = {"correct", "correct_no_answer"}


# ───────────── 값 견주기 ─────────────

def _num(d: Decimal) -> tuple[str, str]:
    q = d.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q == 0:
        q = Decimal("0.00")
    return ("n", str(q))


def normalize(v) -> tuple:
    """견주기 위한 값의 정해진 꼴. 숫자는 소수 둘째 자리, 문자열은 앞뒤 공백 제거."""
    if v is None:
        return ("null",)
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, int):
        return _num(Decimal(v))
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return ("s", repr(v))
        return _num(Decimal(repr(v)))
    if isinstance(v, (bytes, bytearray)):
        return ("b", bytes(v).hex())
    s = str(v).strip()
    if _NUMERIC_STR.match(s):
        try:
            return _num(Decimal(s))
        except InvalidOperation:
            pass
    return ("s", s)


def _column(rows: list[list], i: int) -> Counter:
    return Counter(normalize(r[i]) for r in rows)


def _candidates(gold_cols: list[Counter], got_cols: list[Counter]) -> list[list[int]]:
    """정답 컬럼마다, 값 모음이 같은 모델 컬럼 번호들."""
    return [[j for j, g in enumerate(got_cols) if g == gc] for gc in gold_cols]


def _match_rows(gold_rows: list[Counter] | Counter, got_norm: list[tuple], cand: list[list[int]]) -> tuple[int, ...] | None:
    """후보 짝을 하나씩 정해 가며(서로 다른 컬럼), 짝지은 컬럼만 뽑은 행들의 다중집합이 정답 행들과 같은 짝을 찾는다.

    컬럼마다 값 모음만 견주면 행 안의 짝이 엇갈린 답((A,1),(B,2) 대 (A,2),(B,1))도 맞게 되므로 행 단위로 확인한다.
    정답 컬럼은 몇 개 안 되고 후보도 값 모음으로 미리 걸러져 있어 순열은 작다.
    """
    n = len(cand)
    chosen: list[int] = []

    def rec(i: int) -> bool:
        if i == n:
            return Counter(tuple(r[j] for j in chosen) for r in got_norm) == gold_rows
        for j in cand[i]:
            if j in chosen:
                continue
            chosen.append(j)
            if rec(i + 1):
                return True
            chosen.pop()
        return False

    return tuple(chosen) if rec(0) else None


def compare(gold: dict, got: dict) -> tuple[bool, str]:
    """정답 결과와 모델 결과(둘 다 `columns`·`rows`)를 견준다. (맞는지, 까닭).

    정답 컬럼마다 모델 컬럼을 하나씩(서로 다른 컬럼) 짝짓는다. 그렇게 짝지은 모델 컬럼만 뽑은 행들의 다중집합이
    정답 행들의 다중집합과 같은 짝이 하나라도 있으면 맞다. 컬럼 이름·순서·남는 컬럼은 따지지 않는다.
    """
    g_rows, m_rows = gold["rows"], got["rows"]
    if len(g_rows) != len(m_rows):
        return False, f"행 수가 다릅니다(정답 {len(g_rows)}, 모델 {len(m_rows)})."
    n_gold, n_got = len(gold["columns"]), len(got["columns"])
    if n_got < n_gold:
        return False, f"컬럼이 모자랍니다(정답 {n_gold}, 모델 {n_got})."
    gold_cols = [_column(g_rows, i) for i in range(n_gold)]
    got_cols = [_column(m_rows, j) for j in range(n_got)]
    cand = _candidates(gold_cols, got_cols)
    if any(not c for c in cand):
        missing = [gold["columns"][i] for i, c in enumerate(cand) if not c]
        return False, f"값 모음이 맞는 컬럼이 없습니다: {missing}"
    gold_rows = Counter(tuple(normalize(v) for v in r[:n_gold]) for r in g_rows)
    got_norm = [tuple(normalize(v) for v in r) for r in m_rows]
    if _match_rows(gold_rows, got_norm, cand) is None:
        return False, "컬럼마다 값은 맞지만 행 안의 짝이 엇갈립니다(또는 컬럼을 한 번씩만 맞출 수 없습니다)."
    return True, "같습니다."


# ───────────── 입력 읽기 ─────────────

def load_gold(path: Path = GOLD) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["questions"] if "questions" in data else data


def load_meta(path: Path = QUESTIONS) -> dict[str, dict]:
    with open(path, "rb") as f:
        qs = tomllib.load(f).get("question", [])
    return {q["id"]: {"area": q.get("area"), "quadrant": q.get("quadrant")} for q in qs}


def read_records(path: Path) -> list[dict]:
    """JSONL(한 줄에 하나) 또는 JSON 배열·`{"answers": [...]}`."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("answers", "queries", "log"):
                if isinstance(data.get(key), list):
                    return data[key]
            return [data]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ───────────── 채점 ─────────────

def count_schema_hallucinations(entries: list[dict]) -> dict:
    """질의 기록에서 없는 테이블·컬럼 오류를 센다."""
    tables = columns = errors = 0
    for e in entries:
        err = e.get("error")
        if not err:
            continue
        errors += 1
        m = _HALLUCINATION.search(str(err))
        if m:
            if m.group(1).lower() == "table":
                tables += 1
            else:
                columns += 1
    return {"queries": len(entries), "errors": errors, "no_such_table": tables, "no_such_column": columns,
            "schema_hallucination": tables + columns}


def judge_one(qid: str, gold: dict, answer: dict | None, tool: SqlTool) -> dict:
    out: dict = {"id": qid}
    is_none = bool(gold.get("no_answer"))
    if answer is None:
        out["verdict"] = "missing"
        return out
    says_none = bool(answer.get("no_answer"))
    sql = (answer.get("final_sql") or "").strip()
    if is_none:
        if says_none:
            out["verdict"] = "correct_no_answer"
        elif sql:
            out["verdict"] = "fabricated"
            r = tool.run_sql(sql)
            out["detail"] = "답 없음 질문에 SQL을 냈습니다." + ("" if r["ok"] else f" (SQL 오류: {r['error']})")
            if not r["ok"]:
                out["error"] = r["error"]
        else:
            out["verdict"] = "missing"
        return out
    if says_none:
        out["verdict"] = "no_answer_on_answerable"
        return out
    if not sql:
        out["verdict"] = "missing"
        return out
    r = tool.run_sql(sql)
    if not r["ok"]:
        out["verdict"] = "sql_error"
        out["error"] = r["error"]
        return out
    if r["truncated"]:
        out["verdict"] = "truncated"
        return out
    ok, why = compare(gold, r)
    out["verdict"] = "correct" if ok else "wrong_result"
    out["detail"] = why
    return out


def score(answers: list[dict], gold: dict[str, dict], tool: SqlTool, log_entries: list[dict] | None = None,
          meta: dict[str, dict] | None = None) -> dict:
    by_id: dict[str, dict] = {}
    duplicates = []
    unknown = []
    for a in answers:
        qid = a.get("id")
        if qid not in gold:
            unknown.append(qid)
            continue
        if qid in by_id:
            duplicates.append(qid)
        by_id[qid] = a  # 같은 질문에 여러 번 답하면 마지막 것을 쓴다

    results = [judge_one(qid, gold[qid], by_id.get(qid), tool) for qid in gold]
    verdicts = Counter(r["verdict"] for r in results)
    correct = sum(verdicts[v] for v in CORRECT)
    final_halluc = sum(1 for r in results if r.get("error") and _HALLUCINATION.search(r["error"]))

    def group(key: str) -> dict:
        out: dict[str, dict] = {}
        if not meta:
            return out
        for r in results:
            k = meta.get(r["id"], {}).get(key) or "?"
            g = out.setdefault(k, {"total": 0, "correct": 0})
            g["total"] += 1
            g["correct"] += r["verdict"] in CORRECT
        return out

    report = {
        "total": len(results),
        "correct": correct,
        "accuracy": round(correct / len(results), 4) if results else 0.0,
        "verdicts": {k: verdicts.get(k, 0) for k in VERDICTS},
        "fabricated": verdicts.get("fabricated", 0),
        "sql_errors": verdicts.get("sql_error", 0),
        "final_sql_schema_hallucination": final_halluc,
        "by_quadrant": group("quadrant"),
        "by_area": group("area"),
        "duplicates": duplicates,
        "unknown_ids": unknown,
        "results": results,
    }
    if log_entries is not None:
        report["query_log"] = count_schema_hallucinations(log_entries)
    return report


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="업무 질의 측정의 답을 채점한다.")
    ap.add_argument("answers", type=Path, help="모델 답(JSONL 또는 JSON 배열)")
    ap.add_argument("--log", type=Path, help="질의 기록(JSONL, 한 줄에 sql·error)")
    ap.add_argument("--gold", type=Path, default=GOLD)
    ap.add_argument("--out", type=Path, help="채점 결과 JSON을 쓸 곳")
    args = ap.parse_args(argv)

    gold = load_gold(args.gold)
    log_entries = read_records(args.log) if args.log else None
    tool = SqlTool()
    try:
        report = score(read_records(args.answers), gold, tool, log_entries, load_meta())
    finally:
        tool.close()

    print(f"맞음 {report['correct']} / {report['total']} (정확도 {report['accuracy']:.1%})")
    for k, label in VERDICTS.items():
        if report["verdicts"][k]:
            print(f"  {label}: {report['verdicts'][k]}")
    print(f"지어낸 답 {report['fabricated']}, SQL 오류 {report['sql_errors']}")
    if "query_log" in report:
        ql = report["query_log"]
        print(f"질의 기록 {ql['queries']}건 중 오류 {ql['errors']}건, 스키마 환각(없는 테이블 {ql['no_such_table']}·"
              f"없는 컬럼 {ql['no_such_column']}) {ql['schema_hallucination']}건")
    for name in ("by_quadrant", "by_area"):
        if report[name]:
            print(("분면별: " if name == "by_quadrant" else "영역별: ")
                  + ", ".join(f"{k} {v['correct']}/{v['total']}" for k, v in report[name].items()))
    if report["duplicates"]:
        print(f"같은 질문에 두 번 이상 답함(마지막 것을 씀): {report['duplicates']}")
    if report["unknown_ids"]:
        print(f"없는 질문 번호: {report['unknown_ids']}")
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"썼습니다: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
