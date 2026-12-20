"""시드 DB 비교에 쓰는 정렬 덤프와 해시(설계 AI 33, 0단계).

파일 바이트는 페이지 배치·빈 칸 때문에 같은 자료여도 다를 수 있으므로, 자료가 같은지는 정렬한 덤프로 본다.

- 테이블은 이름순으로 놓는다(`sqlite_` 로 시작하는 내부 테이블은 뺀다).
- 테이블마다 `CREATE TABLE` 문 한 줄 뒤에 행을 놓는다. 행은 모든 컬럼 값을 정해진 꼴(아래 `encode_row`)의 글로 바꾼 뒤 그 글의 순서로 정렬한다.
  같은 글이면 모든 컬럼 값이 같으므로, 이 정렬은 모든 컬럼으로 정렬한 것과 같은 결과를 늘 같은 순서로 낸다.
- 덤프 전체를 UTF-8로 이어 SHA-256을 낸다.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path


def norm_sha256(path: Path) -> str:
    """줄 끝을 \\n 으로 맞춘 파일의 SHA-256(근거 파일 확인용, `plant/netlab/sysgraph.toml`과 같은 규칙)."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def encode_value(v) -> object:
    """JSON으로 적을 수 있는 꼴로 바꾼다. 형식이 다른 같은 값(1과 1.0, '1')이 섞이지 않게 형식을 함께 적는다."""
    if v is None:
        return None
    if isinstance(v, bytes):
        return {"b": v.hex()}
    if isinstance(v, float):
        return {"f": repr(v)}
    if isinstance(v, int):
        return {"i": v}
    return v  # str


def encode_row(row: tuple) -> str:
    return json.dumps([encode_value(v) for v in row], ensure_ascii=False, separators=(",", ":"))


def user_tables(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """(이름, CREATE 문). 이름순."""
    return list(conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ))


def table_rows(conn: sqlite3.Connection, name: str) -> list[str]:
    return sorted(encode_row(r) for r in conn.execute(f'SELECT * FROM "{name}"'))


def columns(conn: sqlite3.Connection, name: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')]


def open_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def sorted_dump_digest(path: Path, exclude: dict[str, list[str]] | None = None) -> dict:
    """정렬 덤프의 SHA-256과 테이블별 해시·행 수.

    `exclude`(테이블 → 컬럼 목록)를 주면 그 칸을 `"~"`로 바꾼 정렬 덤프의 SHA-256(`stable_sha256`)도 낸다.
    만들 때마다 달라지는 칸(시드 시각, 소금 친 해시, 무작위 요청 ID)을 빼고 나머지 자료가 같은지 보려는 것이다.
    """
    exclude = exclude or {}
    conn = open_ro(path)
    try:
        total, stable = hashlib.sha256(), hashlib.sha256()
        tables: dict[str, dict] = {}
        for name, sql in user_tables(conn):
            th = hashlib.sha256()
            head = f"-- {name}\n{sql}\n".encode("utf-8")
            total.update(head)
            stable.update(head)
            th.update(head)
            raw = [tuple(r) for r in conn.execute(f'SELECT * FROM "{name}"')]
            rows = sorted(encode_row(r) for r in raw)
            for line in rows:
                b = (line + "\n").encode("utf-8")
                total.update(b)
                th.update(b)
            cols = columns(conn, name)
            drop = {i for i, c in enumerate(cols) if c in set(exclude.get(name, []))}
            srows = sorted(encode_row(tuple("~" if i in drop else v for i, v in enumerate(r))) for r in raw) if drop else rows
            for line in srows:
                stable.update((line + "\n").encode("utf-8"))
            tables[name] = {"rows": len(rows), "sha256": th.hexdigest()}
        return {"sha256": total.hexdigest(), "stable_sha256": stable.hexdigest(), "tables": tables}
    finally:
        conn.close()


def masked_rows(path: Path, table: str, drop_cols: list[str]) -> list[str]:
    """`drop_cols` 칸을 `"~"`로 바꾼 정렬 행."""
    conn = open_ro(path)
    try:
        cols = columns(conn, table)
        drop = {i for i, c in enumerate(cols) if c in set(drop_cols)}
        return sorted(encode_row(tuple("~" if i in drop else v for i, v in enumerate(r))) for r in conn.execute(f'SELECT * FROM "{table}"'))
    finally:
        conn.close()


def pk_columns(path: Path, table: str) -> list[str]:
    conn = open_ro(path)
    try:
        return [r[1] for r in sorted(conn.execute(f'PRAGMA table_info("{table}")'), key=lambda r: r[5]) if r[5]]
    finally:
        conn.close()


def column_diff(a: Path, b: Path, table: str) -> dict:
    """두 DB의 같은 테이블에서 값 묶음(순서 무시)이 다른 컬럼과 다른 행 수를 낸다."""
    ca, cb = open_ro(a), open_ro(b)
    try:
        cols = columns(ca, table)
        ra = [tuple(r) for r in ca.execute(f'SELECT * FROM "{table}"')]
        rb = [tuple(r) for r in cb.execute(f'SELECT * FROM "{table}"')]
        diff_cols = []
        for i, c in enumerate(cols):
            va = sorted(json.dumps(encode_value(r[i]), ensure_ascii=False) for r in ra)
            vb = sorted(json.dumps(encode_value(r[i]), ensure_ascii=False) for r in rb)
            if va != vb:
                diff_cols.append(c)
        sa = {encode_row(r) for r in ra}
        sb = {encode_row(r) for r in rb}
        return {"rows_a": len(ra), "rows_b": len(rb), "rows_only_a": len(sa - sb), "rows_only_b": len(sb - sa), "columns": diff_cols}
    finally:
        ca.close()
        cb.close()
