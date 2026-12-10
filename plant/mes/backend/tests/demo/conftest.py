"""시연 거래 자료 시험의 바탕: `run_all(s, demo=True)`로 만든 DB를 세션에 한 번만 만든다(읽기 전용으로 쓴다).

기존 `tests/conftest.py`의 `app`(시연 자료 없는 바탕 DB)은 건드리지 않고, 설정(`_settings`)만 가져다 쓴다.
"""

from __future__ import annotations

import pytest

from plant_common import clock, codes
from plant_common.db import Database

from mes.db import Base
from mes.main import create_app
from mes.seed import run_all

from ..conftest import _settings


@pytest.fixture(scope="session")
def demo_db(tmp_path_factory):
    settings = _settings()
    settings.attach_dir = str(tmp_path_factory.mktemp("demo_attach"))
    database = Database("sqlite://")
    create_app(settings, database)
    Base.metadata.create_all(database.engine)
    with database.session() as s:
        run_all(s, demo=True)
    codes.invalidate()
    clock.set_frozen(None)
    yield database.session
    database.dispose()


@pytest.fixture()
def demo(demo_db):
    """`with demo() as s:` — 시연 자료가 든 DB의 세션."""
    codes.invalidate()
    return demo_db
