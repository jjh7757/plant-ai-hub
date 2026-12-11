"""시연 seed 테스트 공통 픽스처 (시연 1이 만들고 2·3이 쓴다).

시연 seed는 오래 걸리므로 **세션에 한 번만** 돌린다: 기준 seed까지 넣은 DB에 `erp.demo.run_all`을 돌려 그 결과를 `serialize`로 보관한다.
테스트 모듈마다 `demo_app`(모듈 범위)이 그 사본을 새 DB에 올려 쓴다. 테스트는 이 DB를 **읽기만** 한다(고치려면 `db`로 따로 만들어 쓴다).

```python
def test_x(demo_app, demo_login):
    c = demo_login("150012")                  # 김도윤으로 로그인한 TestClient
    r = c.post("/api/v1/pj/FrmWPJProject/query", json={"cond": {"pjt_no": "HRS-260302-001"}})
with demo_db() as s: ...                      # DB를 직접 읽기
```
"""

from __future__ import annotations

import tempfile

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes
from plant_common.db import Database
from plant_common.integration import client as ifclient
from plant_common.mail import LogMailer, set_mailer

from erp import demo
from erp.db import Base
from erp.main import create_app
from erp.modules.hr.seed.s400_people import DEMO_PASSWORD
from erp.modules.sy import appr
from erp.seed import run_all

from ..conftest import _raw, _settings, do_login

_TEMPLATE: bytes | None = None
# 시연 seed가 올린 첨부 파일(수입검사의 자재성적서 등)의 폴더. 틀 DB(메모리)에는 파일 기록만 있고 내용은 여기에 있어서, 시험 앱도 같은 폴더를 쓴다
_ATTACH_DIR = tempfile.mkdtemp(prefix="erp_demo_attach_")


def _build_template() -> bytes:
    settings = _settings()
    settings.attach_dir = _ATTACH_DIR
    database = Database("sqlite://")
    create_app(settings, database)
    set_mailer(LogMailer())
    Base.metadata.create_all(database.engine)
    with database.session() as s:
        run_all(s)
    with database.session() as s:
        demo.run_all(s)
    raw = _raw(database).serialize()
    clock.set_frozen(None)
    database.dispose()
    return raw


@pytest.fixture(scope="session")
def demo_template() -> bytes:
    global _TEMPLATE
    if _TEMPLATE is None:
        _TEMPLATE = _build_template()
    return _TEMPLATE


@pytest.fixture(scope="module")
def demo_app(demo_template, tmp_path_factory):
    settings = _settings()
    settings.attach_dir = _ATTACH_DIR
    database = Database("sqlite://")
    application = create_app(settings, database)
    set_mailer(LogMailer())
    raw = _raw(database)
    raw.deserialize(demo_template)
    raw.execute("PRAGMA foreign_keys=ON")
    codes.invalidate()
    appr.set_gw_client(appr.FakeGw())
    yield application
    appr.set_gw_client(None)
    ifclient.set_transport(None)
    clock.set_frozen(None)
    database.dispose()


@pytest.fixture(scope="module")
def demo_db(demo_app):
    return demo_app.state.system.database.session


@pytest.fixture(scope="module")
def demo_login(demo_app):
    """`demo_login("150012")` → 그 사번으로 로그인한 `TestClient`(시연 계정 비밀번호)."""
    def _login(user_id: str, password: str = DEMO_PASSWORD) -> TestClient:
        c = TestClient(demo_app)
        do_login(c, user_id, password)
        return c

    return _login
