"""SQL Server 시험 DB 네 개의 표별 행 수·내용 지문을 떠 두고 두 시점을 맞댄다(`live_check.py`의 SQL Server판, 더 얕다).

    uv run --extra mssql --directory plant/erp/backend python ../../tools/live_check_mssql.py snapshot mseed
    uv run --extra mssql --directory plant/erp/backend python ../../tools/live_check_mssql.py diff mseed mreplay

접속 정보는 각 시스템 `backend/mssql.local.env`(비밀값이 들어 있어 저장소에서 무시된다)의 `<SYS>_DATABASE_URL`에서 읽는다.
지문은 `*_at`·`*_by` 칸(작성·수정 시각·사람)과 `*request_id`(마지막으로 받은 요청 ID)를 뺀 행 내용의 해시다. 결과는 `plant/.live/mssql_snap/<이름>.json`.
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.parse
from pathlib import Path

PLANT = Path(__file__).resolve().parent.parent
SNAP = PLANT / ".live" / "mssql_snap"
SYSTEMS = ["erp", "pms", "mes", "gw"]


def connect(sysname: str):
    import pymssql

    for line in (PLANT / sysname / "backend" / "mssql.local.env").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{sysname.upper()}_DATABASE_URL="):
            u = urllib.parse.urlparse(line.split("=", 1)[1].strip().replace("mssql+pymssql://", "mssql://"))
            return pymssql.connect(server=u.hostname, port=u.port or 1433, user=urllib.parse.unquote(u.username or ""),
                                   password=urllib.parse.unquote(u.password or ""), database=u.path.lstrip("/"), autocommit=True)
    raise SystemExit(f"{sysname}: DATABASE_URL이 없습니다")


def snapshot_system(sysname: str) -> dict:
    con = connect(sysname)
    cur = con.cursor()
    cur.execute("select name from sys.tables order by name")
    out = {}
    for (t,) in cur.fetchall():
        c2 = con.cursor()
        c2.execute(f"select * from [{t}]")
        cols = [d[0] for d in c2.description]
        keep = [i for i, n in enumerate(cols) if not (n.endswith("_at") or n.endswith("_by") or n.endswith("request_id") or n.endswith("_batch_id"))]
        lines = sorted(repr([r[i] for i in keep]) for r in c2.fetchall())
        out[t] = [len(lines), hashlib.md5("\n".join(lines).encode("utf-8", "replace")).hexdigest()[:12]]
    con.close()
    return out


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    SNAP.mkdir(parents=True, exist_ok=True)
    if argv[0] == "snapshot":
        data = {s: snapshot_system(s) for s in SYSTEMS}
        (SNAP / f"{argv[1]}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print({s: len(v) for s, v in data.items()}, "표")
        return 0
    if argv[0] == "diff":
        a = json.loads((SNAP / f"{argv[1]}.json").read_text(encoding="utf-8"))
        b = json.loads((SNAP / f"{argv[2]}.json").read_text(encoding="utf-8"))
        for s in SYSTEMS:
            ch = [(t, a[s].get(t), b[s].get(t)) for t in sorted(set(a[s]) | set(b[s])) if a[s].get(t) != b[s].get(t)]
            print(f"== {s}: 달라진 표 {len(ch)}개")
            for t, x, y in ch:
                print(f"  {t}: 행 {x[0] if x else '-'} -> {y[0] if y else '-'}" + ("" if x and y and x[0] != y[0] else " (내용 바뀜)"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
