"""MES 수신 거절 기록을 파일 기반 SQLite에서 (MES 01 7.13절 "받는 순서", 연동 계약 6절 "기록").

검사 세션은 겹침 기간이 끝난 옛 키를 지우고(`sign_keys_for_verify`), 그 변경은 이어지는 조회의 autoflush로 DB에 나간다.
거절 기록(`write_if_log(own_session=True)`)을 그 세션이 열린 채로 쓰면 SQLite 파일 DB에서 5초 기다린 뒤 `database is locked`가 나
기록이 남지 않고 500이 된다. 메모리 DB 시험은 연결 하나를 같이 써서 보이지 않는다. 기록은 검사 세션을 닫은 뒤 쓴다.
"""

from __future__ import annotations

import json
import time
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.integration.signing import derive_sign_key, sign_headers

from mes.modules.ifm.models import IfAccount, IfLog

from ..conftest import ERP_RECV_ACCOUNT
from ..filedb import file_app


def _post(c: TestClient, key: str, *, body=None, request_id=None, bad_sign=False):
    data = json.dumps(body or {"doc_no": "D1", "rows": []}).encode()
    sign_key = derive_sign_key("wrong-key-0123456789" if bad_sign else key)
    h = sign_headers(ERP_RECV_ACCOUNT, sign_key, data, method="POST", url="/if/v1/mes/material-issues", request_id=request_id)
    h["Content-Type"] = "application/json; charset=utf-8"
    return c.post("/if/v1/mes/material-issues", content=data, headers=h)


def test_reject_log_does_not_lock_file_db(app, erp_call, tmp_path):
    key = erp_call.issue()
    with app.state.system.database.session() as s:  # 겹침 기간이 끝난 옛 키가 남아 있다
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == ERP_RECV_ACCOUNT)).one()
        a.prev_key_enc, a.prev_valid_until = a.key_enc, clock.now() - timedelta(minutes=1)
    fapp = file_app(app, tmp_path)
    c = TestClient(fapp, raise_server_exceptions=False)
    t0 = time.monotonic()
    r = _post(c, key, bad_sign=True)  # 서명이 틀려 거절된다(옛 키 정리가 검사 세션에 쓰인 채)
    assert r.status_code == 401, r.text
    assert time.monotonic() - t0 < 4
    with fapp.state.system.database.session() as s:
        logs = list(s.scalars(select(IfLog).order_by(IfLog.log_seq)))
        assert [lg.http_status for lg in logs] == [401]
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == ERP_RECV_ACCOUNT)).one()
        assert a.prev_key_enc is None  # 옛 키 정리는 그대로 커밋된다
