"""읽기 전용 질의 도구(설계 AI 33, 2절·3절). 조건 A·B가 같이 쓴다.

- 시드 DB 세 파일을 한 연결에 `erp`, `mes`, `pms` 이름으로 붙인다. 테이블은 `erp.sy_user`처럼 시스템 이름을 앞에 붙여 부른다.
- 읽기만 한다. 네 겹으로 막는다.
  1. 파일을 `mode=ro` URI로 연다.
  2. `PRAGMA query_only=ON`.
  3. SQLite 권한 검사기(authorizer)가 읽기(SELECT·READ·함수·WITH 재귀)와 정해진 읽기 PRAGMA 말고는 모두 거절한다.
     ATTACH·DETACH, 임시 테이블·뷰 만들기, PRAGMA 값 바꾸기도 여기서 막힌다.
  4. 첫 낱말이 SELECT·WITH·VALUES·EXPLAIN·PRAGMA가 아닌 문장은 실행하지 않는다.
- 한 질의에 결과는 200행까지, 시간은 5초까지다. 넘으면 결과를 자르거나(`truncated`) 질의를 끊는다.

    from sqltool import run_sql, list_tables, describe, sample
    run_sql("SELECT COUNT(*) FROM mes.wd_weld")

    uv run python sqltool.py "SELECT COUNT(*) FROM mes.wd_weld"      # 손으로 시험할 때
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYSTEMS = ("erp", "mes", "pms")
MAX_ROWS = 200
TIMEOUT_SEC = 5.0

# 값을 읽기만 하는 PRAGMA(인자 없이 또는 테이블 이름만 받는 것). 값을 넣는 꼴(`PRAGMA x = y`)은 모두 거절한다.
_READ_PRAGMAS = {"table_info", "table_xinfo", "foreign_key_list", "index_list", "index_info", "index_xinfo"}
_VALUE_PRAGMAS = {"query_only"}
# 첫 낱말이 이것이 아니면 실행하지 않는다(네 번째 겹. REINDEX처럼 바꿀 것이 없어 권한 검사에 걸리지 않는 문장도 막는다)
_FIRST_WORDS = {"SELECT", "WITH", "VALUES", "EXPLAIN", "PRAGMA"}
_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}


class ReadOnlyError(Exception):
    pass


def _authorizer(action, arg1, arg2, dbname, source):
    if action in _ALLOWED:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        name = (arg1 or "").lower()
        if name in _READ_PRAGMAS:  # PRAGMA table_info(t)는 arg2에 테이블 이름이 온다
            return sqlite3.SQLITE_OK
        if name in _VALUE_PRAGMAS and arg2 is None:  # 값을 읽기만(`PRAGMA query_only`). 값을 넣으면 arg2가 찬다
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _first_word(sql: str) -> str:
    """앞의 공백·주석을 건너뛴 첫 낱말(대문자)."""
    s = sql.lstrip()
    while s.startswith(("--", "/*")):
        if s.startswith("--"):
            s = s.split("\n", 1)[1] if "\n" in s else ""
        else:
            s = s.split("*/", 1)[1] if "*/" in s else ""
        s = s.lstrip()
    word = ""
    for ch in s:
        if not (ch.isalpha() or ch == "_"):
            break
        word += ch
    return word.upper()


class SqlTool:
    def __init__(self, db_dir: Path | None = None, max_rows: int = MAX_ROWS, timeout_sec: float = TIMEOUT_SEC):
        self.db_dir = Path(db_dir or HERE / "db")
        self.max_rows = max_rows
        self.timeout_sec = timeout_sec
        self.conn = sqlite3.connect("file::memory:", uri=True, check_same_thread=False)
        for s in SYSTEMS:
            p = (self.db_dir / f"{s}.db").resolve()
            if not p.is_file():
                raise FileNotFoundError(f"시드 DB가 없습니다: {p} (build_db.py로 만드십시오)")
            self.conn.execute(f"ATTACH DATABASE ? AS {s}", (p.as_uri() + "?mode=ro",))
        self.conn.execute("PRAGMA query_only=ON")
        self.conn.set_authorizer(_authorizer)  # 여기부터 ATTACH·쓰기·PRAGMA 값 바꾸기가 막힌다
        self._deadline = 0.0
        self.conn.set_progress_handler(self._progress, 10_000)

    def _progress(self) -> int:
        return 1 if time.monotonic() > self._deadline else 0  # 0이 아니면 SQLite가 질의를 끊는다

    def _run(self, sql: str, params: tuple = ()) -> dict:
        self._deadline = time.monotonic() + self.timeout_sec
        t0 = time.monotonic()
        try:
            cur = self.conn.execute(sql, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(self.max_rows + 1)
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "interrupted" in msg:
                msg = f"시간 제한 {self.timeout_sec:g}초를 넘어 질의를 끊었습니다."
            elif "one statement" in msg:
                msg = f"한 번에 한 문장만 실행합니다: {msg}"
            elif "not authorized" in msg or "readonly" in msg or "read-only" in msg or "query_only" in msg:
                msg = f"읽기 전용 도구라 거절했습니다: {msg}"
            return {"ok": False, "error": msg}
        except sqlite3.Warning as e:  # 예전 판의 sqlite3는 두 문장을 Warning으로 알린다
            return {"ok": False, "error": f"한 번에 한 문장만 실행합니다: {e}"}
        truncated = len(rows) > self.max_rows
        rows = [list(r) for r in rows[: self.max_rows]]
        return {"ok": True, "columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
                "seconds": round(time.monotonic() - t0, 3)}

    def run_sql(self, sql: str) -> dict:
        """읽기 질의 하나를 실행한다. `{"ok", "columns", "rows", "row_count", "truncated"}` 또는 `{"ok": False, "error"}`."""
        if _first_word(sql) not in _FIRST_WORDS:
            return {"ok": False, "error": f"읽기 전용 도구라 거절했습니다: {', '.join(sorted(_FIRST_WORDS))}로 시작하는 문장만 실행합니다."}
        return self._run(sql)

    def list_tables(self, system: str) -> dict:
        """시스템의 테이블 이름과 행 수."""
        if system not in SYSTEMS:
            return {"ok": False, "error": f"시스템은 {', '.join(SYSTEMS)} 중 하나입니다."}
        out = []
        for (name,) in self.conn.execute(f"SELECT name FROM {system}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            n = self.conn.execute(f'SELECT COUNT(*) FROM {system}."{name}"').fetchone()[0]
            out.append({"table": name, "rows": n})
        return {"ok": True, "system": system, "tables": out}

    def describe(self, system: str, table: str) -> dict:
        """컬럼(이름·형식·NULL 여부), 기본 키, 선언된 외래 키, 행 수. 조건 A의 스키마 자료와 같은 꼴이다."""
        if system not in SYSTEMS:
            return {"ok": False, "error": f"시스템은 {', '.join(SYSTEMS)} 중 하나입니다."}
        exists = self.conn.execute(f"SELECT 1 FROM {system}.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not exists:
            return {"ok": False, "error": f"{system}에 테이블 {table}이(가) 없습니다."}
        cols = list(self.conn.execute(f'PRAGMA {system}.table_info("{table}")'))
        fks: dict[int, dict] = {}
        for r in self.conn.execute(f'PRAGMA {system}.foreign_key_list("{table}")'):
            fk = fks.setdefault(r[0], {"columns": [], "ref_table": r[2], "ref_columns": []})
            fk["columns"].append(r[3])
            fk["ref_columns"].append(r[4])
        n = self.conn.execute(f'SELECT COUNT(*) FROM {system}."{table}"').fetchone()[0]
        return {"ok": True, "system": system, "table": table, "rows": n,
                "columns": [{"name": c[1], "type": c[2], "nullable": not c[3]} for c in cols],
                "primary_key": [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]],
                "foreign_keys": [fks[k] for k in sorted(fks)]}

    def sample(self, system: str, table: str, n: int = 5) -> dict:
        """앞의 n행(최대 200행)."""
        d = self.describe(system, table)
        if not d["ok"]:
            return d
        n = max(1, min(int(n), self.max_rows))
        return self._run(f'SELECT * FROM {system}."{table}" LIMIT {n}')

    def close(self) -> None:
        self.conn.close()


_default: SqlTool | None = None


def _tool() -> SqlTool:
    global _default
    if _default is None:
        _default = SqlTool()
    return _default


def run_sql(sql: str) -> dict:
    return _tool().run_sql(sql)


def list_tables(system: str) -> dict:
    return _tool().list_tables(system)


def describe(system: str, table: str) -> dict:
    return _tool().describe(system, table)


def sample(system: str, table: str, n: int = 5) -> dict:
    return _tool().sample(system, table, n)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(run_sql(" ".join(sys.argv[1:])), ensure_ascii=False, indent=1, default=str))
