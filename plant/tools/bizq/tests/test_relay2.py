"""2차 측정 중계 실행기 시험(설계 AI 34, 6절 2단계). 질문·정답 내용은 보지 않고 개수·형식만 확인한다."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "relay2"))
sys.path.insert(0, str(HERE / "questions"))

import collect_m2  # noqa: E402
import prepare_m2  # noqa: E402

HAS_DB = (HERE / "db" / "erp.db").is_file()
pytestmark = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


def ask(d: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(d / "ask.py"), *args], cwd=d, capture_output=True, text=True,
                          encoding="utf-8", env={"PYTHONIOENCODING": "utf-8", "SYSTEMROOT": "C:/Windows"})


def test_order_132_pairs_balanced_and_reproducible():
    pairs = json.loads(prepare_m2.ORDER.read_text(encoding="utf-8"))["pairs"]
    assert len(pairs) == 132 and [p["seq"] for p in pairs] == list(range(1, 133))
    for c in "ABC":
        assert sum(p["cond"] == c for p in pairs) == 44
    ids = {p["id"] for p in pairs}
    assert len(ids) == 44
    for qid in ids:
        assert sorted(p["cond"] for p in pairs if p["id"] == qid) == ["A", "B", "C"]
    assert prepare_m2.make_order() == json.loads(prepare_m2.ORDER.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    base = tmp_path_factory.mktemp("bizq-run2")
    dirs = prepare_m2.prepare("t", base, limit=6)
    return base, dirs


def test_folders_content(made):
    import prepare as m1  # relay/prepare.py (prepare_m2가 경로를 더했다)
    base, dirs = made
    assert len(dirs) == 6
    assert {d.name.split("-")[-1] for d in dirs} == {"A", "B", "C"}
    for d in dirs:
        assert len(d.name.split("-")[0]) == 3
        assert sorted(x.name for x in d.iterdir()) == ["ask.py", "context.md", "question.txt"]
        qid, cond = d.name.split("-")[1:]
        ctx = (d / "context.md").read_text(encoding="utf-8")
        ask_src = (d / "ask.py").read_text(encoding="utf-8")
        if cond in "AB":
            assert ctx == m1.build_context(cond)
            assert ask_src == m1.build_ask_py(HERE / "db", qid)
        else:
            assert ctx == prepare_m2.TOOL_TEXT_C
            assert "erp.sy_user" not in ctx and "| 시스템 | 테이블 |" not in ctx and "rendered" not in ctx
            assert f'QID = "{qid}"' in ask_src


def test_c_ask_runs(made):
    _, dirs = made
    d = next(x for x in dirs if x.name.endswith("-C"))
    r = ask(d, "classes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["ok"]
    assert (d / "log.jsonl").is_file()


def test_collect_builds_table(tmp_path):
    base, results = tmp_path / "run", tmp_path / "res"
    order = json.loads(prepare_m2.ORDER.read_text(encoding="utf-8"))["pairs"]
    for p in order[:9]:
        d = base / "t" / f"{p['seq']:03d}-{p['id']}-{p['cond']}"
        d.mkdir(parents=True)
        (d / "answer.json").write_text(json.dumps({"id": p["id"], "no_answer": True, "reason": "x"}) + "\n", encoding="utf-8")
        log = [{"cmd": "no-answer", "args": [], "ok": True, "refused": False}]
        if p["cond"] == "C":
            log.append({"cmd": "query", "args": ["{}"], "ok": False, "error": "x", "refused": False, "reason_code": "unknown_class"})
            log.append({"cmd": "classes", "args": [], "ok": True, "refused": False})
        else:
            log.append({"cmd": "sql", "args": ["s"], "ok": False, "error": "no such table: x", "refused": False, "sql": "s"})
        (d / "log.jsonl").write_text("".join(json.dumps(x) + "\n" for x in log), encoding="utf-8")
    reports = collect_m2.collect("t", base, results)
    text = collect_m2.table(reports)
    assert "| 지표 | A | B | C |" in text and "unknown_class 3" in text
    assert reports["C"]["schema_hallucination_c"] == 3
    assert reports["A"]["query_log"]["schema_hallucination"] == 3
    assert reports["C"]["avg_answer_queries_per_pair"] == 1.0 and reports["C"]["avg_looks_per_pair"] == 1.0
    assert reports["A"]["range"]["answerable"] + reports["A"]["range"]["no_answer_questions"] == 44
    assert (results / "t" / "report_C.json").is_file()
