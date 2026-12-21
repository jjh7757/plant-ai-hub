"""m5 검사기(questions/m5/make_gold_m5.py) 시험: 작은 가짜 질문 파일로 m5 전용 검사가 도는지 본다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "questions"))
sys.path.insert(0, str(BIZQ / "questions" / "m5"))

import make_gold  # noqa: E402
import make_gold_m5  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")

GOLD_SQL = "SELECT COUNT(*) FROM mes.wd_joint j WHERE j.is_void = 0 AND j.status = '4504001'"


def _toml(items: list[dict]) -> str:
    out = []
    for it in items:
        out.append("[[question]]")
        for k, v in it.items():
            out.append(f"{k} = '''{v}'''")
        out.append("")
    return "\n".join(out)


def _q(qid, kind="onto_only", naive="SELECT COUNT(*) FROM mes.wd_joint", onto_ref="definitions.toml D01", nid="DB에 없다"):
    return {"id": qid, "kind": kind, "area": "용접·검사·부적합", "quadrant": "hh", "question": "유효 용접부는 몇 개입니까?",
            "gold_sql": GOLD_SQL, "naive_sql": naive, "meaning": "m", "evidence": "e", "onto_ref": onto_ref, "not_in_data": nid}


@needs_db
def test_m5_checks_run_on_small_file(tmp_path, capsys):
    items = [
        _q("O01"),                                   # 정상
        _q("O02", kind="target", naive=GOLD_SQL),    # kind 틀림 + naive가 정답과 같음
        _q("O03", naive="SELECT COUNT(*) FROM mes.no_such"),  # naive 오류
        _q("O04", onto_ref="", nid=""),              # 필수 칸 빈 값
        _q("O06"),                                   # O05 빠짐
    ]
    p = tmp_path / "q.toml"
    p.write_text(_toml(items), encoding="utf-8")
    questions = make_gold.load_questions(p)
    tool = make_gold.SqlTool()
    try:
        gold, errors, _ = make_gold.build(questions, tool, make_gold.load_volatile())
        from make_gold_m3 import filter_count_errors
        assert filter_count_errors(errors) == []
        m5, naive = make_gold_m5.check_m5(questions, tool, gold)
    finally:
        tool.close()
    text = "\n".join(m5)
    assert "O02: kind" in text
    assert "O02: naive_sql 결과가 정답과 같습니다" in text
    assert "O03: naive_sql 오류" in text
    assert "O04: 칸이 빠졌습니다" in text and "onto_ref" in text and "not_in_data" in text
    assert "빠짐없이" in text
    assert "O01: " not in text
    assert set(naive) == {"O01", "O02", "O04", "O06"}

    assert make_gold_m5.main([str(p), "--check"]) == 1
    assert "실패" in capsys.readouterr().out
