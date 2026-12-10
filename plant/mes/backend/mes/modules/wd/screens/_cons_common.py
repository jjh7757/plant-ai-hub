"""04-07·04-08·04-09(용접재료 화면)이 함께 쓰는 도우미. `_common.py`(WPS·이음 화면 몫)와 따로 둔다.

- 공장 데이터 권한은 01 기준정보 화면의 도우미를 그대로 쓴다(`md/screens/_common.py`).
- `FOREMAN`의 행 조건 "자기 작업반"(8.2절 `WD.CONS.ISSUE`): 설치 관리자·`WELDENG`은 모든 작업반, 그 밖은 자기가 반장인 작업반만(`need_crew`).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import ScreenContext

from ...md.models import MdCrew
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, truth
from ...sy import services as _sy

__all__ = ["need_read_plant", "need_write_plant", "plant_cond", "truth", "crew_scope", "need_crew", "day_range", "to_date", "who"]


def who(ctx: ScreenContext) -> int | None:
    """처리하는 사람의 작업자 키(설치 관리자는 None)."""
    return ctx.user.emp_seq


def crew_scope(ctx: ScreenContext) -> set[int] | None:
    """불출·반납·폐기를 할 수 있는 작업반. `None` = 모두."""
    if _sy.is_super(ctx.user):
        return None
    wseq = _sy.worker_seq_of(ctx.user)
    if "WELDENG" in {g.group_cd for g in _sy.effective_groups(wseq, session=ctx.session)}:
        return None
    if wseq is None:
        return set()
    return set(ctx.session.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == wseq)))


def need_crew(ctx: ScreenContext, crew_seq: int | None, what: str) -> None:
    scope = crew_scope(ctx)
    if scope is not None and crew_seq not in scope:
        raise Forbidden(f"자기가 반장인 작업반의 불출만 {what}할 수 있습니다.")


def to_date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None


def day_range(d1: date | None, d2: date | None) -> tuple[datetime | None, datetime | None]:
    """기간 [d1 00:00, d2 + 1일 00:00)."""
    return (datetime.combine(d1, time.min) if d1 else None, datetime.combine(d2 + timedelta(days=1), time.min) if d2 else None)
