"""기록 정리 장치 — `@purge`와 `SY.LOG.PURGE`가 쓰는 처리 (그룹웨어 01 3.8절, 7.16절, 9.1절 "예약·기록").

- `purge(table, date_column, target_cd)`: 기록 테이블을 보관대상(1528)에 걸어 등록한다. 정리는 `SY.LOG.PURGE` 하나만 한다
  (응용 안에 기록을 고치거나 지우는 길이 없다, 7.16절). 한 보관대상에 테이블이 여럿이면(연동 기록, 문서 열람 이력) 테이블마다 한 번씩 등록하고
  같은 기간으로 모두 지운다. 02~04는 자기 `registration.py`에서 부른다. 같은 등록을 되풀이해도 겹치지 않는다.
- 지우는 기준은 `sy_retention`의 보관 기간(`keep_value`·`keep_unit`)이다. **최소 기간(`min_value`)보다 이른 기록은 어떤 경우에도 지우지 않는다**
  (두 기준 가운데 더 오래된 날을 경계로 삼는다. 표를 직접 고쳐 최소보다 짧게 넣어도 최소가 이긴다 — 더 막는 쪽, 7.16절).
- 정리방식(1529): `행 삭제`만 행을 지운다. `본문 비움`은 등록 때 정한 칸(`blank`)만 비운다(연동 대기열 본문). `정리 안 함`·`파일 삭제`는 이 작업이
  건드리지 않는다(첨부 파일은 `SY.ATTACH.PURGE`가 맡는다, 7.11절). 기간이 비어 있어도(`keep_value` NULL) 지우지 않는다.
- 정리 결과는 대상마다 `last_purge_at`·`last_purge_count`와 실행 기록의 상세에 남긴다. 이 갱신은 데이터 변경 기록에 쌓지 않는다
  (정리 때마다 기록이 늘어나지 않게 SQL로 직접 갱신한다).
- 기록 행은 SQL 삭제로 지운다(ORM 삭제가 아님). 정리하는 기록 테이블에는 외래 키가 없다(6.7절).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import DateTime, delete, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ...db import Base
from .models import SyRetention

UNITS = ("일", "월", "년")


@dataclass(frozen=True)
class PurgeTarget:
    table: str
    date_column: str
    target: str  # 보관대상(1528) 이름
    blank: str | None = None  # 값이 있으면 행을 지우지 않고 이 칸만 비운다(`본문 비움`)
    only_done: str | None = None  # 이 칸이 비어 있지 않은 행에만 건다
    state_column: str | None = None  # 이 코드 칸의 값이 `state_in`의 이름일 때만 건다
    state_in: tuple[str, ...] | None = None


# 등록 목록: (테이블, 보관대상) → 등록. 같은 쌍을 다시 불러도 한 줄이다.
_REGISTRY: dict[tuple[str, str], PurgeTarget] = {}


def purge(table: str, date_column: str, target_cd: str, *, blank: str | None = None, only_done: str | None = None,
          state_column: str | None = None, state_in: tuple[str, ...] | None = None) -> None:
    """기록 테이블을 보관대상에 건다(9.1절 `@purge(table, date_column, target_cd)`). `target_cd`는 보관대상 이름(예 `문서 열람 이력`).
    `blank`는 `본문 비움`(칸만 비움), `only_done`은 그 칸이 비어 있지 않은 행만, `state_column`+`state_in`은 그 코드 칸의 이름이 든 행만 대상으로 한다."""
    if table not in Base.metadata.tables:
        raise ValueError(f"@purge: 테이블 '{table}'이 없습니다.")
    t = Base.metadata.tables[table]
    for c in (date_column, blank, only_done, state_column):
        if c and c not in t.c:
            raise ValueError(f"@purge: {table}에 칸 '{c}'이 없습니다.")
    _REGISTRY[(table, target_cd)] = PurgeTarget(table, date_column, target_cd, blank, only_done, state_column,
                                                tuple(state_in) if state_in else None)


def registered(target_name: str | None = None) -> list[PurgeTarget]:
    """등록된 정리 대상(등록 순서). 보관대상 이름을 주면 그 대상 것만."""
    return [p for p in _REGISTRY.values() if target_name is None or p.target == target_name]


def registered_tables(target_name: str) -> list[str]:
    """01-25 [로그 기간 설정]의 테이블 칸에 보일 이름(등록 순서)."""
    out: list[str] = []
    for p in registered(target_name):
        if p.table not in out:
            out.append(p.table)
    return out


# ---------------------------------------------------------------- 기간 계산


def days_of(value: int, unit: str) -> int:
    """기간을 날수로 어림해 견준다(일 1, 월 30, 년 365). 최소 검사에서 단위가 다른 두 기간을 견주려는 것이다."""
    return int(value) * {"일": 1, "월": 30, "년": 365}[unit]


def minus_period(d: date, value: int, unit: str) -> date:
    """`d`에서 기간을 뺀 날. 달·해를 빼서 날이 없으면(2월 30일 등) 그 달의 마지막 날."""
    if unit == "일":
        return d - timedelta(days=int(value))
    months = int(value) * (12 if unit == "년" else 1)
    idx = d.year * 12 + (d.month - 1) - months
    y, m = divmod(idx, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def cutoff_of(r: SyRetention, today: date) -> date | None:
    """이 날짜보다 이른 기록만 지운다. 기간이 비었으면 None(정리 안 함). 최소 기간이 있으면 두 경계 가운데 더 이른 날."""
    if r.keep_value is None or r.keep_unit not in UNITS:
        return None
    cut = minus_period(today, r.keep_value, r.keep_unit)
    if r.min_value is not None and r.keep_unit in UNITS:
        cut = min(cut, minus_period(today, r.min_value, r.keep_unit))
    return cut


# ---------------------------------------------------------------- 정리


@dataclass
class PurgeResult:
    target: str
    count: int = 0
    tables: dict[str, int] = field(default_factory=dict)
    skipped: str | None = None


def _retention_of(s: Session, target_name: str) -> SyRetention | None:
    try:
        cd = code("1528", target_name, session=s)
    except Exception:  # 등록한 이름이 보관대상 코드에 없다
        return None
    return s.scalars(select(SyRetention).where(SyRetention.target_cd == cd)).first()


def _purge_table(s: Session, p: PurgeTarget, cutoff: date) -> int:
    t = Base.metadata.tables[p.table]
    col = t.c[p.date_column]
    edge = datetime.combine(cutoff, datetime.min.time()) if isinstance(col.type, DateTime) else cutoff
    conds = [col < edge]
    if p.only_done:
        conds.append(t.c[p.only_done].is_not(None))
    if p.state_column and p.state_in:
        conds.append(t.c[p.state_column].in_([code(_major_of(s, p.table, p.state_column), n, session=s) for n in p.state_in]))
    if p.blank:
        conds.append(t.c[p.blank].is_not(None))
        res = s.execute(update(t).where(*conds).values({p.blank: None}))
    else:
        res = s.execute(delete(t).where(*conds))
    return int(res.rowcount or 0)


# 상태 칸의 사용자정의코드 대분류. 지금은 연동 대기열 `state`(1514) 하나뿐이다.
_STATE_MAJOR = {("if_outbox", "state"): "1514"}


def _major_of(s: Session, table: str, column: str) -> str:
    return _STATE_MAJOR[(table, column)]


def run_purge(s: Session, today: date | None = None) -> list[PurgeResult]:
    """`SY.LOG.PURGE`의 본체. 등록된 대상마다 보관 기간이 지난 기록을 지우고 결과를 `sy_retention`에 남긴다(커밋하지 않는다)."""
    today = today or clock.today()
    now = clock.now()
    out: list[PurgeResult] = []
    seen: list[str] = []
    for p in registered():
        if p.target not in seen:
            seen.append(p.target)
    for name in seen:
        res = PurgeResult(target=name)
        out.append(res)
        r = _retention_of(s, name)
        if r is None:
            res.skipped = "sy_retention에 보관대상이 없음"
            continue
        kind = code_name(r.purge_kind, session=s)
        if kind in ("정리 안 함", "파일 삭제"):
            res.skipped = f"정리방식 {kind}"
            continue
        cut = cutoff_of(r, today)
        if cut is None:
            res.skipped = "보관 기간 없음"
            continue
        for p in registered(name):
            if kind == "본문 비움" and not p.blank:
                continue  # 이 방식인 대상은 비울 칸이 있는 등록만 쓴다
            if kind == "행 삭제" and p.blank:
                continue
            n = _purge_table(s, p, cut)
            res.tables[p.table] = res.tables.get(p.table, 0) + n
            res.count += n
        s.execute(update(SyRetention).where(SyRetention.ret_seq == r.ret_seq)
                  .values(last_purge_at=now, last_purge_count=res.count))
    s.flush()
    s.expire_all()
    return out


# ---------------------------------------------------------------- 01 소유 기록 테이블의 등록 (3.8절)

purge("sy_login_log", "login_at", "로그인 기록")
purge("sy_prog_use_log", "used_at", "프로그램 사용 기록")
purge("sy_account_change_log", "work_at", "계정 변경 기록")
purge("sy_auth_change_log", "work_at", "권한 변경 기록")
purge("sy_data_change_log", "created_at", "데이터 변경 기록")
purge("sy_attach_view_log", "viewed_at", "첨부 열람 기록")
purge("if_log", "started_at", "연동 기록")
purge("if_outbox", "done_at", "연동 기록", only_done="done_at")  # 3.8절 "행은 연동 기록과 함께 1년"
purge("if_outbox", "done_at", "연동 대기열 본문", blank="payload", state_column="state", state_in=("성공",))  # 성공한 건의 본문만
purge("nt_item", "created_at", "알림·메일 기록")
purge("nt_mail", "created_at", "알림·메일 기록")
