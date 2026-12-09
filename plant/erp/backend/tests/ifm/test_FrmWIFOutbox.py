"""연동대기열조회 (ERP 01 5.59절) — 처리 화면 견본. 7.10 송신·재시도와 함께."""

import json
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.outbox import dispatch_due, enqueue

from erp.modules.ifm.models import IfAccount, IfLog, IfOutbox
from erp.modules.sy.models import SyDataChangeLog

P = "/api/v1/if/FrmWIFOutbox"


def _mes_key(db):
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        accounts.input_key(a, "mes-issued-key-0123456789abc")


def test_def_and_actions(admin, db):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "처리" and d["buttons"] == ["query"]
    assert [a["id"] for a in d["actions"]] == ["resend", "hold", "cancel", "body"]
    assert d["actions"][0]["scope"] == "rows" and d["sheets"][0]["editable"] is False


def test_dispatch_retry_then_resend_from_screen(admin, db):
    _mes_key(db)
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(503 if len(calls) == 1 else 200, json={"result": "ok"})

    ifclient.set_transport(httpx.MockTransport(handler))
    t0 = datetime(2026, 12, 9, 9, 0, 0)
    with clock.freeze(t0), db() as s:
        enqueue("IF-MES-01", "warehouses:W1", {"bundle": "warehouses", "rows": [{"wh_cd": "W1"}]})
        enqueue("IF-MES-01", "warehouses:W2", {"bundle": "warehouses", "rows": [{"wh_cd": "W2"}]})
    with clock.freeze(t0):
        st = dispatch_due()
    assert st.retry == 1 and st.success == 1
    assert calls[0].url.path == "/if/v1/mes/master/warehouses"  # 경로 등록(ifm/interfaces/master.py)
    with db() as s:
        rows = s.scalars(select(IfOutbox).order_by(IfOutbox.outbox_seq)).all()
        assert rows[0].state == code("1010", "대기") and rows[0].next_try_at == t0 + timedelta(minutes=1)
        assert rows[1].state == code("1010", "성공")
        logs = s.scalars(select(IfLog)).all()
        assert [lg.http_status for lg in logs] == [503, 200] and logs[0].agent_result == "실패"
    # 화면에서 조회 → 보류 → 재전송
    q = admin.post(f"{P}/query", json={"cond": {"created_from": "2026-12-09", "created_to": "2026-12-09"}}).json()
    rows = q["sheets"]["sheet1"]["rows"]
    assert len(rows) == 2 and rows[0]["state_nm"] == "성공" and rows[1]["try_count"] == 1
    target = [r for r in rows if r["state_nm"] == "대기"]
    r = admin.post(f"{P}/actions/hold", json={"rows": target})
    assert r.status_code == 200 and "보류" in r.json()["message"]
    r = admin.post(f"{P}/actions/resend", json={"rows": target})
    assert r.status_code == 200
    r = admin.post(f"{P}/actions/resend", json={"rows": target})  # 이미 대기면 409
    assert r.status_code == 409
    with db() as s:
        row = s.get(IfOutbox, target[0]["outbox_seq"])
        assert row.state == code("1010", "대기") and row.try_count == 0
        kinds = [lg.work_kind for lg in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "if_outbox"))]
        assert kinds == ["보류", "재전송"]
    body = admin.post(f"{P}/actions/body", json={"rows": target}).json()
    assert body["result"]["body"]["rows"][0]["wh_cd"] == "W1"


def test_4xx_and_secret_body(admin, db):
    _mes_key(db)
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(422, json={"code": "invalid", "message": "품목 없음"})))
    with db() as s:
        enqueue("IF-MES-01", "items:X", {"bundle": "items", "rows": []}, sec_grade=3)
    assert dispatch_due().failed == 1
    with db() as s:
        row = s.scalars(select(IfOutbox)).one()
        assert row.state == code("1010", "실패") and "품목 없음" in row.last_error
        log = s.scalars(select(IfLog)).one()
        assert log.body_is_summary is True and "sha256" in log.body  # 대외비 이상은 요약(7.11절)
        seq = row.outbox_seq
    body = admin.post(f"{P}/actions/body", json={"rows": [{"outbox_seq": seq}]}).json()
    assert body["result"]["summary"] is True
    _ = json
