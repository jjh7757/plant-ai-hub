"""읽기 전용 질의 도구 시험. 작은 시험용 DB 세 개로 돌고, 시드 DB(db/)가 있으면 거기서도 쓰기가 막히는지 본다."""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from sqltool import SqlTool  # noqa: E402

WRITES = [
    "INSERT INTO erp.item (item_seq, item_no) VALUES (99, 'X')",
    "REPLACE INTO erp.item (item_seq, item_no) VALUES (1, 'X')",
    "UPDATE erp.item SET item_no = 'X'",
    "DELETE FROM erp.item",
    "WITH t AS (SELECT 1) DELETE FROM erp.item",
    "DROP TABLE erp.item",
    "ALTER TABLE erp.item ADD COLUMN x INTEGER",
    "CREATE TABLE erp.x (a INTEGER)",
    "CREATE TEMP TABLE x (a INTEGER)",
    "CREATE TEMP VIEW v AS SELECT 1",
    "CREATE INDEX erp.ix ON item (item_no)",
    "ATTACH DATABASE ':memory:' AS other",
    "DETACH DATABASE erp",
    "PRAGMA query_only = OFF",
    "PRAGMA query_only = 0",
    "PRAGMA erp.journal_mode = WAL",
    "PRAGMA writable_schema = ON",
    "PRAGMA erp.user_version = 7",
    "VACUUM",
    "REINDEX",
    "ANALYZE",
    "BEGIN",
    "SELECT 1; DELETE FROM erp.item",
    "SELECT load_extension('x')",
]


def _make(dirpath: Path) -> None:
    for s in ("erp", "mes", "pms"):
        c = sqlite3.connect(dirpath / f"{s}.db")
        c.execute("CREATE TABLE item (item_seq INTEGER PRIMARY KEY, item_no TEXT NOT NULL)")
        c.execute("CREATE TABLE lot (lot_seq INTEGER PRIMARY KEY, item_seq INTEGER REFERENCES item(item_seq), heat_no TEXT)")
        c.executemany("INSERT INTO item VALUES (?, ?)", [(i, f"I{i:04d}") for i in range(1, 301)])
        c.executemany("INSERT INTO lot VALUES (?, ?, ?)", [(i, i, f"H{i}") for i in range(1, 11)])
        c.commit()
        c.close()


def _digest(dirpath: Path) -> str:
    h = hashlib.sha256()
    for s in ("erp", "mes", "pms"):
        h.update((dirpath / f"{s}.db").read_bytes())
    return h.hexdigest()


@pytest.fixture()
def tool(tmp_path):
    _make(tmp_path)
    t = SqlTool(tmp_path)
    yield t
    t.close()


@pytest.mark.parametrize("sql", WRITES)
def test_write_is_refused(tool, tmp_path, sql):
    before = _digest(tmp_path)
    r = tool.run_sql(sql)
    assert r["ok"] is False, r
    assert tool.run_sql("SELECT COUNT(*) FROM erp.item")["rows"] == [[300]]
    assert tool.run_sql("SELECT item_no FROM erp.item WHERE item_seq = 1")["rows"] == [["I0001"]]
    assert _digest(tmp_path) == before


def test_query_only_stays_on(tool):
    tool.run_sql("PRAGMA query_only = OFF")
    assert tool.conn.execute("PRAGMA query_only").fetchone()[0] == 1


def test_read_and_cross_system_join(tool):
    r = tool.run_sql("SELECT e.item_no, m.heat_no FROM erp.item e JOIN mes.lot m ON m.item_seq = e.item_seq ORDER BY e.item_seq LIMIT 3")
    assert r["ok"] and r["columns"] == ["item_no", "heat_no"]
    assert r["rows"] == [["I0001", "H1"], ["I0002", "H2"], ["I0003", "H3"]]


def test_row_limit(tool):
    r = tool.run_sql("SELECT * FROM erp.item")
    assert r["ok"] and r["row_count"] == 200 and r["truncated"] is True
    r = tool.run_sql("SELECT * FROM erp.item LIMIT 10")
    assert r["row_count"] == 10 and r["truncated"] is False


def test_timeout(tmp_path):
    _make(tmp_path)
    t = SqlTool(tmp_path, timeout_sec=0.5)
    r = t.run_sql("WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) FROM c")
    assert r["ok"] is False and "시간 제한" in r["error"]
    assert t.run_sql("SELECT 1")["ok"]  # 끊은 뒤에도 다음 질의는 돈다
    t.close()


def test_helpers(tool):
    lt = tool.list_tables("mes")
    assert lt["ok"] and [x["table"] for x in lt["tables"]] == ["item", "lot"] and lt["tables"][0]["rows"] == 300
    d = tool.describe("pms", "lot")
    assert d["primary_key"] == ["lot_seq"]
    assert d["foreign_keys"] == [{"columns": ["item_seq"], "ref_table": "item", "ref_columns": ["item_seq"]}]
    assert d["columns"][2] == {"name": "heat_no", "type": "TEXT", "nullable": True}
    assert tool.sample("erp", "item", 3)["row_count"] == 3
    assert tool.describe("erp", "nope")["ok"] is False
    assert tool.list_tables("gw")["ok"] is False


def test_read_pragma_allowed(tool):
    r = tool.run_sql("PRAGMA erp.table_info(item)")
    assert r["ok"] and r["row_count"] == 2


@pytest.mark.skipif(not (HERE / "db" / "erp.db").is_file(), reason="시드 DB가 없음(build_db.py)")
def test_seed_db_untouched():
    files = [HERE / "db" / f"{s}.db" for s in ("erp", "mes", "pms")]
    before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    t = SqlTool()
    for sql in WRITES:
        sql = sql.replace("erp.item", "erp.sy_user").replace("(item_seq, item_no)", "(user_seq)").replace("VALUES (99, 'X')", "VALUES (99)") \
                 .replace("VALUES (1, 'X')", "VALUES (1)").replace("SET item_no = 'X'", "SET user_seq = 0").replace("ON item (item_no)", "ON sy_user (user_seq)")
        assert t.run_sql(sql)["ok"] is False, sql
    assert t.run_sql("SELECT COUNT(*) FROM erp.sy_user")["ok"]
    t.close()
    assert [hashlib.sha256(f.read_bytes()).hexdigest() for f in files] == before


@pytest.mark.parametrize("sql", [w for w in WRITES if w not in ("REINDEX",)])
def test_lower_layers_refuse_without_first_word_guard(tool, tmp_path, sql):
    """첫 낱말 검사를 건너뛰어도(내부 `_run`) 권한 검사기·query_only·mode=ro가 막는다. REINDEX는 바꿀 것이 없어 SQLite가 그냥 지나간다."""
    before = _digest(tmp_path)
    assert tool._run(sql)["ok"] is False, sql
    assert _digest(tmp_path) == before
