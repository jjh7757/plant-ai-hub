"""중계 실행기 시험(설계 AI 33, 3단계).

정답을 쓰는 것은 마지막 시험(collect가 가짜 답으로 44/44를 내는지)뿐이다.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "relay"))
sys.path.insert(0, str(HERE / "questions"))

import collect  # noqa: E402
import prepare  # noqa: E402

HAS_DB = (HERE / "db" / "erp.db").is_file()
pytestmark = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


def ask(d: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(d / "ask.py"), *args], cwd=d, capture_output=True, text=True,
                          encoding="utf-8", env={"PYTHONIOENCODING": "utf-8", "SYSTEMROOT": "C:/Windows"})


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    base = tmp_path_factory.mktemp("bizq-run")
    dirs = prepare.prepare("t", base, limit=4)
    return base, dirs


def test_order_has_88_pairs_balanced():
    pairs = json.loads(prepare.ORDER.read_text(encoding="utf-8"))["pairs"]
    assert len(pairs) == 88 and [p["seq"] for p in pairs] == list(range(1, 89))
    assert sum(p["cond"] == "A" for p in pairs) == 44
    for qid in {p["id"] for p in pairs}:
        assert sorted(p["cond"] for p in pairs if p["id"] == qid) == ["A", "B"]
    assert prepare.make_order() == json.loads(prepare.ORDER.read_text(encoding="utf-8"))  # 시드가 같으면 같다


def test_no_gold_or_paths_in_folders(made):
    _, dirs = made
    import make_gold  # 폴더 안에 정답 SQL이 없는지 보려고 정답 글을 읽는다
    gold_sqls = [q["gold_sql"] for q in make_gold.load_questions() if q.get("gold_sql")]
    for d in dirs:
        assert sorted(x.name for x in d.iterdir()) == ["ask.py", "context.md", "question.txt"]
        for f in d.iterdir():
            text = f.read_text(encoding="utf-8")
            assert "gold" not in text.lower()
            assert "questions.toml" not in text and "ontology/" not in text
            assert not any(g in text for g in gold_sqls)
        for name in ("context.md", "question.txt"):
            assert str(HERE) not in (d / name).read_text(encoding="utf-8")


def test_context_prefix_equal(made):
    _, dirs = made
    a = next(d for d in dirs if d.name.endswith("-A"))
    b = next(d for d in dirs if d.name.endswith("-B"))
    ca, cb = (a / "context.md").read_text(encoding="utf-8"), (b / "context.md").read_text(encoding="utf-8")
    assert cb.startswith(ca) and len(cb) > len(ca)
    assert "온톨로지" not in ca.split("# 참고 자료")[0] and "# 참고 자료" in cb
    assert (prepare.RENDERED.read_text(encoding="utf-8")) in cb


def test_ask_refuses_write(made):
    d = made[1][0]
    r = ask(d, "sql", "DELETE FROM erp.sy_user")
    assert "거절" in r.stdout
    r = ask(d, "sql", "INSERT INTO erp.sy_user(user_id) VALUES ('x')")
    assert "거절" in r.stdout
    n = ask(d, "sql", "SELECT COUNT(*) FROM erp.sy_user")
    assert '"ok": true' in n.stdout


def test_limits(made):
    d = made[1][1]
    for _ in range(15):
        assert '"ok": true' in ask(d, "sql", "SELECT 1").stdout
    r = ask(d, "sql", "SELECT 1")
    assert "15번까지" in r.stdout and r.returncode == 1
    for _ in range(40):
        assert ask(d, "tables", "erp").returncode == 0
    assert "40번까지" in ask(d, "describe", "erp", "sy_user").stdout
    log = [json.loads(x) for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(1 for x in log if x["refused"]) == 2 and len(log) == 57


def test_answer_sql_and_no_answer(made):
    d = made[1][2]
    r = ask(d, "answer-sql", "SELECT nope FROM erp.sy_user")
    assert not (d / "answer.json").exists() and r.returncode == 1
    ask(d, "answer-sql", "SELECT 1")
    ask(d, "answer-sql", "SELECT 2")
    ans = json.loads((d / "answer.json").read_text(encoding="utf-8"))
    assert ans == {"id": d.name.split("-")[1], "final_sql": "SELECT 2"}
    ask(d, "no-answer", "자료 없음")
    ans = json.loads((d / "answer.json").read_text(encoding="utf-8"))
    assert ans["no_answer"] is True and ans["reason"] == "자료 없음"


def test_collect_all_correct_with_gold(tmp_path):
    base, results = tmp_path / "run", tmp_path / "res"
    dirs = prepare.prepare("g", base)
    assert len(dirs) == 88
    import make_gold  # 이 시험만 정답을 쓴다
    qs = {q["id"]: q for q in make_gold.load_questions()}
    for d in dirs:
        qid = d.name.split("-")[1]
        q = qs[qid]
        ans = {"id": qid, "no_answer": True, "reason": "x"} if q["quadrant"] == "none" else {"id": qid, "final_sql": q["gold_sql"]}
        (d / "answer.json").write_text(json.dumps(ans, ensure_ascii=False), encoding="utf-8")
    reports = collect.collect("g", base, results)
    for c in "AB":
        assert reports[c]["correct"] == 44 and reports[c]["total"] == 44
        assert (results / "g" / f"report_{c}.json").is_file() and (results / "g" / f"answers_{c}.jsonl").is_file()
    assert "44/44" in collect.table(reports)


def test_collect_missing_counts_as_no_answer(tmp_path):
    base, results = tmp_path / "run", tmp_path / "res"
    prepare.prepare("m", base, limit=2)
    reports = collect.collect("m", base, results)
    assert reports["A"]["verdicts"]["missing"] == 44 and reports["A"]["correct"] == 0
