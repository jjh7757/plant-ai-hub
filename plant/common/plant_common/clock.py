"""한국 표준시 시각.

DB에는 시간대 없는 `datetime2`로 한국 표준시를 저장한다(연동 계약 6절 "시각").
테스트는 `freeze()`로 시각을 고정한다.

시연은 `set_today(날짜)`로 "오늘"을 시연 기준일로 옮긴다(시연 시나리오: 화면 견본의 오늘은 2026-12-18). 날짜만 옮기고
시·분·초는 실제대로 흐른다. 옮기는 폭은 하루 단위라, 같은 날 띄운 시스템끼리는 시각이 같다. 연동 서명의 시각
(`epoch_seconds`)은 옮기지 않는다 — 전송 계층의 값이라 한쪽만 옮겨도 서명이 깨지지 않게 한다.

`set_demo_today("2026-12-19@2026-12-16")`처럼 "시연 날짜@실제 기준일"을 받으면 옮기는 폭을 (시연 날짜 − 실제 기준일, 여기서는 3일)로
고정하므로, 프로세스를 몇 번 다시 띄워도 같은 실제 날짜에는 같은 시연 날짜가 나오고 실제 하루마다 시연도 하루씩 넘어간다.
시연 서버는 2026-12-19부터 `2026-12-19@2026-12-19`처럼 두 날을 같게 받는다(폭 0, 실제 날짜로 돈다. `plant/showcase/README.md` "시연 날짜").
`@` 없는 `2026-12-19`는 `set_today`와 같다(뜰 때의 실제 오늘을 그 날짜로 맞춘다. 로컬 개발·테스트·시드용).

보여 주기용 되돌림: 저장·판정은 옮긴 시각 그대로 하고, 사람에게 실제 날짜로 보여 줄 곳(아침 점검)만 `to_real`·`real_text`로
옮긴 폭을 뺀다. 들어오는 실제 날짜(화면의 기간 필터)는 `from_real`로 옮긴 날짜로 바꿔 조회한다. 옮기지 않았으면 그대로다.
상시 시연 서버는 폭 0이고, 시드도 아침 점검 에이전트를 `날@같은 날`(폭 0)로 띄워 시드 중 글도 시나리오 날짜 그대로 쓴다.
"""

from __future__ import annotations

import re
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


def shifted_days() -> int:
    """`set_today`·`set_demo_today`가 옮긴 날 수. 옮기지 않았으면 0."""
    return _offset.days


def _days() -> timedelta:
    return timedelta(days=_offset.days)  # 옮기는 폭은 늘 하루 단위다


def to_real(t):
    """옮긴(시연) 날짜·시각 → 실제 날짜·시각. `datetime`·`date`를 같은 형으로 돌려준다. `None`은 `None`."""
    return None if t is None else t - _days()


def from_real(t):
    """실제 날짜·시각 → 옮긴(시연) 날짜·시각. `to_real`의 반대."""
    return None if t is None else t + _days()


_DATE_IN_TEXT = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")


def real_text(text: str) -> str:
    """글 안의 `YYYY-MM-DD`(ISO 시각의 날짜 부분 포함)를 모두 실제 날짜로 바꾼다. 날짜가 아닌 숫자 묶음은 그대로 둔다."""
    if not _offset.days or not isinstance(text, str):
        return text

    def one(m: re.Match) -> str:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return m.group(0)
        return (d - _days()).isoformat()

    return _DATE_IN_TEXT.sub(one, text)


def real_values(v):
    """JSON 같은 값(dict·list·str) 안의 글자 날짜를 모두 `real_text`로 바꾼 사본. 다른 값은 그대로."""
    if isinstance(v, str):
        return real_text(v)
    if isinstance(v, list):
        return [real_values(x) for x in v]
    if isinstance(v, dict):
        return {k: real_values(x) for k, x in v.items()}
    return v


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
