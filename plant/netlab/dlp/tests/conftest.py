"""시험 공통: 저장소에 올린 policy.toml·registry.toml·approvals.toml 을 그대로 쓴다(실제 설정으로 시험한다)."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

DLP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DLP))

import fixtures  # noqa: E402
from dlpgate.config import Config, load_approvals, load_policy, load_registry  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 14, 10, 21, 5, tzinfo=KST)


@pytest.fixture(scope="session")
def cfg() -> Config:
    return Config(load_policy(DLP / "policy.toml"), load_registry(DLP / "registry.toml"), load_approvals(DLP / "approvals.toml"))


def make_rrn(birth6: str, gender: int, serial: str) -> str:
    """검증 숫자가 맞는 주민등록번호(시험용으로 만든 값이며 실제 사람의 번호가 아니다)."""
    digits = [int(c) for c in birth6 + str(gender) + serial]
    check = (11 - sum(d * w for d, w in zip(digits, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5))) % 11) % 10
    return f"{birth6}-{gender}{serial}{check}"
