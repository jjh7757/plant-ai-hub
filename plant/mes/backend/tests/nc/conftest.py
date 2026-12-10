"""05 부적합 시험 공통: 시연 기준일(2027-01-18 09:00)로 시계를 고정하는 픽스처 `d0118`(검사 시험과 같다)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock


@pytest.fixture()
def d0118(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)
