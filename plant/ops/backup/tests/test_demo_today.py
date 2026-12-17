"""`PLANTBACKUP_DEMO_TODAY`: 날짜 꼴은 그날로, `시연날짜@실제기준일` 꼴은 고정 폭으로 옮긴다."""

from __future__ import annotations

from datetime import datetime, timedelta

from plantbackup import util


class _FakeDT(datetime):
    real: datetime = datetime(2026, 12, 18, 7, 30, 1, tzinfo=util.KST)

    @classmethod
    def now(cls, tz=None):
        return cls.real


def test_기준일_꼴은_실제_날짜가_바뀌어도_같은_폭(monkeypatch):
    monkeypatch.setattr(util, "datetime", _FakeDT)
    monkeypatch.setenv("PLANTBACKUP_DEMO_TODAY", "2027-01-19@2026-12-16")
    assert util.now().date().isoformat() == "2027-01-21"
    assert util.now().strftime("%H:%M:%S") == "07:30:01"
    _FakeDT.real = _FakeDT.real + timedelta(days=1)
    assert util.now().date().isoformat() == "2027-01-22"


def test_날짜_꼴과_빈_값은_그대로(monkeypatch):
    monkeypatch.setattr(util, "datetime", _FakeDT)
    _FakeDT.real = datetime(2026, 12, 18, 7, 30, 1, tzinfo=util.KST)
    monkeypatch.setenv("PLANTBACKUP_DEMO_TODAY", "2027-01-19")
    assert util.now().date().isoformat() == "2027-01-19"
    monkeypatch.setenv("PLANTBACKUP_DEMO_TODAY", "")
    assert util.now().date().isoformat() == "2026-12-18"
