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


def _fake_real(monkeypatch, at: datetime):
    monkeypatch.setattr(clock, "_real_ms", lambda: at)


def test_demo_today_with_base_date_is_fixed_offset(monkeypatch):
    _fake_real(monkeypatch, datetime(2026, 12, 16, 22, 42, 5))
    clock.set_demo_today("2027-01-19@2026-12-16")
    assert clock.today() == date(2027, 1, 19)
    _fake_real(monkeypatch, datetime(2026, 12, 18, 7, 30, 0))  # 이틀 뒤(다시 띄운 것처럼 다시 set해도)
    assert clock.today() == date(2027, 1, 21)
    assert clock.now().time().isoformat() == "07:30:00"
    clock.set_demo_today("2027-01-19@2026-12-16")
    assert clock.today() == date(2027, 1, 21)
    assert clock.offset() == timedelta(days=34)


def test_demo_today_plain_form_matches_set_today(monkeypatch):
    _fake_real(monkeypatch, datetime(2026, 12, 18, 9, 0, 0))
    clock.set_demo_today("2027-01-19")
    assert clock.today() == date(2027, 1, 19)
    _fake_real(monkeypatch, datetime(2026, 12, 19, 9, 0, 0))
    assert clock.today() == date(2027, 1, 20)


def test_demo_today_blank_does_nothing():
    clock.set_demo_today(None)
    clock.set_demo_today("  ")
    assert clock.offset() == timedelta(0)


@pytest.mark.parametrize("bad", ["abc", "2027-13-01", "2027-01-19@", "2027-01-19@x", "@2026-12-16", "2027-01-19@2026-12-16@1"])
def test_demo_today_bad_form_raises(bad):
    with pytest.raises(ValueError):
        clock.set_demo_today(bad)
    assert clock.offset() == timedelta(0)


def test_demo_offset_helper():
    assert clock.demo_offset("2027-01-19@2026-12-16", date(2030, 1, 1)) == timedelta(days=34)
    assert clock.demo_offset("2027-01-19", date(2027, 1, 18)) == timedelta(days=1)


def test_to_real_and_from_real_use_fixed_offset(monkeypatch):
    """보여 주기용: 옮긴 날짜·시각에서 폭을 빼면 실제 날짜·시각. 형(date·datetime)은 그대로다."""
    _fake_real(monkeypatch, datetime(2026, 12, 17, 15, 38, 0))
    clock.set_demo_today("2027-01-19@2026-12-16")
    assert clock.to_real(datetime(2027, 1, 20, 15, 38, 12)) == datetime(2026, 12, 17, 15, 38, 12)
    assert clock.to_real(date(2027, 1, 19)) == date(2026, 12, 16)
    assert type(clock.to_real(date(2027, 1, 19))) is date
    assert clock.from_real(date(2026, 12, 16)) == date(2027, 1, 19)
    assert clock.from_real(clock.to_real(datetime(2027, 1, 20, 7, 30))) == datetime(2027, 1, 20, 7, 30)
    assert clock.to_real(clock.now()).date() == date(2026, 12, 17)
    assert clock.to_real(None) is None and clock.from_real(None) is None


def test_to_real_with_set_today_form(monkeypatch):
    _fake_real(monkeypatch, datetime(2026, 12, 18, 9, 0, 0))
    clock.set_today(date(2027, 1, 19))
    assert clock.to_real(clock.today()) == date(2026, 12, 18)
    assert clock.to_real(datetime(2027, 1, 19, 7, 30)) == datetime(2026, 12, 18, 7, 30)


def test_real_text_shifts_dates_in_text(monkeypatch):
    _fake_real(monkeypatch, datetime(2026, 12, 17, 9, 0, 0))
    clock.set_demo_today("2027-01-19@2026-12-16")
    assert clock.real_text("2027-01-20T03:10:00 이후 발송 3") == "2026-12-17T03:10:00 이후 발송 3"
    assert clock.real_text("2027-01-01과 2027-02-01") == "2026-11-28과 2026-12-29"
    assert clock.real_text("IF-MES-01, 12027-01-200, 2027-13-45") == "IF-MES-01, 12027-01-200, 2027-13-45"
    v = {"at": "2027-01-19T07:00:00", "n": 3, "rows": ["2027-01-18", None], "ok": True}
    assert clock.real_values(v) == {"at": "2026-12-16T07:00:00", "n": 3, "rows": ["2026-12-15", None], "ok": True}


def test_no_offset_keeps_values():
    clock.set_today(None)
    t = datetime(2027, 1, 20, 15, 38)
    assert clock.to_real(t) == t and clock.from_real(date(2027, 1, 19)) == date(2027, 1, 19)
    assert clock.real_text("2027-01-20 07:30") == "2027-01-20 07:30"
