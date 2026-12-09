"""MES 테스트 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마를 만들고 seed 전부를 넣은 앱. 테스트마다 새로 만든다.
  seed는 세션에 한 번만 돌리고 그 결과를 sqlite `serialize`/`deserialize`로 테스트마다 복사한다(ERP 견본과 같다).
- `client`: 로그인하지 않은 `TestClient`.
- `db`: 테스트 안에서 DB를 직접 읽고 쓰는 세션 블록 공장(`with db() as s:`).
- `admin`: `mesadmin`(설치 관리자, `is_super`)으로 로그인한 클라이언트. CSRF 헤더가 붙어 있다.
- `make_plant(cd="TP1", *, name=None, abbr=None, pop=True) -> plant_seq`: 시험용 공장(없으면 만들고 있으면 찾음).
- `make_worker(emp_no, *, plant="TP1", ext=False, groups=(), pop=False, work_status="재직", employ_type=None,
  job=None, contract_from=None, contract_to=None, name=None, email=None) -> worker_seq`: 작업자(`md_worker`) + 그룹 구성원.
- `make_user(user_id, groups=(), *, ext=False, temp=False, password=PASSWORD, plant="TP1", emp_no=None,
  status="영구사용", work_status="재직", use_from=None, use_to=None) -> SimpleNamespace(user_seq, worker_seq, user_id)`:
  작업자 + 관리 화면 계정(`sy_user`) + 그룹 구성원. 사번 기본값은 `T{user_id}`.
- `login_as(user_id, password=PASSWORD) -> TestClient`: 그 사용자로 로그인한 새 클라이언트(CSRF 헤더 포함).

시험용 공장·사번은 시연 코드(`P1`~`P3`, 시연 사번)와 겹치지 않게 `TP1`·`T…`로 짓는다. 나중에 md seed가 `P1`을 넣어도
깨지지 않는다. `plant="P1"`을 주면 seed의 `P1`을 찾아 쓰고, 없으면 시험용으로 만든다.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock, codes
from plant_common.codes import code
from plant_common.db import Database
from plant_common.integration import client as ifclient
from plant_common.security import hash_password

from mes.config import Settings
from mes.db import Base
from mes.main import create_app
from mes.seed import run_all

ADMIN_ID = "mesadmin"
ADMIN_PASSWORD = "Mes!Admin2026"
PASSWORD = "Test!pass1"
TEST_PLANT = "TP1"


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


def do_login(c: TestClient, user_id: str, password: str) -> dict:
    r = c.post("/api/v1/mes/auth/login", json={"user_id": user_id, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    if data.get("csrf_token"):
        c.headers["X-CSRF-Token"] = data["csrf_token"]
    return data


@pytest.fixture()
def admin(app):
    c = TestClient(app)
    do_login(c, ADMIN_ID, ADMIN_PASSWORD)
    return c


def _ensure_plant(s, cd: str, *, name: str | None = None, abbr: str | None = None, pop: bool = True) -> int:
    from mes.modules.md.models import MdPlant

    p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == cd)).first()
    if p is None:
        p = MdPlant(biz_unit_cd=cd, plant_name=name or f"시험공장 {cd}", use_yn=True, plant_abbr=abbr or cd[:5],
                    pop_use_yn=pop)
        s.add(p)
        s.flush()
    return p.plant_seq


@pytest.fixture()
def make_plant(app):
    def _make(cd: str = TEST_PLANT, *, name: str | None = None, abbr: str | None = None, pop: bool = True) -> int:
        with app.state.system.database.session() as s:
            return _ensure_plant(s, cd, name=name, abbr=abbr, pop=pop)

    return _make


def _add_worker(s, emp_no: str, *, plant: str | None, ext: bool, groups, pop: bool, work_status: str,
                employ_type: str | None, job: str | None, contract_from, contract_to, name: str | None,
                email: str | None) -> int:
    from mes.modules.md.models import MdWorker
    from mes.modules.sy.models import SyUserGroup, SyUserGroupMember

    plant_seq = _ensure_plant(s, plant) if plant else None
    w = MdWorker(emp_no=emp_no, worker_name=name or f"{emp_no}님", plant_seq=plant_seq, dept_cd="T900",
                 work_dept_cd="T900", job=code("2006", job) if job else None,
                 employ_type=code("2002", employ_type or ("소속외근로자" if ext else "정규직")),
                 emp_kind=code("2001", "외부사원" if ext else "내부사원"), work_status=code("2003", work_status),
                 contract_from=contract_from, contract_to=contract_to, email=email, pop_yn=pop)
    s.add(w)
    s.flush()
    for g in groups:
        gs = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == g)).one()
        s.add(SyUserGroupMember(group_seq=gs.group_seq, worker_seq=w.worker_seq))
    s.flush()
    return w.worker_seq


@pytest.fixture()
def make_worker(app):
    def _make(emp_no: str, *, plant: str | None = TEST_PLANT, ext: bool = False, groups=(), pop: bool = False,
              work_status: str = "재직", employ_type: str | None = None, job: str | None = None,
              contract_from=None, contract_to=None, name: str | None = None, email: str | None = None) -> int:
        with app.state.system.database.session() as s:
            return _add_worker(s, emp_no, plant=plant, ext=ext, groups=groups, pop=pop, work_status=work_status,
                               employ_type=employ_type, job=job, contract_from=contract_from, contract_to=contract_to,
                               name=name, email=email)

    return _make


@pytest.fixture()
def make_user(app):
    from mes.modules.sy.models import SyUser

    def _make(user_id: str, groups=(), *, ext: bool = False, temp: bool = False, password: str = PASSWORD,
              plant: str | None = TEST_PLANT, emp_no: str | None = None, status: str = "영구사용",
              work_status: str = "재직", use_from=None, use_to=None) -> SimpleNamespace:
        with app.state.system.database.session() as s:
            wseq = _add_worker(s, emp_no or f"T{user_id}"[:20], plant=plant, ext=ext, groups=groups, pop=False,
                               work_status=work_status, employ_type=None, job=None, contract_from=None,
                               contract_to=None, name=None, email=None)
            u = SyUser(user_id=user_id, worker_seq=wseq, user_status=code("1501", status),
                       pw_hash=hash_password(password), pw_type=code("1535", "임시" if temp else "인증"),
                       pw_changed_at=clock.now(), use_from=use_from, use_to=use_to, fail_count=0)
            s.add(u)
            s.flush()
            return SimpleNamespace(user_seq=u.user_seq, worker_seq=wseq, user_id=user_id)

    return _make


@pytest.fixture()
def login_as(app):
    def _login(user_id: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app)
        do_login(c, user_id, password)
        return c

    return _login
