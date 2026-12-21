"""m4 검사기(questions/m4/make_gold_m4.py) 시험: 10가지 문턱, m3 합산 상한, m3 전역을 건드리지 않는지."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.insert(0, str(BIZQ / "questions" / "m3"))
sys.path.insert(0, str(BIZQ / "questions" / "m4"))

import make_gold  # noqa: E402
import make_gold_m3  # noqa: E402
import make_gold_m4  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")

GOLD = "SELECT COUNT(*) FROM mes.wd_joint j WHERE j.is_void = 0 AND j.status = '4504001'"
NAIVE = "SELECT COUNT(*) FROM mes.wd_joint"


def _q(qid, rule):
    kind = "target" if qid.startswith("G") else "trap"
    return {"id": qid, "kind": kind, "rule": rule, "area": "용접·검사·부적합", "quadrant": "hh",
            "question": "유효 용접부는 몇 개입니까?", "gold_sql": GOLD, "naive_sql": NAIVE, "meaning": "m", "evidence": "e"}


def _run(items, prior):
    questions = items
    tool = make_gold.SqlTool()
    try:
        gold, _errors, _ = make_gold.build(questions, tool, make_gold.load_volatile())
        return make_gold_m4.check_m4(questions, tool, gold, make_gold_m3.rule_ids_from_ontology(), Counter(prior))
    finally:
        tool.close()


def test_constants_and_m3_untouched():
    assert make_gold_m4.STATE_MIN_DISTINCT == 10 and make_gold_m4.RULE_TOTAL_MAX == 3
    assert make_gold_m3.STATE_MIN_DISTINCT == 12 and make_gold_m3.RULE_REUSE_MAX == 2


def test_m3_rule_counts_reads_file():
    c = make_gold_m4.m3_rule_counts()
    assert sum(c.values()) == 24


@needs_db
def test_ten_distinct_threshold():
    # 겨냥 16개: R01~R09 아홉 가지(R09만 둘) + R21~R25 -> 상태 rule 9가지라 실패
    rules9 = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R09", "R21", "R22", "R23", "R24", "R25", "R26"]
    items = [_q(f"G{i + 1:02d}", r) for i, r in enumerate(rules9)]
    errs, _ = _run(items, {})
    assert any("R01~R20 rule이 9가지입니다(10가지 이상" in e for e in errs)
    # 10가지면 통과
    rules10 = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R10", "R21", "R22", "R23", "R24", "R25", "R26"]
    items = [_q(f"G{i + 1:02d}", r) for i, r in enumerate(rules10)]
    errs, _ = _run(items, {})
    assert not any("가지입니다" in e or "R21 이상 rule이" in e for e in errs)


@needs_db
def test_m3_combined_cap():
    items = [_q("G01", "R01"), _q("G02", "R01"), _q("G03", "R02")]
    errs, _ = _run(items, {"R01": 1, "R02": 3})
    text = "\n".join(errs)
    assert "rule R01" not in text            # 1 + 2 = 3은 허용
    assert "rule R02을 m3 3개와 m4 1개, 합쳐 4개" in text
    errs, _ = _run(items, {"R01": 2})
    assert "rule R01을 m3 2개와 m4 2개, 합쳐 4개" in "\n".join(errs)
