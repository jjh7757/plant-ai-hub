"""프로젝트 완료처리의 IF-PMS-03 동기 송신 기록을 파일 기반 SQLite에서 (ERP 02 S19·9절, 연동 계약 5.2·6절 "기록").

완료처리는 PMS를 바로 불러 응답을 기다린다. 보냈다는 기록(`if_log`)은 PMS가 거부해 처리가 `Conflict`로 되돌려져도 남아야 한다
("보냈고 거부당했다"). 예전에는 기록을 요청의 주 세션으로 써서 되돌리면 같이 사라졌다. 따로 연 세션으로 쓰려고 해도, 여러 프로젝트를
한 번에 처리할 때는 앞 프로젝트가 주 세션에 쓴 것이 DB에 나간 채라 SQLite 파일 DB에서 `database is locked`가 난다.
그래서 호출 결과를 모아 두었다가 주 세션의 트랜잭션이 끝난 뒤 따로 쓴다(`write_if_log_later`).
"""

from __future__ import annotations

import time

import httpx
import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from erp.modules.ifm.models import IfLog, IfOutbox

from ..conftest import ADMIN_PASSWORD
from ..filedb import file_app, file_login
from .projectkit import DONE, make_confirmed_project, project_row, setup_pms
from .test_FrmWPJProjectDone import _emp, _params, _setup

OK = {"result": "ok", "processed": 1, "errors": [], "warnings": []}


def _reject(req):
    return httpx.Response(409, json={"result": "rejected", "processed": 0,
                                     "errors": [{"code": "GATE_OPEN", "count": 1, "message": "GR6 납품 확인 게이트가 대기 상태입니다"}]})


def _post(c, *pjt_seqs, action="done"):
    t0 = time.monotonic()
    r = c.post(f"{DONE}/actions/{action}", json={"rows": [{"pjt_seq": x} for x in pjt_seqs], "params": _params()})
    assert time.monotonic() - t0 < 4, "기록이 잠김을 기다렸습니다"
    return r


def _state(fapp, *infos):
    """프로젝트별 (진행구분, 보낸 IF-PMS-03 대기열 건수)와 IF-PMS-03 기록 [(연동 키, http 상태, 결과, 사유)]."""
    with fapp.state.system.database.session() as s:
        prj = [(code_name(project_row_in(s, i.pjt_seq).status_cd),
                len(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-03", IfOutbox.src_seq == i.pjt_seq)).all()))
               for i in infos]
        logs = [(x.if_key, x.http_status, x.agent_result, x.agent_detail)
                for x in s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-03").order_by(IfLog.log_seq))]
    return prj, logs


def project_row_in(s, pjt_seq):
    from erp.modules.pj.models import PjProject

    return s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712


@pytest.fixture()
def two(admin, db):
    _setup(db)
    return make_confirmed_project(admin, db, units=1), make_confirmed_project(admin, db, units=1)


def _fapp(app, db, tmp_path, handler=None):
    setup_pms(db, handler)
    fapp = file_app(app, tmp_path)
    return fapp, file_login(fapp, "admin", ADMIN_PASSWORD)


def test_rejected_single_done_keeps_sent_log_on_file_db(app, db, two, tmp_path):
    a, _b = two
    fapp, c = _fapp(app, db, tmp_path, _reject)
    r = _post(c, a.pjt_seq)
    assert r.status_code == 409 and "GR6 납품 확인 게이트" in r.json()["message"], r.text
    prj, logs = _state(fapp, a)
    assert prj == [("확정", 0)]  # 처리는 되돌려졌다
    assert [(k, h, d is not None) for k, h, _, d in logs] == [(f"{a.pjt_no}:00:1", 409, True)]  # 보냈고 거부당했다는 기록은 남는다
    assert "GATE_OPEN" in logs[0][3]


def test_multi_done_one_rejected_keeps_both_logs_on_file_db(app, db, two, tmp_path):
    a, b = two
    fapp, c = _fapp(app, db, tmp_path, lambda req: _reject(req) if b.pjt_no in req.url.path else httpx.Response(200, json=OK))
    r = _post(c, a.pjt_seq, b.pjt_seq)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["done"] == [a.pjt_no] and len(r.json()["result"]["failed"]) == 1
    prj, logs = _state(fapp, a, b)
    assert prj == [("완료", 1), ("확정", 0)]
    assert [(k, h) for k, h, *_ in logs] == [(f"{a.pjt_no}:00:1", 200), (f"{b.pjt_no}:00:1", 409)]


def test_multi_done_all_succeed_logs_each_on_file_db(app, db, two, tmp_path):
    a, b = two
    fapp, c = _fapp(app, db, tmp_path)
    r = _post(c, a.pjt_seq, b.pjt_seq)
    assert r.status_code == 200 and sorted(r.json()["result"]["done"]) == sorted([a.pjt_no, b.pjt_no]), r.text
    prj, logs = _state(fapp, a, b)
    assert prj == [("완료", 1), ("완료", 1)]
    assert [(k, h) for k, h, *_ in logs] == [(f"{a.pjt_no}:00:1", 200), (f"{b.pjt_no}:00:1", 200)]


def test_connection_error_done_is_logged_on_file_db(app, db, two, tmp_path):
    a, _b = two

    def boom(req):
        raise httpx.ConnectError("연결 거부")

    fapp, c = _fapp(app, db, tmp_path, boom)
    r = _post(c, a.pjt_seq)
    assert r.status_code == 409 and "연결하지 못했" in r.json()["message"], r.text
    prj, logs = _state(fapp, a)
    assert prj == [("확정", 0)]
    assert [(k, h) for k, h, *_ in logs] == [(f"{a.pjt_no}:00:1", None)] and logs[0][3]


_ = _emp
