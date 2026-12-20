"""조건 A가 받는 원본 스키마 자료를 만든다(설계 AI 33, 0단계).

DB 자체가 가진 정보만 넣는다: 시스템, 테이블, 컬럼(이름·형식·NULL 여부), 기본 키, 선언된 외래 키, 행 수.
모델 소스의 주석·docstring·`comment=`은 넣지 않는다(넣을지는 따로 정한다).

    uv run python dump_schema.py      # schema/schema.jsonl (테이블마다 JSON 한 줄)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dbdump import open_ro

HERE = Path(__file__).resolve().parent
SYSTEMS = ("erp", "mes", "pms")


def table_record(conn, system: str, name: str) -> dict:
    cols = list(conn.execute(f'PRAGMA table_info("{name}")'))  # cid, name, type, notnull, dflt, pk
    pk = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]]
    fks: dict[int, dict] = {}
    for r in conn.execute(f'PRAGMA foreign_key_list("{name}")'):  # id, seq, table, from, to, ...
        fk = fks.setdefault(r[0], {"columns": [], "ref_table": r[2], "ref_columns": []})
        fk["columns"].append(r[3])
        fk["ref_columns"].append(r[4])
    rows = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    return {
        "system": system,
        "table": name,
        "rows": rows,
        "columns": [{"name": c[1], "type": c[2], "nullable": not c[3]} for c in cols],
        "primary_key": pk,
        "foreign_keys": [fks[k] for k in sorted(fks)],
    }


def build() -> list[dict]:
    out = []
    for s in SYSTEMS:
        conn = open_ro(HERE / "db" / f"{s}.db")
        try:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            out += [table_record(conn, s, n) for n in names]
        finally:
            conn.close()
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    recs = build()
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in recs]
    text = "\n".join(lines) + "\n"
    path = HERE / "schema" / "schema.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    for s in SYSTEMS:
        rs = [r for r in recs if r["system"] == s]
        print(f"{s}: 테이블 {len(rs)}(자료 있는 것 {sum(1 for r in rs if r['rows'])}), 컬럼 {sum(len(r['columns']) for r in rs)}, "
              f"외래 키 {sum(len(r['foreign_keys']) for r in rs)}, 글자 {sum(len(l) + 1 for l, r in zip(lines, recs) if r['system'] == s)}")
    print(f"전체: 테이블 {len(recs)}, 글자 {len(text)}, 바이트 {len(text.encode('utf-8'))} → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
