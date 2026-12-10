"""시계: 시연 기준일로 날짜 옮기기(`set_today`)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from plant_common import clock


@pytest.fixture(autouse=True)
def _reset():
    yield
    clock.set_today(None)


def test_set_today_moves_date_only():
    real = clock.now()
    clock.set_today(date(2027, 1, 18))
    shifted = clock.now()
    assert clock.today() in (date(2027, 1, 18), date(2027, 1, 19))  # 다음 날은 자정을 막 넘긴 경우뿐
    assert clock.offset() == timedelta(days=(date(2027, 1, 18) - real.date()).days)
    # 시·분·초는 실제대로 흐른다(옮긴 폭은 하루 단위)
    assert abs((shifted - clock.offset()) - real) < timedelta(seconds=5)


def test_set_today_none_restores():
    clock.set_today(date(2027, 1, 18))
    clock.set_today(None)
    assert clock.offset() == timedelta(0)


def test_epoch_seconds_not_shifted():
    before = clock.epoch_seconds()
    clock.set_today(date(2030, 6, 1))
    assert abs(clock.epoch_seconds() - before) < 5  # 연동 서명의 시각은 옮기지 않는다


def test_freeze_wins_over_set_today():
    clock.set_today(date(2027, 1, 18))
    at = datetime(2026, 12, 1, 9, 0, 0)
    with clock.freeze(at):
        assert clock.now() == at
        assert clock.epoch_seconds() == int(at.replace(tzinfo=clock.KST).timestamp())
    assert clock.today() >= date(2027, 1, 18)
