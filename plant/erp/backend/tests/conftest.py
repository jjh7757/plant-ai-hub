"""ERP 테스트 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마를 만들고 seed 전부를 넣은 앱. 테스트마다 새로 만든다.
- `client`: 로그인하지 않은 `TestClient`.
- `admin`: admin으로 로그인한 클라이언트(2단계 인증번호는 기록 메일에서 읽는다). CSRF 헤더가 붙어 있다.
- `make_user(user_id, groups=[...], ...)`: 사원 + 사용자 + 그룹 구성원을 만든다.
- `login_as(user_id, password)`: 그 사용자로 로그인한 새 클라이언트.
- `db`: 테스트 안에서 DB를 직접 읽고 쓰는 세션 블록 공장(`with db() as s:`).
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

from erp.config import Settings
from erp.db import Base
from erp.main import create_app
from erp.modules.sy import appr
from erp.seed import run_all

from . import testmodels  # noqa: F401  시험용 원천 문서 테이블(결재 연동)

PASSWORD = "Test!pass1"
ADMIN_PASSWORD = "Admin!2026"


def _settings() -> Settings:
    return Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key",
                    admin_password=ADMIN_PASSWORD, gw_mode="fake", secure_cookie=False,
                    attach_dir="", mail_log="")


_TEMPLATE: bytes | None = None  # 스키마 + seed 전부를 넣은 DB의 사본(테스트 세션에 한 번 만든다)


def _raw(database: Database):
    return database.engine.raw_connection().driver_connection


@pytest.fixture()
def app(tmp_path):
    """테스트마다 새 메모리 DB. seed(시연 사용자 20명의 Argon2 해시 포함)는 세션에 한 번만 돌리고
    그 결과를 sqlite `serialize`/`deserialize`로 테스트마다 복사한다. 테스트끼리 DB를 나누지 않는다."""
    global _TEMPLATE
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach")
    database = Database("sqlite://")
    application = create_app(settings, database)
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
    appr.set_gw_client(appr.FakeGw())
    yield application
    appr.set_gw_client(None)
    ifclient.set_transport(None)
    clock.set_frozen(None)
    database.dispose()


@pytest.fixture()
def db(app):
    return app.state.system.database.session


@pytest.fixture()
def client(app):
    return TestClient(app)


def last_mfa_code() -> str:
    body = mailer().sent[-1].body
    return re.search(r"(\d{6})", body).group(1)


def do_login(c: TestClient, user_id: str, password: str) -> dict:
    r = c.post("/api/v1/auth/login", json={"user_id": user_id, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    if data["next"] == "mfa":
        r = c.post("/api/v1/auth/mfa", json={"code": last_mfa_code()})
        assert r.status_code == 200, r.text
        data = r.json()
    if data.get("csrf_token"):
        c.headers["X-CSRF-Token"] = data["csrf_token"]
    return data


@pytest.fixture()
def admin(app):
    c = TestClient(app)
    do_login(c, "admin", ADMIN_PASSWORD)
    return c


@pytest.fixture()
def make_user(app):
    from erp.modules.hr.models import HrEmp
    from erp.modules.sy.models import SyUser, SyUserGroup, SyUserGroupMember

    def _make(user_id: str, groups: list[str] = (), *, ext: bool = False, temp: bool = False,
              password: str = PASSWORD, email: str | None = None) -> int:
        with app.state.system.database.session() as s:
            emp = HrEmp(emp_no=f"E{user_id}"[:20], emp_name=f"{user_id}님", email=email or f"{user_id}@example.invalid",
                        emp_kind=code("2001", "외부사원" if ext else "내부사원"),
                        work_status=code("2003", "재직"))
            s.add(emp)
            s.flush()
            u = SyUser(user_id=user_id, emp_seq=emp.emp_seq, user_kind=code("2001", "외부사원" if ext else "내부사원"),
                       pw_hash=hash_password(password), pw_type=code("1002", "임시암호" if temp else "인증암호"),
                       pw_changed_at=clock.now(), login_status=code("1001", "영구사용"),
                       login_type=code("1003", "비밀번호"), email=email or f"{user_id}@example.invalid", fail_count=0)
            s.add(u)
            s.flush()
            for g in groups:
                gs = s.query(SyUserGroup).filter_by(group_name=g).one()
                s.add(SyUserGroupMember(group_seq=gs.group_seq, user_seq=u.user_seq))
            return u.user_seq

    return _make


@pytest.fixture()
def login_as(app):
    def _login(user_id: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app)
        do_login(c, user_id, password)
        return c

    return _login
