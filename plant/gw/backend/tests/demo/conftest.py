"""시연 seed 시험 공통. 상위 `tests/conftest.py`의 바탕 DB(시연 결재 문서가 없는 DB)와 섞이지 않게 **이 폴더 전용 DB**를 따로 만든다.

- 시연 결재 문서까지 넣은 DB(`run_all(s)`)를 세션에 한 번만 만들어 사본으로 두고, 테스트마다 새 메모리 DB에 복사한다(바탕 DB와 같은 방식).
- 첨부 폴더도 이 폴더 전용 임시 폴더다(seed가 ERP 사본 파일을 거기에 저장한다).
- 시각은 시연 기준일 D(2026-12-18 09:00)로 맞춰 읽는다(`D_DAY`). 시험이 시계를 고정하지 않으면 실제 시계로 돈다.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes, mail
from plant_common.db import Database
from plant_common.integration import client as ifclient

from gw.config import Settings
from gw.db import Base
from gw.main import create_app
from gw.modules.ap import registration as ap_registration
from gw.modules.ex import registration as ex_registration
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from gw.seed import run_all
from tests.conftest import ADMIN_PASSWORD, _raw, do_login

D_DAY = datetime(2026, 12, 18, 9, 0)  # 시연 사례 D

_TEMPLATE: dict = {}


def _settings(attach_dir: str) -> Settings:
    return Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key", admin_password=ADMIN_PASSWORD,
                    secure_cookie=False, attach_dir=attach_dir, mail_log="")


@pytest.fixture(scope="session")
def _demo_template(tmp_path_factory):
    """스키마 + seed 전부(시연 결재 문서 포함)를 넣은 DB의 사본과 첨부 폴더. 세션에 한 번."""
    attach = str(tmp_path_factory.mktemp("attach-demo"))
    database = Database("sqlite://")
    create_app(_settings(attach), database)
    Base.metadata.create_all(database.engine)
    with database.session() as s:
        run_all(s)  # demo_docs=True(기본)
    clock.set_frozen(None)
    _TEMPLATE["db"], _TEMPLATE["attach"] = _raw(database).serialize(), attach
    database.dispose()
    return _TEMPLATE


@pytest.fixture()
def demo_app(_demo_template):
    database = Database("sqlite://")
    application = create_app(_settings(_demo_template["attach"]), database)
    raw = _raw(database)
    raw.deserialize(_demo_template["db"])
    raw.execute("PRAGMA foreign_keys=ON")
    codes.invalidate()
    mail.set_mailer(mail.LogMailer())
    ap_registration.install()  # 다른 폴더의 시험이 비워 둔 등록을 다시 건다
    ex_registration.install()
    yield application
    ifclient.set_transport(None)
    clock.set_frozen(None)
    mail.set_mailer(mail.LogMailer())
    database.dispose()


@pytest.fixture()
def demo_db(demo_app):
    return demo_app.state.system.database.session


@pytest.fixture()
def demo_login(demo_app):
    def _login(emp_no: str) -> TestClient:
        c = TestClient(demo_app)
        do_login(c, emp_no, DEMO_PASSWORD)
        return c

    return _login
