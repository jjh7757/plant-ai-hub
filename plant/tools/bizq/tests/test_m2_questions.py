"""업무 질의 측정 2차(m2, 설계 AI 34) 질문 묶음 시험.

- 질문 파일만으로: 44개, id N01~N44, 분면별 수(10·10·10·10, 답 없음 4), 영역별 수(생산 7, 용접·검사·부적합 9, 자재 6,
  사업 8, 구매 7, 사람 7), 답 없음 질문의 형식을 본다.
- 시드 DB(db/)가 있으면 make_gold_m2.py --check가 통과하는지(손으로 적은 분면 = 자동 계산 분면, 행 수 1~200,
  만들 때마다 바뀌는 칸 없음) 보고, 적어 둔 gold.json이 질문 파일과 맞는지 본다.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
M2 = BIZQ / "questions" / "m2"
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.insert(0, str(M2))

import make_gold  # noqa: E402
import make_gold_m2  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")

AREA_TARGET = {"생산": 7, "용접·검사·부적합": 9, "자재": 6, "사업": 8, "구매": 7, "사람": 7}
QUADRANT_TARGET = {"ll": 10, "lh": 10, "hl": 10, "hh": 10, "none": 4}


@pytest.fixture(scope="module")
def questions() -> list[dict]:
    return make_gold.load_questions(make_gold_m2.QUESTIONS)


def test_count_and_ids(questions):
    ids = [q["id"] for q in questions]
    assert len(questions) == 44
    assert len(set(ids)) == 44
    assert all(re.fullmatch(r"N\d{2}", i) for i in ids)
    assert ids == [f"N{n:02d}" for n in range(1, 45)]


def test_quadrant_counts(questions):
    assert Counter(q["quadrant"] for q in questions) == QUADRANT_TARGET


def test_area_counts(questions):
    assert Counter(q["area"] for q in questions) == AREA_TARGET


def test_fields_and_no_answer(questions):
    for q in questions:
        for f in make_gold.FIELDS:
            assert f in q, f"{q['id']}: {f} 칸이 없음"
        assert q["question"].strip() and q["meaning"].strip() and q["evidence"].strip(), q["id"]
        if q["quadrant"] == "none":
            assert q.get("no_answer") is True, q["id"]
            assert not q["gold_sql"].strip(), q["id"]
        else:
            assert not q.get("no_answer", False), q["id"]
            assert q["gold_sql"].strip(), q["id"]


@needs_db
def test_make_gold_check_passes(capsys):
    assert make_gold_m2.main(["--check"]) == 0
    assert "검사 통과" in capsys.readouterr().out


@needs_db
def test_gold_json_matches_questions(questions):
    assert make_gold_m2.GOLD.is_file(), "questions/m2/gold.json이 없음(make_gold_m2.py로 만드십시오)"
    gold = json.loads(make_gold_m2.GOLD.read_text(encoding="utf-8"))
    assert gold["source"] == "questions/m2/questions.toml"
    assert set(gold["questions"]) == {q["id"] for q in questions}
    for q in questions:
        g = gold["questions"][q["id"]]
        if q["quadrant"] == "none":
            assert g == {"no_answer": True}
        else:
            assert g["auto_quadrant"] == q["quadrant"]
            assert 1 <= g["row_count"] <= 200
