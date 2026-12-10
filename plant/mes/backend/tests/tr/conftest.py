"""06 추적(`tr`) 시험의 픽스처. 시각은 2027-01-19 10:00으로 고정한다(`helpers.NOW`)."""

from __future__ import annotations

import pytest

from plant_common import clock

from .helpers import NOW


@pytest.fixture(autouse=True)
def frozen():
    clock.set_frozen(NOW)
