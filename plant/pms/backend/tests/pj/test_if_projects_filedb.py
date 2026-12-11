"""IF-PMS-02·03 수신 거부 기록(`_record_rejection`)을 파일 기반 SQLite에서 (02 9.1절, 연동 계약 6절 "기록").

거부 기록은 받는 트랜잭션이 되돌려지므로 따로 연 세션에서 커밋한다. 그 전에 받는 세션이 이미 쓴 것이 있으면 SQLite 파일 DB에서
`database is locked`가 난다(메모리 DB 시험은 연결 하나를 같이 써서 보이지 않는다). 각 거부 경로가 500 없이 거부 응답과 기록을 남기는지 본다.
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient
from sqlalchemy import select

from pms.modules.pj.models import PjErpEvent
from plant_common.codes import code_name

from ..filedb import file_app
from .test_if_projects import (CREATE, _gates, _issues, _wk_counts, erp_create, erp_event, ev_path, key, org, pj1,  # noqa: F401
                               post)
from .pjkit import patch


def _events(fapp, no):
    with fapp.state.system.database.session() as s:
        return [(code_name(e.action_cd), code_name(e.result_cd), e.reject_codes)
                for e in s.scalars(select(PjErpEvent).where(PjErpEvent.erp_pjt_no == no).order_by(PjErpEvent.event_seq))]


def test_create_unknown_pm_rejection_is_recorded_on_file_db(app, key, org, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    c = TestClient(fapp, raise_server_exceptions=False)
    t0 = time.monotonic()
    r = post(c, key, CREATE, erp_create("TSTE-F01", pm_emp_no="nobody99"))
    assert r.status_code == 422 and r.json()["code"] == "user_not_found", r.text
    assert time.monotonic() - t0 < 4
    assert _events(fapp, "TSTE-F01") == [("생성", "거부", "user_not_found")]


def test_event_unknown_pm_rejection_is_recorded_on_file_db(app, key, org, pj1, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    c = TestClient(fapp, raise_server_exceptions=False)
    t0 = time.monotonic()
    r = post(c, key, ev_path(pj1), erp_event(pj1, "확정", 1, pm_emp_no="nobody77", plan_to="2028-01-01"))
    assert r.status_code == 422 and r.json()["code"] == "user_not_found", r.text
    assert time.monotonic() - t0 < 4
    assert _events(fapp, pj1)[-1] == ("차수 변경", "거부", "user_not_found")


def test_event_completion_rejection_is_recorded_on_file_db(app, key, org, pj1, tmp_path, monkeypatch):  # noqa: F811
    patch(monkeypatch, "gr", gate_open_list=_gates(1))
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(2))
    fapp = file_app(app, tmp_path)
    c = TestClient(fapp, raise_server_exceptions=False)
    t0 = time.monotonic()
    r = post(c, key, ev_path(pj1), erp_event(pj1, "완료", 1))
    assert r.status_code == 409 and r.json()["code"] == "GATE_OPEN", r.text
    assert time.monotonic() - t0 < 4
    assert _events(fapp, pj1)[-1] == ("완료", "거부", "GATE_OPEN,APPROVAL_PENDING")
