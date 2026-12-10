"""PMS 테스트 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마를 만들고 seed 전부를 넣은 앱. seed는 세션에 한 번만 돌려 그 결과를 테스트마다 복사한다.
- `client`: 로그인하지 않은 `TestClient`.
- `admin`: `pmsadmin`으로 로그인한 클라이언트. SYSADMIN은 2단계 인증 대상이라 기록된 메일에서 인증번호를 읽는다. CSRF 헤더가 붙어 있다.
- `make_user(login_id, groups=[그룹코드…], *, kind="내부"|"협력업체", temp=False, dept_seq=None, duty=None, email=None)` → `user_seq`.
  사번 = 사용자ID, 비밀번호 `PASSWORD`("Test!pass1"), 계정 `사용`. 그룹코드는 `SYSADMIN`·`EXEC`·`PMO`·`PM`·`GENERAL`·`PARTNER`·`AUDIT`.
  `temp=True`면 비밀번호유형 `임시`. `dept_seq`를 주면 소속 이력(`sy_user_hist`)도 만든다. `duty`는 직책 이름(1004, 없으면 만든다).
- `make_dept(dept_cd, name=None)` → `dept_seq` (사업부 `T1`은 없으면 만든다).
- `login_as(login_id, password=PASSWORD)`: 그 사용자로 로그인한 새 클라이언트(2단계 인증 대상이면 인증번호까지 처리).
- `db`: 테스트 안에서 DB를 직접 읽고 쓰는 세션 블록 공장(`with db() as s:`).

시각 고정은 `with clock.freeze(datetime(...))`(세션 만료에 걸리지 않게 짧게). 연동 상대는 `plant_common.integration.client.set_transport(httpx.MockTransport(fn))`.
테스트는 시연 seed가 들어 있다고 전제하고 자기가 만든 행만 걸러 본다. 시험용 코드는 시연과 겹치지 않게 짓는다(`TST…`, 사용자ID는 영문 소문자).
"""

from __future__ import annotations

import os
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes
from plant_common.codes import code
from plant_common.db import Database
from plant_common.integration import client as ifclient
from plant_common.mail import LogMailer, mailer, set_mailer
from plant_common.security import hash_password

from pms.config import Settings
from pms.db import Base
from pms.main import create_app
from pms.seed import run_all

from . import testscreens  # noqa: F401  시험용 PmsScreen(화면 등록은 앱을 만들기 전에 끝나야 한다)

os.environ["PMS_DEMO_SHIFT_DAYS"] = "0"  # 시연 seed의 날짜를 시나리오 그대로(D = 2027-01-18)로 둔다. seed를 돌리기 전에 들어가야 한다(pms/demo.py)
PASSWORD = "Test!pass1"
_HASHES: dict[str, str] = {}


def _hashed(password: str) -> str:
    """같은 비밀번호의 Argon2 해시는 한 번만 만든다(테스트 시간을 줄인다. 해시마다 소금이 달라야 하는 시험은 직접 만든다)."""
    if password not in _HASHES:
        _HASHES[password] = hash_password(password)
    return _HASHES[password]

ADMIN_PASSWORD = "Admin!2026"
LOGIN_URL = "/api/v1/pms/auth/login"
MFA_URL = "/api/v1/pms/auth/mfa"


def _settings() -> Settings:
    return Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key",
                    admin_password=ADMIN_PASSWORD, secure_cookie=False, mail_log="")


_TEMPLATE: bytes | None = None  # 스키마 + seed 전부를 넣은 DB의 사본(테스트 세션에 한 번 만든다)


def _raw(database: Database):
    return database.engine.raw_connection().driver_connection


@pytest.fixture()
def app():
    global _TEMPLATE
    settings = _settings()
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


def last_mfa_code() -> str:
    body = mailer().sent[-1].body
    return re.search(r"(\d{6})", body).group(1)


