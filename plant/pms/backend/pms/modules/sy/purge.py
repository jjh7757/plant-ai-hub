"""기록 보관 정리의 등록부 (설계서 01 7.10절, 9.5절 `@purge`).

보관 기간이 지난 기록은 예약 작업 `SY.LOG.PURGE`(`jobs/log_purge.py`)만 지운다. 다른 문서의 기록 테이블은 자기 쪽에서 한 줄 등록한다.

```python
from pms.modules.sy.purge import purge

purge("dv_download_log", "downloaded_at", "04.keep.download_days")     # 보관 일수는 그 설정 키(숫자, 일)
```

`purge(...)`는 부르는 즉시 등록하고, 아무것도 감싸지 않는 장식자로도 쓸 수 있다(`@purge(...)`를 모델 클래스에 달아도 된다).
설정 키가 없거나 비어 있으면 `default_days`를 쓰고, 그것도 없으면 그 테이블은 건너뛴다(지우지 않는다).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common import clock

from .services import config


@dataclass
class PurgeSpec:
    table: str
    date_column: str
    config_key: str | None
    default_days: int | None = None
    extra: Callable[[Any], Any] | None = None  # 테이블 객체 → 더 걸 조건(다른 표가 가리키는 행을 남길 때)


PURGES: list[PurgeSpec] = []


def purge(table: str, date_column: str, config_key: str | None, *, default_days: int | None = None,
          extra: Callable[[Any], Any] | None = None):
    """보관 정리 대상 하나를 등록한다. 같은 (테이블)을 다시 등록하면 뒤의 것이 앞의 것을 대신한다."""
    PURGES[:] = [p for p in PURGES if p.table != table]
    PURGES.append(PurgeSpec(table, date_column, config_key, default_days, extra))

    def deco(obj):
        return obj

    return deco


def retention_days(s: Session, spec: PurgeSpec) -> int | None:
    days = config(spec.config_key, None, session=s) if spec.config_key else None
    return int(days) if days is not None else spec.default_days


def purge_all(s: Session, now: datetime | None = None) -> dict[str, int]:
    """등록된 테이블마다 보관 기간이 지난 행을 지운다. `{테이블: 지운 건수}`(보관 기간을 모르는 테이블은 건너뛴다)."""
    from ...db import Base

    t = now or clock.now()
    out: dict[str, int] = {}
    for spec in list(PURGES):
        days = retention_days(s, spec)
        table = Base.metadata.tables.get(spec.table)
        if days is None or table is None or spec.date_column not in table.c:
            continue
        col = table.c[spec.date_column]
        try:
            is_datetime = issubclass(col.type.python_type, datetime)
        except (NotImplementedError, AttributeError):
            is_datetime = True
        cutoff: datetime | date = (t - timedelta(days=days)) if is_datetime else (t - timedelta(days=days)).date()
        stmt = delete(table).where(col < cutoff)
        if spec.extra is not None:
            stmt = stmt.where(spec.extra(table))
        out[spec.table] = s.execute(stmt).rowcount or 0
    return out


# ---------------------------------------------------------------- 01의 기록 테이블 (7.10절)
# 순서가 뜻이 있다: 알림 한 줄(nt_item)이 메일(nt_mail)을 가리키므로 줄을 먼저 지우고, 가리키는 줄이 남은 메일은 남긴다.


def _mail_unreferenced(table):
    from ...db import Base

    item = Base.metadata.tables["nt_item"]
    return table.c.mail_seq.not_in(select(item.c.mail_seq).where(item.c.mail_seq.is_not(None)))


purge("sy_login_log", "attempted_at", "01.keep.login_log_days")
purge("sy_audit_log", "occurred_at", "01.keep.audit_log_days")
purge("sy_download_log", "downloaded_at", "01.keep.audit_log_days")  # 감사 기록·다운로드 기록 5년
purge("nt_item", "created_at", "01.keep.nt_days")
purge("nt_mail", "created_at", "01.keep.nt_days", extra=_mail_unreferenced)
purge("if_log", "created_at", None, default_days=365)  # 연동 기록 1년(3.5절 표에 설정 키가 없다)
