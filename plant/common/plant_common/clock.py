"""한국 표준시 시각.

DB에는 시간대 없는 `datetime2`로 한국 표준시를 저장한다(연동 계약 6절 "시각").
테스트는 `freeze()`로 시각을 고정한다.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), "KST")

_frozen: datetime | None = None


def now() -> datetime:
    """초 단위로 자른 한국 표준시(시간대 없음)."""
    return now_ms().replace(microsecond=0)


def now_ms() -> datetime:
    """밀리초까지의 한국 표준시(시간대 없음). 연동 기록의 `datetime2(3)` 칸에 쓴다."""
    if _frozen is not None:
        return _frozen
    t = datetime.now(KST).replace(tzinfo=None)
    return t.replace(microsecond=(t.microsecond // 1000) * 1000)


def today() -> date:
    return now().date()


def epoch_seconds() -> int:
    """연동 서명의 `X-IF-Timestamp`(초)."""
    return int(now_ms().replace(tzinfo=KST).timestamp())


@contextmanager
def freeze(at: datetime):
    """테스트용: 이 블록 안에서 `now()`가 `at`을 돌려준다."""
    global _frozen
    old = _frozen
    _frozen = at
    try:
        yield
    finally:
        _frozen = old


def set_frozen(at: datetime | None) -> None:
    global _frozen
    _frozen = at
