"""ex(04) 시험 공통. 상위 `tests/conftest.py`는 고치지 않는다.

- 04의 등록(03·02에 주는 처리)과 IF-GW-02 수신 주소는 앱이 뜰 때 한 번 일어나므로, 다른 폴더의 시험(`tests/ap`·`tests/ifm`)이 비워 둔 것을 시험마다 다시 건다.
- `post(client, payload)`: ERP처럼 서명해서 IF-GW-02를 부른다(요청 ID는 매번 새로).
- `demo_client(emp_no)`: 시연 사람(비밀번호는 시연 한 가지)으로 로그인한 클라이언트.
"""

from __future__ import annotations

import importlib
import uuid

import pytest
from sqlalchemy import select

from plant_common import clock

from gw.modules.ap import hooks, registration as ap_registration
from gw.modules.ex import registration as ex_registration
from gw.modules.ex.interfaces import drafts as if02
from gw.modules.ifm import inbound
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from tests.ifhelp import signed_post


@pytest.fixture(autouse=True)
def _ex_registered():
    ap_registration.install()
    ex_registration.install()
    if ("POST", "/gw/drafts") not in inbound.ENDPOINTS:
        importlib.reload(if02)
    hooks.VIEW_CHECK.clear()
    yield
    clock.set_frozen(None)


@pytest.fixture()
def post(client):
    def _post(payload, **kw):
        kw.setdefault("request_id", str(uuid.uuid4()))
        return signed_post(client, "/gw/drafts", payload, **kw)

    return _post


@pytest.fixture()
def demo_client(login_as):
    def _login(emp_no: str):
        return login_as(emp_no, DEMO_PASSWORD)

    return _login


@pytest.fixture()
def draft_of(db):
    """응답의 `draft_no`로 작성 건 행을 읽는다(세션 밖에서 쓰는 값만 꺼내 dict로)."""
    from gw.modules.ex.models import ExDraft

    def _get(draft_no: str) -> dict:
        with db() as s:
            d = s.scalars(select(ExDraft).where(ExDraft.draft_no == draft_no)).one()
            return {c.key: getattr(d, c.key) for c in ExDraft.__table__.columns}

    return _get


def token_of(resp_json: dict) -> str:
    return resp_json["compose_url"].split("#", 1)[1]


@pytest.fixture()
def put_env(db):
    """환경설정 값을 바꾼다(`env_set`은 열린 세션이 필요하다)."""
    from gw.modules.sy.services import env_set

    def _put(key: str, value) -> None:
        with db() as s:
            env_set(key, str(value), session=s)

    return _put


@pytest.fixture()
def two_rounds(post, db, app, demo_client, client):
    """B-1(회차 1: 노은정 반려) → B-2(회차 2: 전결·완료·확정성공). 7.13."""
    from datetime import datetime

    from tests.ifhelp import signed_post

    from . import samples as sm
    from .flow import act, completed, make_submitted, peer, reply_body

    peer(app)
    p1 = sm.pur_pms()
    p1["appr_round"] = 1
    b1 = make_submitted(post, db, demo_client, lambda: p1, at=datetime(2026, 11, 16, 9, 40, 12))
    act(db, b1["doc_id"], sm.KIM, "협조", "동의. 견적 비교표 확인했습니다.", at=datetime(2026, 11, 16, 14, 10, 5))
    act(db, b1["doc_id"], sm.NOH, "반려", "견적 비교표가 첨부되지 않음", at=datetime(2026, 11, 17, 10, 20, 30))
    b2 = completed(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 41))
    signed_post(client, "/gw/approval-results", reply_body(b2["doc_id"]), request_id=str(uuid.uuid4()))
    return b1, b2
