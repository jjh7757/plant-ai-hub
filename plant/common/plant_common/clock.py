"""한국 표준시 시각.

DB에는 시간대 없는 `datetime2`로 한국 표준시를 저장한다(연동 계약 6절 "시각").
테스트는 `freeze()`로 시각을 고정한다.

시연은 `set_today(날짜)`로 "오늘"을 시연 기준일로 옮긴다(시연 시나리오: 화면 견본의 오늘은 2027-01-18). 날짜만 옮기고
시·분·초는 실제대로 흐른다. 옮기는 폭은 하루 단위라, 같은 날 띄운 시스템끼리는 시각이 같다. 연동 서명의 시각
(`epoch_seconds`)은 옮기지 않는다 — 전송 계층의 값이라 한쪽만 옮겨도 서명이 깨지지 않게 한다.

시연 서버는 `set_demo_today("2027-01-19@2026-12-16")`처럼 "시연 날짜@실제 기준일"을 받는다. 옮기는 폭을 (시연 날짜 − 실제 기준일)로
고정하므로, 프로세스를 몇 번 다시 띄워도 같은 실제 날짜에는 같은 시연 날짜가 나오고 실제 하루마다 시연도 하루씩 넘어간다.
`@` 없는 `2027-01-19`는 `set_today`와 같다(뜰 때의 실제 오늘을 그 날짜로 맞춘다. 로컬 개발·테스트·시드용).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), "KST")

_frozen: datetime | None = None
_offset: timedelta = timedelta(0)  # set_today가 정한, 날짜를 옮기는 폭(하루 단위)


def now() -> datetime:
    """초 단위로 자른 한국 표준시(시간대 없음)."""
    return now_ms().replace(microsecond=0)


def now_ms() -> datetime:
    """밀리초까지의 한국 표준시(시간대 없음). 연동 기록의 `datetime2(3)` 칸에 쓴다."""
    if _frozen is not None:
        return _frozen
    return _real_ms() + _offset


def _real_ms() -> datetime:
    t = datetime.now(KST).replace(tzinfo=None)
    return t.replace(microsecond=(t.microsecond // 1000) * 1000)


def today() -> date:
    return now().date()


def epoch_seconds() -> int:
    """연동 서명의 `X-IF-Timestamp`(초)."""
    t = _frozen if _frozen is not None else _real_ms()
    return int(t.replace(tzinfo=KST).timestamp())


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


def set_today(d: date | None) -> None:
    """시연용: 지금부터 `today()`가 `d`가 되게 날짜를 옮긴다(`None`이면 되돌린다). 시각은 실제대로 흐른다.

    서버·실행기가 뜰 때 한 번 부른다. `freeze()`가 걸려 있는 동안에는 고정 시각이 먼저다.
    """
    global _offset
    _offset = timedelta(0) if d is None else timedelta(days=(d - _real_ms().date()).days)


def offset() -> timedelta:
    """`set_today`가 옮긴 폭. 옮기지 않았으면 0."""
    return _offset


def demo_offset(text: str, real_today: date) -> timedelta:
    """시연 날짜 문자열이 뜻하는 옮기는 폭. `시연날짜@실제기준일`이면 둘의 차이(고정), `시연날짜`만이면 `real_today`와의 차이.

    잘못된 꼴이면 `ValueError`.
    """
    text = (text or "").strip()
    demo, sep, base = text.partition("@")
    try:
        d = date.fromisoformat(demo.strip())
        b = date.fromisoformat(base.strip()) if sep else real_today
    except ValueError as e:
        raise ValueError(f"시연 날짜는 YYYY-MM-DD 또는 YYYY-MM-DD@YYYY-MM-DD(시연 날짜@실제 기준일) 꼴이어야 한다: {text!r}") from e
    return timedelta(days=(d - b).days)


def set_demo_today(text: str | None) -> None:
    """`*_DEMO_TODAY` 값으로 날짜를 옮긴다. 빈 값·`None`이면 아무것도 하지 않는다. 꼴은 `demo_offset` 참고."""
    global _offset
    if not (text or "").strip():
        return
    _offset = demo_offset(text, _real_ms().date())
