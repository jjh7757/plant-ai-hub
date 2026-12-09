"""MES 테스트 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마를 만들고 seed 전부를 넣은 앱. 테스트마다 새로 만든다.
  seed는 세션에 한 번만 돌리고 그 결과를 sqlite `serialize`/`deserialize`로 테스트마다 복사한다(ERP 견본과 같다).
- `client`: 로그인하지 않은 `TestClient`.
- `db`: 테스트 안에서 DB를 직접 읽고 쓰는 세션 블록 공장(`with db() as s:`).

# TODO(다음 단계: 로그인): 로그인이 생기면 ERP `tests/conftest.py`처럼 아래를 더한다.
#   - `admin`: mesadmin으로 로그인한 클라이언트(CSRF 헤더 포함)
#   - `make_user(user_id, groups=[...], ...)`: 작업자 + 사용자 + 그룹 구성원
#   - `login_as(user_id, password)`: 그 사용자로 로그인한 새 클라이언트
#   - POP용: 등록된 단말 + 작업자 로그인 클라이언트
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes
from plant_common.db import Database
from plant_common.integration import client as ifclient

from mes.config import Settings
from mes.db import Base
from mes.main import create_app
from mes.seed import run_all

ADMIN_PASSWORD = "Mes!Admin2026"


def _settings() -> Settings:
    return Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key",
                    admin_password=ADMIN_PASSWORD, secure_cookie=False, attach_dir="", mail_log="")


_TEMPLATE: bytes | None = None  # 스키마 + seed 전부를 넣은 DB의 사본(테스트 세션에 한 번 만든다)


def _raw(database: Database):
    return database.engine.raw_connection().driver_connection


@pytest.fixture()
def app(tmp_path):
    """테스트마다 새 메모리 DB. 테스트끼리 DB를 나누지 않는다."""
    global _TEMPLATE
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach")
    database = Database("sqlite://")
    application = create_app(settings, database)
    if _TEMPLATE is None:
        Base.metadata.create_all(database.engine)
        with database.session() as s:
            run_all(s)
        _TEMPLATE = _raw(database).serialize()
    else:
        raw = _raw(database)
        raw.deserialize(_TEMPLATE)
        raw.execute("PRAGMA foreign_keys=ON")
    codes.invalidate()
    yield application
    ifclient.set_transport(None)
    clock.set_frozen(None)
    database.dispose()


@pytest.fixture()
def db(app):
    return app.state.system.database.session


@pytest.fixture()
def client(app):
    return TestClient(app)
