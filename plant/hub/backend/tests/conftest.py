"""허브 시험 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마 + seed. seed는 한 번만 돌리고 sqlite `serialize`로 시험마다 복사한다(ERP 시험과 같은 방식).
- `client`·`db`: 로그인하지 않은 TestClient, 세션 블록 공장(`with db() as s:`).
- `make_user(emp_no, groups=[...])`: 사원 동기화본 + 사용자 + 그룹. 비밀번호는 `PASSWORD`.
- `login(user_id, password)`: 로그인한 새 TestClient(2단계 인증번호는 기록 메일에서 읽는다, CSRF 헤더 붙임).
- 네 시스템과 에이전트 쪽은 httpx MockTransport로 가짜를 끼운다(`plant_common.integration.client.set_transport`,
  `hub.modules.ag.services.set_agent_transport`).
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes
from plant_common.codes import code
from plant_common.db import Database
from plant_common.integration import client as ifclient
from plant_common.mail import LogMailer, mailer, set_mailer
from plant_common.security import hash_password

from hub.config import Settings
from hub.db import Base
from hub.main import create_app
from hub.modules.ag import services as agsvc
from hub.modules.lg import config as lg_config
from hub.modules.lg import gateway as lg_gateway
from hub.seed import run_all

PASSWORD = "Test!pass1"
ADMIN_PASSWORD = "Hub!Admin2026"


def _settings() -> Settings:
    return Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key",
                    admin_password=ADMIN_PASSWORD, secure_cookie=False, mail_log="")


_TEMPLATE: bytes | None = None


def _raw(database: Database):
    return database.engine.raw_connection().driver_connection


@pytest.fixture()
def app():
    global _TEMPLATE
    database = Database("sqlite://")
    application = create_app(_settings(), database)
    set_mailer(LogMailer())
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
    agsvc.set_agent_transport(None)
    lg_gateway.set_provider(None)
    lg_gateway.set_local_provider(None)
    lg_config.set_override(None)
    clock.set_frozen(None)
    database.dispose()


@pytest.fixture()
def db(app):
    return app.state.system.database.session


@pytest.fixture()
def client(app):
    return TestClient(app)


def last_mail_code() -> str:
    body = mailer().sent[-1].body
    return re.search(r"(\d{6})", body).group(1)


def do_login(c: TestClient, user_id: str, password: str) -> dict:
    r = c.post("/api/v1/auth/login", json={"user_id": user_id, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    if data["next"] == "mfa":
        r = c.post("/api/v1/auth/mfa", json={"code": last_mail_code()})
        assert r.status_code == 200, r.text
        data = r.json()
    if data.get("csrf_token"):
        c.headers["X-CSRF-Token"] = data["csrf_token"]
    return data


@pytest.fixture()
def make_user(app):
    from hub.modules.sy.models import SyEmp, SyUser
    from hub.modules.sy.services import add_member

    def _make(emp_no: str, groups=("EMP",), *, name: str | None = None, email: str | None = None, ext: bool = False,
              password: str | None = PASSWORD, status: str = "재직") -> int:
        with app.state.system.database.session() as s:
            s.add(SyEmp(emp_no=emp_no, emp_name=name or f"사원{emp_no}",
                        email=email if email is not None else f"{emp_no}@example.invalid",
                        emp_kind=code("2001", "외부사원" if ext else "내부사원", session=s),
                        work_status=code("2003", status, session=s)))
            s.flush()
            u = SyUser(user_id=emp_no, emp_no=emp_no, login_status=code("1001", "사용", session=s), fail_count=0,
                       pw_hash=hash_password(password) if password else None)
            s.add(u)
            s.flush()
            for g in groups:
                add_member(s, u.user_seq, g, auto=g in ("EMP", "EXT"))
            return u.user_seq

    return _make


@pytest.fixture()
def login(app):
    def _login(user_id: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app)
        do_login(c, user_id, password)
        return c

    return _login


@pytest.fixture()
def admin(login):
    return login("hubadmin", ADMIN_PASSWORD)
