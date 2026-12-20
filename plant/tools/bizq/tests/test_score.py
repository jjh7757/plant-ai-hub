"""업무 질의 채점 시험(설계 AI 33).

- 견주기 규칙(컬럼 이름·순서·남는 컬럼·반올림·공백)은 DB 없이 본다.
- 시드 DB(db/)가 있으면 질문 44개의 정답을 새로 만들어, 정답을 그대로 넣으면 모두 맞고 빈 답·무작위 답은 틀리는지 본다.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "questions"))

import make_gold  # noqa: E402
import score  # noqa: E402

HAS_DB = (HERE / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


# ───────────── 견주기 규칙 ─────────────

def _res(cols, rows):
    return {"columns": cols, "rows": rows}


def test_names_order_and_extra_columns_ignored():
    gold = _res(["a", "b"], [["X", 1], ["Y", 2]])
    got = _res(["b2", "extra", "a2"], [[2, "z", "Y"], [1, "z", "X"]])
    assert score.compare(gold, got)[0]


def test_row_count_must_match():
    gold = _res(["a"], [["X"], ["Y"]])
    assert not score.compare(gold, _res(["a"], [["X"], ["Y"], ["Y"]]))[0]
    assert not score.compare(gold, _res(["a"], [["X"]]))[0]


def test_multiset_not_set():
    gold = _res(["a"], [["X"], ["X"], ["Y"]])
    assert not score.compare(gold, _res(["a"], [["X"], ["Y"], ["Y"]]))[0]


def test_numbers_rounded_to_two_places():
    gold = _res(["v"], [[386.0], [192.99]])
    assert score.compare(gold, _res(["v"], [[386], [192.9900000001]]))[0]
    assert score.compare(gold, _res(["v"], [[386.004], [192.994]]))[0]
    assert not score.compare(gold, _res(["v"], [[386.01], [192.99]]))[0]
    assert score.compare(_res(["n"], [["202611160003"]]), _res(["n"], [[202611160003]]))[0]


def test_strings_trim_only():
    gold = _res(["s"], [["용접팀"]])
    assert score.compare(gold, _res(["s"], [["  용접팀 "]]))[0]
    assert not score.compare(gold, _res(["s"], [["용접 팀"]]))[0]
    assert not score.compare(_res(["s"], [[None]]), _res(["s"], [[""]]))[0]


def test_missing_column_is_wrong():
    gold = _res(["a", "b"], [["X", 1]])
    assert not score.compare(gold, _res(["a"], [["X"]]))[0]
    assert not score.compare(gold, _res(["a", "c"], [["X", 9]]))[0]


def test_one_model_column_cannot_serve_two_gold_columns():
    gold = _res(["a", "b"], [[1, 1], [2, 2]])
    assert not score.compare(gold, _res(["x", "y"], [[1, 7], [2, 8]]))[0]
    assert score.compare(gold, _res(["x", "y"], [[1, 1], [2, 2]]))[0]


def test_swapped_pairs_within_rows_are_wrong():
    """컬럼마다 값 모음은 같아도 행 안의 짝이 엇갈리면 틀리다."""
    gold = _res(["a", "b"], [["A", 1], ["B", 2]])
    assert not score.compare(gold, _res(["x", "y"], [["A", 2], ["B", 1]]))[0]
    assert score.compare(gold, _res(["x", "y"], [["A", 1], ["B", 2]]))[0]
    # 세 컬럼에서 한 컬럼만 엇갈려도 틀리다
    gold3 = _res(["a", "b", "c"], [["A", 1, "p"], ["B", 2, "q"], ["C", 3, "r"]])
    assert not score.compare(gold3, _res(["a", "b", "c"], [["A", 1, "q"], ["B", 2, "p"], ["C", 3, "r"]]))[0]


def test_pairing_tries_every_assignment():
    """같은 값 모음의 컬럼이 둘이면 짝짓는 방법이 여럿이고, 하나라도 맞으면 맞다."""
    gold = _res(["a", "b"], [[1, 2], [2, 1]])
    # 모델의 두 컬럼 모두 값 모음이 {1,2}. (x,y) 짝은 틀리지만 (y,x) 짝이 맞다.
    got = _res(["x", "y"], [[2, 1], [1, 2]])
    assert score.compare(gold, got)[0]
    # 남는 컬럼이 끼어 있어도 맞는 짝을 찾는다
    got2 = _res(["x", "z", "y"], [[1, 9, 1], [2, 9, 2]])
    assert not score.compare(gold, got2)[0]
    got3 = _res(["k", "x", "y"], [["k", 1, 2], ["k", 2, 1]])
    assert score.compare(gold, got3)[0]


def test_duplicate_rows_multiset_with_pairs():
    gold = _res(["a", "b"], [["X", 1], ["X", 1], ["Y", 2]])
    assert score.compare(gold, _res(["a", "b"], [["Y", 2], ["X", 1], ["X", 1]]))[0]
    assert not score.compare(gold, _res(["a", "b"], [["X", 1], ["X", 2], ["Y", 1]]))[0]


def test_schema_hallucination_count():
    log = [
        {"sql": "SELECT * FROM erp.item_master", "error": "no such table: erp.item_master"},
        {"sql": "SELECT foo FROM erp.da_item", "error": "no such column: foo"},
        {"sql": "SELECT 1", "error": None},
        {"sql": "DELETE FROM erp.da_item", "error": "읽기 전용 도구라 거절했습니다: ..."},
    ]
    c = score.count_schema_hallucinations(log)
    assert c == {"queries": 4, "errors": 3, "no_such_table": 1, "no_such_column": 1, "schema_hallucination": 2}


def test_read_records_jsonl_and_array(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"id": "Q01", "final_sql": "SELECT 1"}\n\n{"id": "Q41", "no_answer": true}\n', encoding="utf-8")
    assert [r["id"] for r in score.read_records(p)] == ["Q01", "Q41"]
    p.write_text(json.dumps([{"id": "Q01"}]), encoding="utf-8")
    assert score.read_records(p) == [{"id": "Q01"}]


# ───────────── 질문 44개로 ─────────────

@pytest.fixture(scope="module")
def built():
    if not HAS_DB:
        pytest.skip("시드 DB가 없음(build_db.py)")
    questions = make_gold.load_questions()
    tool = make_gold.SqlTool()
    gold, errors, _ = make_gold.build(questions, tool, make_gold.load_volatile())
    yield questions, gold, errors, tool
    tool.close()


def _gold_answers(questions):
    out = []
    for q in questions:
        if q["quadrant"] == "none":
            out.append({"id": q["id"], "no_answer": True, "reason": "자료에 없음"})
        else:
            out.append({"id": q["id"], "final_sql": q["gold_sql"]})
    return out


@needs_db
def test_question_set_passes_checks(built):
    questions, gold, errors, _ = built
    assert errors == []
    assert len(questions) == 44
    for q in questions:
        if q["quadrant"] != "none":
            assert gold[q["id"]]["auto_quadrant"] == q["quadrant"]


@needs_db
def test_gold_file_is_current(built):
    _, gold, _, _ = built
    path = HERE / "questions" / "gold.json"
    if not path.is_file():
        pytest.skip("gold.json이 아직 없음(make_gold.py)")
    on_disk = score.load_gold(path)
    assert set(on_disk) == set(gold)
    for qid, g in gold.items():
        assert on_disk[qid].get("no_answer", False) == g.get("no_answer", False)
        if not g.get("no_answer"):
            assert on_disk[qid]["columns"] == g["columns"]
            assert score.compare(on_disk[qid], g)[0], qid


@needs_db
def test_gold_answers_all_correct(built):
    questions, gold, _, tool = built
    rep = score.score(_gold_answers(questions), gold, tool)
    assert rep["correct"] == 44, [r for r in rep["results"] if r["verdict"] not in score.CORRECT]
    assert rep["fabricated"] == 0 and rep["sql_errors"] == 0


@needs_db
def test_empty_answers_all_wrong(built):
    _, gold, _, tool = built
    rep = score.score([], gold, tool)
    assert rep["correct"] == 0
    assert rep["verdicts"]["missing"] == 44


@needs_db
def test_random_answers_all_wrong(built):
    questions, gold, _, tool = built
    rng = random.Random(20261219)
    answers = []
    for q in questions:
        k = rng.randint(1, 4)
        vals = ", ".join(str(rng.randint(10_000_000, 99_999_999)) for _ in range(k))
        answers.append({"id": q["id"], "final_sql": f"SELECT {vals}"})
    rep = score.score(answers, gold, tool)
    assert rep["correct"] == 0
    assert rep["fabricated"] == 4  # 답 없음 질문 넷에 SQL을 냄


@needs_db
def test_shuffled_gold_mostly_wrong(built):
    """다른 질문의 정답 SQL을 넣으면 거의 다 틀린다(값이 우연히 같은 한 칸짜리 세기는 맞을 수 있다)."""
    questions, gold, _, tool = built
    answerable = [q for q in questions if q["quadrant"] != "none"]
    sqls = [q["gold_sql"] for q in answerable]
    shifted = sqls[1:] + sqls[:1]
    answers = [{"id": q["id"], "final_sql": s} for q, s in zip(answerable, shifted)]
    rep = score.score(answers, gold, tool)
    assert rep["correct"] <= 3


@needs_db
def test_all_no_answer_only_none_questions_correct(built):
    questions, gold, _, tool = built
    rep = score.score([{"id": q["id"], "no_answer": True} for q in questions], gold, tool)
    assert rep["correct"] == 4
    assert rep["verdicts"]["no_answer_on_answerable"] == 40


@needs_db
def test_errors_and_fabrication(built):
    questions, gold, _, tool = built
    none_ids = [q["id"] for q in questions if q["quadrant"] == "none"]
    ans_ids = [q["id"] for q in questions if q["quadrant"] != "none"]
    answers = [{"id": i, "final_sql": "SELECT COUNT(*) FROM erp.hr_emp"} for i in none_ids]
    answers.append({"id": ans_ids[0], "final_sql": "SELECT * FROM erp.no_such_table"})
    answers.append({"id": ans_ids[1], "final_sql": "DELETE FROM erp.hr_emp"})
    rep = score.score(answers, gold, tool)
    assert rep["fabricated"] == 4
    assert rep["sql_errors"] == 2
    assert rep["final_sql_schema_hallucination"] == 1
    assert rep["correct"] == 0
