"""그룹웨어 테스트 공통 픽스처.

- `app`: SQLite 메모리 DB에 스키마를 만들고 seed 전부를 넣은 앱. 테스트마다 새로 만든다.
  seed는 세션에 한 번만 돌리고 그 결과를 sqlite `serialize`/`deserialize`로 테스트마다 복사한다(ERP·MES 견본과 같다).
  메일 기록기(`plant_common.mail.LogMailer`)도 테스트마다 새로 만든다.
- `client`: 로그인하지 않은 `TestClient`.
- `db`: 테스트 안에서 DB를 직접 읽고 쓰는 세션 블록 공장(`with db() as s:`).
- `admin`: `gwadmin`(설치 관리자, `is_super`)으로 로그인한 클라이언트. CSRF 헤더가 붙어 있다.
- `make_user(user_id, groups=(), *, name=None, email=None, ext=False, temp=False, password=PASSWORD, status="영구사용",
  work_status="재직", dept="TD1", grade="사원", duty="팀원", unset=False, use_from=None, use_to=None, emp_no=None)
  -> SimpleNamespace(user_seq, emp_seq, emp_no, user_id, email)`: 사원(`og_emp`) + 계정(`sy_user`) + 그룹 구성원.
  `ext`면 외부직원(계정은 만들지 않는다. 계정 없는 사원만 필요할 때). 사번 기본값은 사용자ID, 이메일 기본값은 `{사용자ID}@example.local`.
- `login_as(user_id, password=PASSWORD) -> TestClient`: 그 사용자로 로그인한 새 클라이언트(CSRF 헤더 포함). 2단계 인증이 걸리면
  기록 메일에서 인증번호를 읽어 통과한다. 세션을 열지 못하면 AssertionError.
- `mails()`: 보낸 메일 목록(`Mail(to, subject, body)`). `mfa_code(to)`: 그 주소로 간 마지막 인증번호. `setup_token(to)`: 마지막 설정 링크의 토큰.

시험용 부서·사업단위는 시연 코드와 겹치지 않게 `TD1`·`TB1`이다.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import re
from datetime import date
from types import SimpleNamespace

from plant_common import clock, codes, mail
from plant_common.codes import code
from plant_common.db import Database
from plant_common.integration import client as ifclient
from plant_common.security import hash_password

from gw.config import Settings
from gw.db import Base
from gw.main import create_app
from gw.seed import run_all

from plant_common.db import hooks as _db_hooks


class _NeverInstalled(set):
    """공용 세션 훅(`install_hooks`)은 "이 세션 공장에 이미 달았는가"를 공장의 `id()`로 기억한다.

    테스트는 DB를 테스트마다 새로 만들고 버리므로, 버려진 공장의 `id()`가 새 공장에 다시 쓰이면 훅이 달리지 않은 DB가 가끔 나온다.
    그러면 `created_at`·`updated_at`이 비어 시각을 보는 테스트가 돌릴 때마다 다른 곳에서 깨진다. `Database`는 공장마다 한 번만
    `install_hooks`를 부르므로 테스트에서는 "달았다"는 기억을 쓰지 않게 한다. 공용 쪽 수정은 ERP 세션이 맡았고(`공용-변경-기록.md`의 요청),
    그 수정이 병합되면 이 우회는 아무 일도 하지 않으므로 지워도 된다.
    """

    def __contains__(self, item) -> bool:
        return False


_db_hooks._INSTALLED = _NeverInstalled()

ADMIN_ID = "gwadmin"
ADMIN_PASSWORD = "Gw!Admin2026"
PASSWORD = "Test!pass1"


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
            run_all(s, demo_docs=False)  # 시연 결재 문서는 바탕 DB에 넣지 않는다(기존 시험은 문서가 없는 DB를 전제로 한다)
        _TEMPLATE = _raw(database).serialize()
    else:
        raw = _raw(database)
        raw.deserialize(_TEMPLATE)
        raw.execute("PRAGMA foreign_keys=ON")
    codes.invalidate()
    mail.set_mailer(mail.LogMailer())
    yield application
    ifclient.set_transport(None)
    clock.set_frozen(None)
    clock.set_today(None)  # 시연 기준일을 켠 시험이 다음 시험에 남지 않게
    mail.set_mailer(mail.LogMailer())
    database.dispose()


@pytest.fixture()
def db(app):
    return app.state.system.database.session


@pytest.fixture()
def client(app):
    return TestClient(app)


def do_login(c: TestClient, user_id: str, password: str, *, mfa: bool = True) -> dict:
    """로그인(필요하면 2단계 인증까지). 응답의 `next`가 `done`·`password`인 마지막 응답을 돌려준다."""
    r = c.post("/api/v1/gw/auth/login", json={"user_id": user_id, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    if data["next"] == "mfa" and mfa:
        to = _last_to(data)
        r = c.post("/api/v1/gw/auth/mfa", json={"code": _mfa_code(to)})
        assert r.status_code == 200, r.text
        data = r.json()
    if data.get("csrf_token"):
        c.headers["X-CSRF-Token"] = data["csrf_token"]
    return data


def _mails(to: str | None = None):
    return [m for m in mail.mailer().sent if to is None or m.to == to]


def _last_to(login_resp: dict) -> str | None:
    ms = _mails()
    return ms[-1].to if ms else None


def _mfa_code(to: str | None = None) -> str:
    for m in reversed(_mails(to)):
        found = re.search(r"인증번호: (\d+)", m.body)
        if found:
            return found.group(1)
    raise AssertionError("인증번호 메일이 없습니다.")


def _setup_token(to: str | None = None) -> str:
    for m in reversed(_mails(to)):
        found = re.search(r"/setup#(\S+)", m.body)
        if found:
            return found.group(1)
    raise AssertionError("설정 링크 메일이 없습니다.")


@pytest.fixture()
def mails():
    return _mails


@pytest.fixture()
def mfa_code():
    return _mfa_code


@pytest.fixture()
def setup_token():
    return _setup_token


@pytest.fixture()
def admin(app):
    c = TestClient(app)
    do_login(c, ADMIN_ID, ADMIN_PASSWORD)
    return c


def _ensure_dept(s, dept_cd: str) -> None:
    from gw.modules.og.models import OgBizUnit, OgDept

    if s.scalars(select(OgBizUnit).where(OgBizUnit.biz_unit_cd == "TB1")).first() is None:
        s.add(OgBizUnit(biz_unit_cd="TB1", biz_unit_name="시험사업단위", use_yn=True))
    if s.scalars(select(OgDept).where(OgDept.dept_cd == dept_cd)).first() is None:
        s.add(OgDept(dept_cd=dept_cd, dept_name=f"시험부서 {dept_cd}", biz_unit_cd="TB1", sort_order=1,
                     start_date=date(2020, 1, 1), use_yn=True))
    s.flush()


@pytest.fixture()
def make_user(app):
    from gw.modules.og.models import OgEmp
    from gw.modules.sy.models import SyUser, SyUserGroup, SyUserGroupMember

    def _make(user_id: str, groups=(), *, name: str | None = None, email: str | None = None, ext: bool = False,
              temp: bool = False, password: str = PASSWORD, status: str = "영구사용", work_status: str = "재직",
              dept: str = "TD1", grade: str | None = "사원", duty: str | None = "팀원", unset: bool = False,
              use_from=None, use_to=None, emp_no: str | None = None, employ_type: str | None = None) -> SimpleNamespace:
        with app.state.system.database.session() as s:
            _ensure_dept(s, dept)
            mail_addr = email if email is not None else f"{user_id}@example.local"
            e = OgEmp(emp_no=emp_no or user_id, emp_name=name or f"시험{user_id}", email=mail_addr or None,
                      dept_cd=dept, work_dept_cd=dept, grade_cd=code("2004", grade) if grade else None,
                      duty_cd=code("2005", duty) if duty else None,
                      work_status=code("2003", work_status),
                      employ_type=code("2002", employ_type or ("소속외근로자" if ext else "정규직")),
                      emp_kind=code("2001", "외부사원" if ext else "내부사원"),
                      ext_company_name="시험업체" if ext else None)
            s.add(e)
            s.flush()
            if ext:
                return SimpleNamespace(user_seq=None, emp_seq=e.emp_seq, emp_no=e.emp_no, user_id=None, email=mail_addr)
            u = SyUser(user_id=user_id, emp_seq=e.emp_seq, user_status=code("1501", status),
                       pw_hash=None if unset else hash_password(password),
                       pw_type=code("1502", "미설정" if unset else ("임시" if temp else "인증")),
                       pw_changed_at=None if unset else clock.now(), use_from=use_from, use_to=use_to, fail_count=0,
                       created_kind="수동")
            s.add(u)
            s.flush()
            for g in groups:
                gs = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == g)).one()
                s.add(SyUserGroupMember(group_seq=gs.group_seq, user_seq=u.user_seq, reason="시험"))
            s.flush()
            return SimpleNamespace(user_seq=u.user_seq, emp_seq=e.emp_seq, emp_no=e.emp_no, user_id=user_id,
                                   email=mail_addr)

    return _make


@pytest.fixture()
def login_as(app):
    def _login(user_id: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app)
        do_login(c, user_id, password)
        return c

    return _login
