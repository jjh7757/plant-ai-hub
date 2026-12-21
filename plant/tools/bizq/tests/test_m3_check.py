"""m3 검사기(questions/m3/make_gold_m3.py) 시험: 개수 오류 걸러 내기와 m3 전용 검사가 도는지 작은 가짜 질문 파일로 본다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.insert(0, str(BIZQ / "questions" / "m3"))

import make_gold  # noqa: E402
import make_gold_m3  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


def test_filter_count_errors_only_removes_count_rules():
    errs = [
        "질문 수가 3개입니다(기대 44개).",
        "분면 ll가 3개입니다(기대 10개).",
        "분면 none가 0개입니다(기대 4개).",
        "영역 생산가 13개로 12개를 넘습니다.",
        "G01: 정답 SQL 오류 no such table",
        "G02: 결과가 0행입니다. 1~200행이어야 합니다.",
        "G03: 칸이 빠졌습니다 ['meaning']",
        "id가 겹칩니다: ['G01']",
    ]
    assert make_gold_m3.filter_count_errors(errs) == errs[4:]


def test_rule_ids_from_ontology_covers_r01_to_r20_and_beyond():
    ids = make_gold_m3.rule_ids_from_ontology()
    assert {"R01", "R20", "R21"} <= ids and len(ids) > 20


def _toml(items: list[dict]) -> str:
    out = []
    for it in items:
        out.append("[[question]]")
        for k, v in it.items():
            out.append(f"{k} = '''{v}'''")
        out.append("")
    return "\n".join(out)


def _q(qid, kind, rule, naive, gold="SELECT COUNT(*) FROM mes.wd_joint j WHERE j.is_void = 0 AND j.status = '4504001'"):
    return {"id": qid, "kind": kind, "rule": rule, "area": "용접·검사·부적합", "quadrant": "hh",
            "question": "유효 용접부는 몇 개입니까?", "gold_sql": gold, "naive_sql": naive,
            "meaning": "m", "evidence": "e"}


@needs_db
def test_m3_checks_run_on_small_file(tmp_path, capsys):
    items = [
        _q("G01", "target", "R02", "SELECT COUNT(*) FROM mes.wd_joint"),       # 결과가 다르다
        _q("G02", "trap", "R02", "SELECT COUNT(*) FROM mes.wd_joint j WHERE j.is_void = 0 AND j.status = '4504001'"),  # 정답과 같다 + kind 틀림
        _q("G03", "target", "R99", "SELECT COUNT(*) FROM mes.no_such"),         # 없는 rule + naive 오류
        _q("G04", "target", "R02", "SELECT COUNT(*) FROM mes.wd_joint"),       # R02 3번째
    ]
    p = tmp_path / "q.toml"
    p.write_text(_toml(items), encoding="utf-8")
    questions = make_gold.load_questions(p)
    tool = make_gold.SqlTool()
    try:
        gold, errors, _ = make_gold.build(questions, tool, make_gold.load_volatile())
        errors = make_gold_m3.filter_count_errors(errors)
        assert errors == []  # 분면·SQL은 모두 정상이고 개수 오류만 있었다
        m3, naive = make_gold_m3.check_m3(questions, tool, gold, make_gold_m3.rule_ids_from_ontology())
    finally:
        tool.close()
    text = "\n".join(m3)
    assert "G02: kind" in text
    assert "G02: naive_sql 결과가 정답과 같습니다" in text
    assert "G03: rule 'R99'" in text
    assert "G03: naive_sql 오류" in text
    assert "rule R02을 3개" in text
    assert "H01~H08" in text and "G01~G16" in text
    assert "겨냥의 R01~R20 rule이" in text and "R21 이상 rule이 0개" in text
    assert "G01: naive_sql" not in text and "G01: kind" not in text
    assert set(naive) == {"G01", "G02", "G04"}

    assert make_gold_m3.main([str(p), "--check"]) == 1
    assert "실패" in capsys.readouterr().out
