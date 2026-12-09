"""05-03 공정이동표 화면 (5.11절): 조회(생산계획번호★), 단계 시트·서명 칸, [서명]·[이동표 확인] 409·권한(QI.TRV.CONFIRM), [출력], 화면 예외(FOREMAN R)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock

from ..md.helpers import grant_plants
from .helpers import act, act_of, flow_acts, make_flow_itp, make_flow_plan, plant_of_crew

P = "/api/v1/mes/qi/05-03"


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _setup(db, no):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        rows = flow_acts(s, a40=None)
        rows.append(act(s, 90, "서류 최종 검토", "서류검토", proc=None, self_="R"))
        itp = make_flow_itp(s, plan, rows, tpl_cd=f"TT-{no[-3:]}")
        return plan.plant_seq, itp.itp_seq, act_of(s, itp, 90).act_seq


def test_query_and_rows(admin, db):  # 5.11 조회조건(공장★·생산계획번호★)·머리·시트(단계 × 활동)
    plant, itp_seq, _a90 = _setup(db, "T-QS3-001")
    assert admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).status_code == 422
    q = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant, "erp_plan_no": "T-QS3-001"}})
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["head"]["itp_no"] == "ITP-T-QS3-001" and body["head"]["trv_status"] == "진행"
    rows = body["sheets"]["steps"]["rows"]
    assert [r["act_text"].split()[0] for r in rows] == ["10", "20", "30", "90"] and rows[-1]["erp_wo_no"] in ("", None)
    assert "H" in rows[0]["pt_self_text"] and body["sheets"]["ncrs"]["rows"] == []


def test_sign_confirm_and_permissions(admin, db, make_user, login_as):  # 5.11 [서명](기록 없는 칸)·[이동표 확인] 409, 8.1 FOREMAN R
    plant, itp_seq, a90 = _setup(db, "T-QS3-002")
    key = {"itp_seq": itp_seq}
    r = admin.post(f"{P}/actions/sign", json={"key": key, "rows": [{"act_seq": a90, "wo_seq": None}], "params": {"sign_col": "품질책임자"}})
    assert r.status_code == 200, r.text
    r = admin.post(f"{P}/actions/sign", json={"key": key, "rows": [{"act_seq": a90, "wo_seq": None}], "params": {"sign_col": "품질책임자"}})
    assert r.status_code == 409
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 409 and "H 포인트" in r.json()["message"]
    fm = make_user("tqs3fm", ["FOREMAN"])
    grant_plants(db, fm.worker_seq, rw=[plant])
    c = login_as("tqs3fm")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
    assert c.post(f"{P}/actions/confirm", json={"key": key}).status_code == 403
    r = admin.post(f"{P}/actions/print", json={"key": key})
    assert r.json()["open_url"] == f"/api/v1/mes/qi/travelers/{itp_seq}/print"
    with db() as s:
        assert plant_of_crew(s) == plant
