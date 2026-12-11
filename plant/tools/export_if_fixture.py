"""보내는 쪽 DB의 연동 대기열(보냄 건)을 받는 쪽 시연 seed가 쓸 견본 파일(JSON)로 뽑는다.

받는 쪽 시연 seed가 "상대가 이런 것을 보냈다"를 손으로 지어내면 실제 송신과 어긋난다(`plant/docs/시연-자료-대조.md`).
보내는 쪽 시연 DB가 실제로 만든 본문을 그대로 뽑아 두고, 받는 쪽 seed가 그것을 자기 수신 처리에 넣으면 어긋날 수 없다.
보내는 쪽 시연 seed를 고치면 견본을 새로 뽑는다. **견본 전부를 한 번에 뽑는 도구는 `refresh_fixtures.py`**(네 시스템을 임시 DB로 reset하고 이 파일의 `export`와 같은 규칙으로
뽑아 저장소의 것과 견준다. 전체 동기화 뒤의 대기열·`erp_appr_docs.json`·`erp_drafts.json`도 다시 만든다). 이 스크립트는 대기열 하나에서 견본 하나만 뽑는 낮은 층이다.

저장소 루트에서(표준 라이브러리만 쓴다)::

    python plant/tools/export_if_fixture.py --db plant/erp/backend/data/erp_demo.db --if IF-PMS --out plant/pms/backend/pms/demo_fixture/erp_outbox.json

- `--if`: 인터페이스 번호의 앞부분(쉼표로 여럿). 예: `IF-PMS`, `IF-MES-01,IF-MES-02`.
- 받은 보류 건(`hold_reason`이 있는 행)은 빼고, 생성 순서(`outbox_seq`)대로 쓴다.
- 한 건 = `{seq, if_no, if_key, created_at, payload}`. 인증키·요청 ID 같은 전송 계층 값은 넣지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path


def export(db: Path, prefixes: list[str]) -> list[dict]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("pragma table_info(if_outbox)")}
    if not cols:
        raise SystemExit(f"{db}: if_outbox 표가 없습니다.")
    out = []
    for r in con.execute("select * from if_outbox order by outbox_seq"):
        d = dict(r)
        if not any(d["if_no"].startswith(p) for p in prefixes):
            continue
        if d.get("hold_reason"):
            continue
        row = {"seq": d["outbox_seq"], "if_no": d["if_no"], "if_key": d["if_key"], "created_at": d["created_at"],
               "payload": json.loads(d["payload"]) if d["payload"] else None}
        for extra in ("seq_no", "method", "path"):  # MES·그룹웨어 대기열에만 있는 칸
            if extra in cols and d.get(extra) is not None:
                row[extra] = d[extra]
        out.append(row)
    con.close()
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="연동 대기열의 보냄 건을 견본 파일로 뽑는다.")
    ap.add_argument("--db", required=True, help="보내는 쪽 SQLite 파일")
    ap.add_argument("--if", dest="prefixes", required=True, help="인터페이스 번호 앞부분(쉼표로 여럿)")
    ap.add_argument("--out", required=True, help="쓸 JSON 파일")
    a = ap.parse_args(argv)
    rows = export(Path(a.db), [p.strip() for p in a.prefixes.split(",") if p.strip()])
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    by = {}
    for r in rows:
        by[r["if_no"]] = by.get(r["if_no"], 0) + 1
    print(f"{out}: {len(rows)}건 " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
