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


# ---------------------------------------------------------------- 연동 시험 도우미 (01 7.13절, ifm 에이전트 2026-12-09)

ERP_RECV_ACCOUNT = "erp-to-mes"  # ERP가 MES를 부르는 계정(받음, seed)
ERP_SEND_ACCOUNT = "mes-to-erp"  # MES가 ERP를 부르는 계정(보냄, seed)


@pytest.fixture()
def erp_call(app):
    """ERP가 MES의 `/if/v1/…`를 부르는 것을 흉내 낸다(서명한 요청을 직접 만들어 넣는다).

    `erp_call(path, body=None, *, allow=(), request_id=None, timestamp=None, method="POST", account="erp-to-mes",
    raw=None, sign_key=None) -> httpx.Response`

    - 처음 부를 때 받음 계정 `erp-to-mes`에 시험용 인증키를 발급한다(원문은 테스트 안에만 있다).
    - `allow`: 계정의 허용 인터페이스에 더할 번호(시험용 `IF-MES-T1` 등).
    - `raw`: 본문 바이트를 그대로 보낼 때(JSON이 아닌 본문 시험). `sign_key`: 다른 키로 서명할 때(그때는 키를 발급하지
      않는다. 01-30 [인증키발급]으로 받은 키를 `derive_sign_key(원문)`으로 넘긴다).
    - `erp_call.key`: 발급한 인증키 원문, `erp_call.client`: 쓰는 TestClient.
    """
    import json as _json

    from plant_common.integration import accounts as _acc
    from plant_common.integration.signing import derive_sign_key, sign_headers

    from mes.modules.ifm.models import IfAccount

    c = TestClient(app)
    state: dict = {}

    def _setup(allow, need_key: bool = True) -> None:
        with app.state.system.database.session() as s:
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == ERP_RECV_ACCOUNT)).one()
            if need_key and "key" not in state:
                state["key"] = _acc.issue_key(a, overlap_min=0)
            have = [x for x in (a.allowed_if or "").split(",") if x]
            for n in allow:
                if n not in have:
                    have.append(n)
            a.allowed_if = ",".join(have)

    def call(path: str, body=None, *, allow=(), request_id: str | None = None, timestamp: int | None = None,
             method: str = "POST", account: str = ERP_RECV_ACCOUNT, raw: bytes | None = None,
             sign_key: bytes | None = None, signed_as: tuple[str, str] | None = None):
        """`signed_as=(메서드, 주소)`: 서명은 그 메서드·주소로 하고 요청은 `method`·`path`로 보낸다(가로챈 서명을 옮겨 쓰는 시험)."""
        _setup(allow, need_key=sign_key is None)
        data = raw if raw is not None else (b"" if body is None else _json.dumps(body, ensure_ascii=False).encode())
        key = sign_key if sign_key is not None else derive_sign_key(state["key"])
        full = path if path.startswith("/if/v1") else "/if/v1" + path
        s_method, s_url = signed_as or (method, full)
        h = sign_headers(account, key, data, method=s_method, url=s_url, request_id=request_id, timestamp=timestamp)
        h["Content-Type"] = "application/json; charset=utf-8"
        return c.request(method, full, content=data if method != "GET" else None, headers=h)

    def _key() -> str:
        _setup(())
        return state["key"]

    call.client = c
    call.issue = _key
    return call


@pytest.fixture()
def erp_mock(app):
    """MES가 ERP로 보내는 것을 가짜 ERP로 받는다(`plant_common.integration.client.set_transport`).

    `erp_mock(handler=None) -> list[httpx.Request]` — 보냄 계정 `mes-to-erp`에 시험용 인증키를 넣고, 보낸 요청을 목록에 모은다.
    `handler(request) -> httpx.Response`가 없으면 늘 200 `{result: ok, processed: 1, …}`. 송신은
    `mes.modules.ifm.services.dispatch_due()` 또는 `run_task_now("IF.OUTBOX.DISPATCH")`로 돌린다.
    """
    import httpx

    from plant_common.integration import accounts as _acc

    from mes.modules.ifm.models import IfAccount

    def _make(handler=None) -> list:
        seen: list = []
        with app.state.system.database.session() as s:
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == ERP_SEND_ACCOUNT)).one()
            if not a.key_enc:
                _acc.input_key(a, "test-send-key-0123456789abcdef")

        def fn(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if handler is not None:
                return handler(request)
            return httpx.Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [],
                                             "warnings": []})

        ifclient.set_transport(httpx.MockTransport(fn))
        return seen

    return _make


