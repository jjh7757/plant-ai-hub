"""데이터 변경 기록 (ERP 01 7.8절, `sy_data_change_log`).

자동 기록은 `db/hooks.py`가 한다. 확정·확정취소·재전송처럼 칸의 변경이 아닌 처리는
`log_change()`로 직접 남긴다.

```python
log_change("da_cust", cust.cust_seq, "확정", {"status": ["작성", "확정"]})
```
"""

from __future__ import annotations

import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from . import clock
from . import context as ctxmod
from .db.engine import current_session
from .system import cfg, is_configured


def _json_default(v: Any):
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, bytes):
        return "(binary)"
    return str(v)


def to_json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=_json_default)


def write_change_rows(session: Session, rows: list[tuple[str, str, str, dict | None]]) -> None:
    if not rows or not is_configured() or not cfg().has("data_change_log"):
        return
    b = cfg().b("data_change_log")
    ctx = ctxmod.current()
    now = clock.now()
    values = []
    for table_name, key, kind, changes in rows:
        v: dict[str, Any] = {}

        def put(logical: str, value: Any) -> None:
            name = b.attr_name(logical)
            if name:
                v[name] = value

        put("table_name", table_name)
        put("row_key", str(key)[:100])
        put("work_kind", kind)
        put("changes", to_json(changes or {}))
        put("worker_user_seq", ctx.user_seq)
        put("program_seq", ctx.program_seq)
        put("company_seq", ctx.company_seq)
        put("actor_kind", {"user": "사용자", "if": "연동", "system": "시스템"}.get(ctx.actor_kind, "시스템"))
        put("actor_label", ctx.actor_label)
        put("created_at", now)
        values.append(v)
    session.connection().execute(insert(b.model.__table__), values)


def log_change(table_name: str, key: Any, work_kind: str, changes: dict | None = None, *, session: Session | None = None) -> None:
    s = session or current_session()
    s.flush()
    write_change_rows(s, [(table_name, str(key), work_kind, changes)])


def change_history(table_names: list[str], key_prefix: str, *, session: Session | None = None, limit: int = 500) -> list[dict]:
    """변경내역 팝업의 원천. 머리 테이블과 명세 테이블을 함께 볼 때 키 앞부분으로 찾는다."""
    s = session or current_session()
    b = cfg().b("data_change_log")
    key_col = b.col("row_key")
    q = (
        select(b.model)
        .where(b.col("table_name").in_(table_names))
        .where((key_col == key_prefix) | key_col.like(f"{key_prefix},%"))
        .order_by(b.col("created_at").desc())
        .limit(limit)
    )
    out = []
    for row in s.scalars(q):
        changes = json.loads(b.get(row, "changes") or "{}")
        out.append(
            {
                "created_at": b.get(row, "created_at"),
                "worker_user_seq": b.get(row, "worker_user_seq"),
                "table_name": b.get(row, "table_name"),
                "row_key": b.get(row, "row_key"),
                "work_kind": b.get(row, "work_kind"),
                "changes": changes,
            }
        )
    return out
