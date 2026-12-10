"""POP P04-07 PWHT 패널 API(04 5.7절, 7.14절, 9.2절 `/api/v1/pop/ht/…`)."""

from __future__ import annotations

import base64
from datetime import datetime

from sqlalchemy import select

from mes.modules.ht.models import HtChargeItem, HtChargeLog
from mes.modules.nt.models import NtItem, NtRule

from .helpers import FOREMAN, fake_open, plan_charge, scene

B = "/api/v1/pop/ht"


def _setup(db, tag, monkeypatch, *, valid=True, rs=9401, tcs=2):
    with db() as s:
        sc = scene(s, tag, valid=valid)
        ch = plan_charge(s, sc, tcs=tcs)
        ci = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one().ci_seq
        out = dict(wo=sc.ht.wo_seq, crew=sc.ht.crew_seq, charge=ch.charge_seq, no=ch.charge_no, ci=ci)
    fake_open(monkeypatch, {out["wo"]: rs})
    return out


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC160-A")
    assert c.get(f"{B}/panel?wo=1").status_code == 401
    assert c.post(f"{B}/charges/1/items/1/load", json={}).status_code == 401


def test_panel_get_and_full_flow(db, pop_login, monkeypatch):  # 5.7 [장입]→[가열 시작]→[출로]→[차트 첨부]
    o = _setup(db, "P1", monkeypatch)
    c = pop_login(FOREMAN, crew="WC160-A")
    r = c.get(f"{B}/panel", params={"wo": o["wo"]})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["charge"]["charge_no"] == o["no"] and st["can_save"] is True and st["progress"] == {"done": 0, "total": 1, "label": "출로"}
    assert st["charge"]["furnace"]["valid"] is True and st["charge"]["items"][0]["position"] == "대차 1"
    base = f"{B}/charges/{o['charge']}"
    assert c.post(f"{base}/heat-start", json={}).status_code == 409  # 장입 전
    r = c.post(f"{base}/items/{o['ci']}/load", json={"position": "대차 1", "load_temp_c": 180})
    assert r.status_code == 200 and r.json()["status_name"] == "장입" and r.json()["load_over"] is False
    assert c.post(f"{base}/items/{o['ci']}/load", json={"position": "x", "load_temp_c": 1}).json()["code"] == "already_loaded"
    r = c.post(f"{base}/heat-start", json={"wo_seq": o["wo"]})
    assert r.status_code == 200 and r.json()["status_name"] == "가열"
    r = c.post(f"{base}/attach", json={"files": [{"name": "chart.pdf", "data_b64": base64.b64encode(b"%PDF-1.4 x").decode()}]})
    assert r.status_code == 200 and r.json()["count"] == 1
    r = c.post(f"{base}/items/{o['ci']}/unload", json={"unload_temp_c": 280})
    assert r.status_code == 200 and r.json()["status_name"] == "출로"
    assert c.get(f"{base}").json()["unload_done"] == 1
    assert c.get(f"{B}/panel", params={"wo": o["wo"]}).json()["progress"]["done"] == 1
    with db() as s:
        assert len(list(s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == o["charge"])))) == 5


def test_validation_errors(db, pop_login, monkeypatch):  # 필수 입력 422, 열린 실적 없음 409
    o = _setup(db, "P2", monkeypatch)
    c = pop_login(FOREMAN, crew="WC160-A")
    base = f"{B}/charges/{o['charge']}"
    r = c.post(f"{base}/items/{o['ci']}/load", json={"position": "대차"})
    assert r.status_code == 422 and r.json()["code"] == "missing_field"
    fake_open(monkeypatch, {})
    r = c.post(f"{base}/items/{o['ci']}/load", json={"position": "대차", "load_temp_c": 100})
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"
    assert c.post(f"{base}/attach", json={}).status_code == 422
    assert c.post(f"{base}/items/999999/load", json={}).status_code == 404
    assert c.get(f"{B}/panel", params={"wo": 999999}).status_code == 404


def test_gauge_invalid_blocks_and_keeps_notice(db, pop_login, monkeypatch):  # 7.14 장입: 교정 만료 → 409 HT_GAUGE_INVALID, 알림은 남는다
    o = _setup(db, "P3", monkeypatch, valid=False)
    c = pop_login(FOREMAN, crew="WC160-A")
    r = c.post(f"{B}/charges/{o['charge']}/items/{o['ci']}/load", json={"position": "대차", "load_temp_c": 100})
    assert r.status_code == 409 and r.json()["code"] == "HT_GAUGE_INVALID"
    with db() as s:
        seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "HT-GAUGE-INVALID")).one()
        assert any(o["no"] in i.message for i in s.scalars(select(NtItem).where(NtItem.rule_seq == seq)))
        assert s.get(HtChargeItem, o["ci"]).loaded_at is None


def test_func_and_plant_checks(db, pop_worker, pop_login, monkeypatch):  # 8.2 HT.LOAD(반장·작업자). 기능 없는 사람은 403, 조회는 된다
    o = _setup(db, "P4", monkeypatch)
    pop_worker("TP4001", crew="WC160-A", groups=("INSPECTOR",))  # HT.LOAD 없는 그룹
    c = pop_login("TP4001")
    assert c.get(f"{B}/panel", params={"wo": o["wo"]}).status_code == 200
    r = c.post(f"{B}/charges/{o['charge']}/items/{o['ci']}/load", json={"position": "a", "load_temp_c": 1})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    w = pop_worker("TP4002", crew="WC160-A", groups=("WORKER",))
    c2 = pop_login("TP4002")
    assert c2.post(f"{B}/charges/{o['charge']}/items/{o['ci']}/load", json={"position": "a", "load_temp_c": 100}).status_code == 200
    _ = w