# ---------------------------------------------------------------- POP 시험 도우미 (01 7.4·7.5절, POP 에이전트 2026-12-09)
#
# 03~06의 POP API 테스트가 그대로 쓴다.
#
# - `pop_worker(emp_no, *, crew="WC150-A", groups=("WORKER",), pin=POP_PIN, temp=False, ext=False, plant="P1", primary=True,
#   name=None, work_status="재직", contract_from=None, contract_to=None) -> worker_seq`:
#   POP을 쓰는 시험 작업자(`pop_yn` 켬) + 그룹 + 작업반 명단(오늘 포함, `crew=None`이면 명단 없음) + PIN(`인증`, `temp`면 `임시`).
# - `pop_terminal(crew="WC150-A", *, status="사용", ip_cidr=None, key_days=365) -> TestClient`:
#   그 작업반의 새 시험 단말(번호 `TPOP-…`)을 만들고 단말 키 쿠키 `pop_term`을 넣은 클라이언트. `c.term_seq`, `c.term_no`, `c.crew_seq`,
#   `c.plant_seq`가 붙어 있다. 작업자 로그인은 하지 않았다(`GET /api/v1/pop/terminal`은 열린다).
# - `pop_login(emp_no, pin=POP_PIN, *, crew=None, client=None, confirm_other_crew=True) -> TestClient`:
#   단말(`client`가 없으면 `crew`(없으면 작업자의 주 작업반, 그것도 없으면 WC150-A)의 새 단말)에서 로그인한 클라이언트.
#   `c.worker` = 로그인 응답의 `worker`, `c.login` = 응답 전체. 시연 작업자도 된다: 박서준 `190027`(WC150-A 반장, FOREMAN·WORKER),
#   송지호 `X250031`(외부직원, WC150-A). 시연 PIN은 `POP_PIN`(= seed `DEMO_PIN`).
#
# ```python
# def test_my_pop_api(pop_worker, pop_login):        # 03 7.x
#     pop_worker("TW1001", groups=("WORKER",))
#     c = pop_login("TW1001")
#     r = c.post("/api/v1/pop/pp/results", json={"qty": 1})
#     assert r.status_code == 200
#     assert c.get("/api/v1/pop/terminal").json()["worker"]["emp_no"] == "TW1001"
# ```

POP_PIN = "482615"  # mes.modules.md.seed.s310_accounts.DEMO_PIN과 같다
POP_PATH = "/api/v1/pop"


def _crew_of(s, crew_cd: str):
    from mes.modules.md.models import MdCrew

    return s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew_cd)).first()


@pytest.fixture()
def pop_worker(app):
    from datetime import date

    from mes.modules.md.models import MdCrewMember, MdPlant
    from mes.modules.sy.models import SyWorkerPin

    def _make(emp_no: str, *, crew: str | None = "WC150-A", groups=("WORKER",), pin: str = POP_PIN, temp: bool = False,
              ext: bool = False, plant: str = "P1", primary: bool = True, name: str | None = None,
              work_status: str = "재직", contract_from=None, contract_to=None) -> int:
        with app.state.system.database.session() as s:
            c = _crew_of(s, crew) if crew else None
            if crew and c is None:
                raise LookupError(f"작업반 {crew}이 없습니다")
            if c is not None:
                plant = s.get(MdPlant, c.plant_seq).biz_unit_cd
            wseq = _add_worker(s, emp_no, plant=plant, ext=ext, groups=groups, pop=True, work_status=work_status,
                               employ_type=None, job=None, contract_from=contract_from, contract_to=contract_to,
                               name=name, email=None)
            if c is not None:
                s.add(MdCrewMember(crew_seq=c.crew_seq, worker_seq=wseq, from_date=date(2020, 1, 1), is_primary=primary))
            if pin:
                s.add(SyWorkerPin(worker_seq=wseq, pin_hash=hash_password(pin), pin_type=code("1535", "임시" if temp else "인증"),
                                  fail_count=0, issued_by=0, issued_at=clock.now(), pin_history=hash_password(pin)))
            s.flush()
            return wseq

    return _make


@pytest.fixture()
def pop_terminal(app):
    from datetime import timedelta

    from plant_common.security import new_token, sha256_hex

    from mes.modules.sy.models import SyPopTerminal

    seq = {"n": 0}

    def _make(crew: str = "WC150-A", *, status: str = "사용", ip_cidr: str | None = None, key_days: int = 365) -> TestClient:
        raw = new_token(32)
        with app.state.system.database.session() as s:
            c = _crew_of(s, crew)
            if c is None:
                raise LookupError(f"작업반 {crew}이 없습니다")
            seq["n"] += 1
            now = clock.now()
            t = SyPopTerminal(term_no=f"TPOP-{c.crew_cd}-{seq['n']:02d}"[:20], term_name=f"시험 단말 {seq['n']}",
                              plant_seq=c.plant_seq, crew_seq=c.crew_seq, status=code("1505", status),
                              term_key_hash=sha256_hex(raw), key_issued_at=now, key_expires_at=now + timedelta(days=key_days),
                              ip_cidr=ip_cidr)
            s.add(t)
            s.flush()
            info = (t.term_seq, t.term_no, t.crew_seq, t.plant_seq)
        cl = TestClient(app)
        cl.cookies.set("pop_term", raw, path=POP_PATH)
        cl.term_seq, cl.term_no, cl.crew_seq, cl.plant_seq = info
        return cl

    return _make


@pytest.fixture()
def pop_login(app, pop_terminal):
    from datetime import date

    from mes.modules.md.models import MdCrew, MdCrewMember, MdWorker

    def _login(emp_no: str, pin: str = POP_PIN, *, crew: str | None = None, client: TestClient | None = None,
               confirm_other_crew: bool = True) -> TestClient:
        if client is None:
            if crew is None:
                with app.state.system.database.session() as s:
                    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).one()
                    t = date.today()
                    cs = s.scalar(select(MdCrew.crew_cd).join(MdCrewMember, MdCrewMember.crew_seq == MdCrew.crew_seq)
                                  .where(MdCrewMember.worker_seq == w.worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
                                         (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t)))
                crew = cs or "WC150-A"
            client = pop_terminal(crew)
        r = client.post(f"{POP_PATH}/auth/login", json={"emp_no": emp_no, "pin": pin, "confirm_other_crew": confirm_other_crew})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["next"] in ("done", "pin_change"), data
        client.login = data
        client.worker = data["worker"]
        return client

    return _login
