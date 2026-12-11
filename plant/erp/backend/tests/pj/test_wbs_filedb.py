"""[WBS가져오기](IF-PMS-04 동기 GET)를 파일 기반 SQLite에서 (ERP 02 9절, 연동 계약 6절 "기록").

`pull_wbs`는 응답을 받은 뒤 `if_log`를 따로 연 세션에서 커밋한다. 그때 주 세션에 쓰기(연동 계정의 `last_used_at` 등)가
이미 DB로 나가 있으면 SQLite 파일 DB에서 `database is locked`(500)가 난다. 받은 WBS로 행을 더하거나 바꾸는 경우와
PMS가 거절하는 경우 모두 500 없이 끝나고 기록이 남는지 본다.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from erp.modules.ifm.models import IfAccount, IfLog
from erp.modules.pj.models import PjWbs

from ..conftest import ADMIN_PASSWORD
from ..filedb import file_app, file_login
from .pmskit import fake_pms, sample_tasks, wbs_body
from .projectkit import make_confirmed_project

P = "/api/v1/pj/FrmWPJWbs"


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def _import(c, pjt_seq):
    return c.post(f"{P}/actions/import", json={"key": {"pjt_seq": pjt_seq}, "send": ["cond", "head"]})


def _state(fapp, pjt_seq):
    with fapp.state.system.database.session() as s:
        n = len(list(s.scalars(select(PjWbs).where(PjWbs.pjt_seq == pjt_seq))))
        logs = [(x.http_status, x.agent_result is not None) for x in s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04"))]
        used = s.scalars(select(IfAccount.last_used_at).where(IfAccount.account_id == "erp-to-pms")).one()
    return n, logs, used


def test_import_adds_and_changes_rows_on_file_db(app, db, pjt, tmp_path):
    body = {"v": wbs_body(pjt.pjt_no)}
    fake_pms(db, lambda req: httpx.Response(200, json=body["v"]))
    fapp = file_app(app, tmp_path)
    c = file_login(fapp, "admin", ADMIN_PASSWORD)
    r = _import(c, pjt.pjt_seq)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["added"] == 6
    tasks = sample_tasks()
    tasks[2]["task_name"] = "기본설계(변경)"
    body["v"] = wbs_body(pjt.pjt_no, tasks, baseline="BL01")
    r = _import(c, pjt.pjt_seq)  # 이미 있는 행을 바꾸는 쓰기도 기록 뒤에 한다
    assert r.status_code == 200, r.text
    assert r.json()["result"]["changed"] == 6
    n, logs, used = _state(fapp, pjt.pjt_seq)
    assert n == 6 and [h for h, _ in logs] == [200, 200] and used is not None


def test_import_rejected_by_pms_on_file_db_keeps_log(app, db, pjt, tmp_path):
    fake_pms(db, lambda req: httpx.Response(404, json={"result": "error", "message": "기준 계획 없음"}))
    fapp = file_app(app, tmp_path)
    c = file_login(fapp, "admin", ADMIN_PASSWORD)
    r = _import(c, pjt.pjt_seq)
    assert r.status_code == 409 and "기준 계획" in r.json()["message"], r.text
    n, logs, _ = _state(fapp, pjt.pjt_seq)
    assert n == 0 and [h for h, _ in logs] == [404]  # 업무가 되돌려져도 기록은 남는다
