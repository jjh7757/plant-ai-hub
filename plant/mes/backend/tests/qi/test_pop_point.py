"""P05-01 품질검사 패널 `QI_POINT` (5.1절, 7.10절): 패널 등록, `state`(can_proc_done ①②③·progress·pending_input)·`on_close`·`linked_count`,
`GET /api/v1/pop/qi/point?wo=`(머리 줄·격자·포인트·검사 항목·버튼)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock

from mes.modules.pp.services import PANELS
from mes.modules.qi import panel_services as pan
from mes.modules.qi import point_services as ps
from mes.modules.wo.services import wo_get

from .helpers import act_of, flow_acts, make_flow_itp, make_flow_plan, make_insp, run_of

U = "/api/v1/pop/qi/point"


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _ctx(s, wo):
    return {"plant_seq": wo.plant_seq, "crew_seq": wo.crew_seq, "term_seq": None, "worker_seq": None, "wo": wo_get(wo.wo_seq, session=s),
            "result": None, "now": clock.now()}


def test_panel_registered(app):  # 7.10, 03 5.2: @pop_panel('QI_POINT', '품질검사', '05')
    p = PANELS["QI_POINT"]
    assert p.slot == "품질검사" and p.owner_doc == "05"


def test_state_can_proc_done(db):  # 7.10 can_proc_done ① 자주 종물 확정·합격 ② 다음 공정 시작 H 완료 ③ 필수 검사항목(자체) 결과
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QPP-001")
        itp = make_flow_itp(s, plan, flow_acts(s, a10=("없음", "R", None, None), a20=("다음 공정 시작", "H", None, None)), tpl_cd="TT-QPP1")
        w = wos["P50"]
        st = PANELS["QI_POINT"].state(_ctx(s, w))
        assert st["can_save"] is True and st["can_proc_done"] is False and st["selection"] is None
        assert st["block_codes"] == ["QI_SELF_CHECK_MISSING", "QI_HOLD_OPEN", "QI_ITEM_MISSING"]
        assert st["progress"] == {"done": 0, "total": 1, "label": "자주검사"} and st["pending_input"] is False
        make_insp(s, w, None, no="QI-T-QPP01D", mode="자주", stage="종물", status="작성", items=())
        st = pan.panel_state(_ctx(s, w), session=s)
        assert st["pending_input"] is True
        assert pan.panel_on_close(_ctx(s, w), session=s) == {"block": False, "warnings": ["자주검사 작성 중 — 확정 필요"]}
        i = make_insp(s, w, act_of(s, itp, 20), no="QI-T-QPP01", mode="자주", stage="종물", items=("VT",), result_seq=880001)
        ps.point_complete(run_seq=run_of(s, itp, 20, "자체", w).run_seq, insp_seq=i.insp_seq, session=s)
        st = pan.panel_state(_ctx(s, w), session=s)
        assert st["can_proc_done"] is True and st["block_codes"] == [] and st["progress"]["done"] == 1
        assert PANELS["QI_POINT"].linked_count(880001) == 1


def test_failed_self_check_blocks(db):  # 7.10 ①: 판정이 합격이어야 한다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QPP-002")
        make_flow_itp(s, plan)
        make_insp(s, wos["P50"], None, no="QI-T-QPP02", mode="자주", stage="종물", judge="불합격", items=("VT",))
        st = pan.panel_state(_ctx(s, wos["P50"]), session=s)
        assert "QI_SELF_CHECK_MISSING" in st["block_codes"]


def test_get_point_view(db, pop_login):  # 5.1: 머리 줄(ITP·H 대기), 자주·순회 격자, ITP 포인트, 검사 항목(ERP 공정별검사항목), 버튼
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QPP-003")
        wo_seq = wos["P50"].wo_seq
    c = pop_login("190027")
    r = c.get(U, params={"wo": wo_seq})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["head"]["itp_ok"] is False and b["head"]["itp_label"] == "ITP 미확정" and b["points"] == []
    assert b["head"]["hold"]["waiting"] is True
    with db() as s:
        from mes.modules.wo.models import WoPlan

        make_flow_itp(s, s.get(WoPlan, plan.plan_seq))
    b = c.get(U, params={"wo": wo_seq}).json()
    assert b["head"]["itp_ok"] is True and b["head"]["hold"]["message"].startswith("H 포인트 대기")
    assert [g["mode"] for g in b["grid"]] == ["자주", "순회"] and b["grid"][0]["cells"]["종물"]["required"] is True
    assert b["grid"][0]["cells"]["종물"]["missing"] is True and b["grid"][1]["cells"]["초물"]["required"] is False
    assert [p["sort_no"] for p in b["points"]] == [10, 20, 40]
    assert any(i["insp_item_cd"] == "VT" and i["is_required"] and i["is_self"] for i in b["items"])
    assert b["buttons"]["request"]["enabled"] is True and b["buttons"]["witness"]["visible"] is False  # 반장: QI.REQ 있음, 대리 기록 없음
    assert b["state"]["block_codes"][0] == "QI_SELF_CHECK_MISSING"
    assert c.get(U, params={"wo": 99999999}).status_code == 404