def do_login(c: TestClient, login_id: str, password: str) -> dict:
    r = c.post(LOGIN_URL, json={"user_id": login_id, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    if data["next"] == "mfa":
        r = c.post(MFA_URL, json={"code": last_mfa_code()})
        assert r.status_code == 200, r.text
        data = r.json()
    if data.get("csrf_token"):
        c.headers["X-CSRF-Token"] = data["csrf_token"]
    return data


@pytest.fixture()
def admin(app):
    c = TestClient(app)
    do_login(c, "pmsadmin", ADMIN_PASSWORD)
    return c


@pytest.fixture()
def make_dept(app):
    from pms.modules.sy.models import SyBizUnit, SyDept
    from sqlalchemy import select

    def _make(dept_cd: str, name: str | None = None) -> int:
        with app.state.system.database.session() as s:
            bu = s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == "T1")).first()
            if bu is None:
                bu = SyBizUnit(biz_unit_cd="T1", biz_unit_name="시험사업부", use_yn=True, sort_no=1)
                s.add(bu)
                s.flush()
            d = SyDept(dept_cd=dept_cd, dept_name=name or f"{dept_cd} 부서", biz_unit_seq=bu.biz_unit_seq, use_yn=True)
            s.add(d)
            s.flush()
            return d.dept_seq

    return _make


@pytest.fixture()
def make_user(app):
    from pms.modules.sy.models import SyCode, SyRoleGroup, SyRoleGroupMember, SyUser, SyUserHist
    from sqlalchemy import select

    def _make(login_id: str, groups: list[str] = (), *, kind: str = "내부", temp: bool = False, dept_seq: int | None = None,
              duty: str | None = None, email: str | None = None, name: str | None = None,
              password: str = PASSWORD) -> int:
        partner = kind == "협력업체"
        with app.state.system.database.session() as s:
            duty_cd = None
            if duty:
                found = s.scalars(select(SyCode).where(SyCode.major_cd == "1004", SyCode.code_name == duty)).first()
                if found is None:
                    n = len(s.scalars(select(SyCode).where(SyCode.major_cd == "1004")).all()) + 1
                    found = SyCode(code_cd=f"1004{n:03d}", major_cd="1004", code_name=duty, sort_no=n, use_yn=True)
                    s.add(found)
                    s.flush()
                    codes.invalidate()
                duty_cd = found.code_cd
            u = SyUser(login_id=login_id, emp_no=login_id, user_name=name or f"{login_id}님", dept_seq=dept_seq,
                       email=email if email is not None else f"{login_id}@example.invalid", duty_cd=duty_cd,
                       emp_status_cd=code("1001", "재직", session=s),
                       emp_type_cd=code("1002", "소속외근로자" if partner else "정규직", session=s),
                       user_kind_cd=code("1005", "협력업체" if partner else "내부", session=s),
                       partner_name="시험비파괴검사(주)" if partner else None,
                       acct_status_cd=code("1006", "사용", session=s), pw_hash=_hashed(password),
                       pw_type_cd=code("1007", "임시" if temp else "정상", session=s), pw_changed_at=clock.now(),
                       fail_count=0, mfa_tries=0, role_review_yn=False, is_deleted=False)
            s.add(u)
            s.flush()
            if dept_seq is not None:
                s.add(SyUserHist(user_seq=u.user_seq, valid_from=date(2020, 1, 1), valid_to=date(9999, 12, 31),
                                 dept_seq=dept_seq, duty_cd=duty_cd, emp_status_cd=u.emp_status_cd,
                                 emp_type_cd=u.emp_type_cd, cause="최초"))
            for g in groups:
                gs = s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == g)).one()
                s.add(SyRoleGroupMember(group_seq=gs.group_seq, user_seq=u.user_seq, auto_yn=False))
            return u.user_seq

    return _make


@pytest.fixture()
def login_as(app):
    def _login(login_id: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app)
        do_login(c, login_id, password)
        return c

    return _login
