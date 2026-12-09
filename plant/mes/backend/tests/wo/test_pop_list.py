"""POP 작업 목록 `wo_list_for_pop`과 시작 판정 `wo_can_start`(02 7.9절, 8.4절). 05 `hold_check`는 가짜(또는 미구현)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from plant_common import clock
from plant_common.codes import code

from mes.modules.qi import services as qi_s
from mes.modules.wo import services as wo

from .helpers import crew_of, make_assign, make_plan, make_wo, set_dispatched

D = date(2027, 1, 18)


@pytest.fixture()
def hold(monkeypatch):
    state = {"waiting": set()}
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {
        "waiting": wo_seq in state["waiting"], "points": [],
        "message": "ITP 미확정 ITP-T-1" if wo_seq in state["waiting"] else ""})
    return state


@pytest.mark.parametrize("status,stopped,crew,code_", [
    ("취소", True, None, "canceled"), ("완료", True, None, "done"), ("접수", True, None, "not_dispatched"),
    ("공정완료", True, None, "proc_done"), ("배분", True, "WC151-A", "stopped"), ("진행", False, "WC151-A", "other_crew"),
])
def test_can_start_order(db, hold, status, stopped, crew, code_):  # 02 7.9 표: 차례대로 보고 처음 걸린 것
    with db() as s:
        w = make_wo(s, make_plan(s, "T-PLAN-POP"), "T0000000300", "P50", status, is_stopped=stopped)
        if status != "접수":
            set_dispatched(s, w, status=status)
        r = wo.wo_can_start(w.wo_seq, crew_of(s, crew).crew_seq if crew else None, session=s)
        assert r["ok"] is False and r["code"] == code_ and r["message"]


def test_can_start_hold_wait_and_ok_warnings(db, hold):  # 02 7.9 순서 7 hold_wait, 막지 않는 경고
    with db() as s:
        w = make_wo(s, make_plan(s, "T-PLAN-POP"), "T0000000301", "P50")
        set_dispatched(s, w, start=date(2027, 1, 20), end=date(2027, 1, 22))
        crew = w.crew_seq
        hold["waiting"].add(w.wo_seq)
        r = wo.wo_can_start(w.wo_seq, crew, session=s)
        assert r == {"ok": False, "code": "hold_wait", "message": "ITP 미확정 ITP-T-1", "warn": None}
        hold["waiting"].clear()
        with clock.freeze(datetime(2027, 1, 18, 9, 0)):
            r = wo.wo_can_start(w.wo_seq, crew, session=s)
            assert r["ok"] is True and r["code"] is None and "예정 시작 전" in r["warn"]
        with clock.freeze(datetime(2027, 1, 23, 9, 0)):
            assert "시작늦음 3일" in wo.wo_can_start(w.wo_seq, session=s)["warn"]
        w.status = code("2501", "진행", session=s)
        with clock.freeze(datetime(2027, 1, 21, 9, 0)):
            assert wo.wo_can_start(w.wo_seq, crew, session=s) == {"ok": True, "code": None, "message": "", "warn": None}


def test_can_start_hold_not_implemented_warns(db, monkeypatch):  # 05 hold_check가 NotImplementedError → 막지 않고 경고(02는 05 구현 여부에 흔들리지 않는다)
    def not_impl(wo_seq, *, session=None):
        raise NotImplementedError("05 hold_check")

    monkeypatch.setattr(qi_s, "hold_check", not_impl)
    with db() as s:
        w = make_wo(s, make_plan(s, "T-PLAN-POP"), "T0000000302", "P50")
        set_dispatched(s, w, status="진행")
        r = wo.wo_can_start(w.wo_seq, session=s)
        assert r["ok"] is True and "H 포인트 판정 미구현(05)" in r["warn"]


def test_list_for_pop_scope_order_and_fields(db, hold, make_worker):  # 02 7.9 대상·순서·다른 작업반·돌려주는 값
    wk = make_worker("TWO-POP1", name="시험용접사")
    with db() as s:
        plan = make_plan(s, "T-PLAN-POP")
        a = set_dispatched(s, make_wo(s, plan, "T0000000311", "P50"), start=date(2027, 1, 25), end=date(2027, 1, 26), sort_no=20)
        b = set_dispatched(s, make_wo(s, plan, "T0000000312", "P50"), start=date(2027, 1, 19), end=date(2027, 1, 20), sort_no=10)
        c = set_dispatched(s, make_wo(s, plan, "T0000000313", "P50"), start=date(2027, 1, 26), end=date(2027, 1, 27),
                           sort_no=5)  # d + 8일 → 빠짐
        d = set_dispatched(s, make_wo(s, plan, "T0000000314", "P50"), status="진행", start=date(2027, 1, 1), end=date(2027, 1, 30),
                           sort_no=30)
        e = set_dispatched(s, make_wo(s, plan, "T0000000315", "P50"), status="공정완료", sort_no=40)
        set_dispatched(s, make_wo(s, plan, "T0000000316", "P50"), status="완료", sort_no=1)
        set_dispatched(s, make_wo(s, plan, "T0000000317", "P50"), "WC151-A", sort_no=1)  # 다른 작업반
        rw = make_wo(s, plan, "T0000000318", "P50", step_no=None, rework_step=10, orig_wo_seq=a.wo_seq, ncr_no="NCR-T-5",
                     work_kind=code("6011", "재작업", session=s), is_stopped=True)
        set_dispatched(s, rw, start=date(2027, 1, 20), end=date(2027, 1, 21), sort_no=None)
        make_assign(s, b, wk, lead=True)
        hold["waiting"].add(e.wo_seq)
        crew = crew_of(s, "WC150-A").crew_seq
        rows = [r for r in wo.wo_list_for_pop(crew, D, session=s) if r["erp_wo_no"].startswith("T00000003")]
        assert [r["erp_wo_no"] for r in rows] == ["T0000000312", "T0000000311", "T0000000314", "T0000000315", "T0000000318"]
        assert c.wo_seq not in {r["wo_seq"] for r in rows}
        rb = rows[0]
        assert rb["status_name"] == "배분" and rb["start_ok"] is True and rb["proc_cd"] == "P50" and rb["step_no"] == 10
        assert rb["item_group"].startswith("P50") and rb["item_group"].endswith("· 10") and rb["route_name"]
        assert rb["plan_seq"] == plan.plan_seq and rb["erp_plan_no"] == "T-PLAN-POP" and rb["drawing_no"] == "T-DWG-1"
        assert rb["assignees"][0]["worker_name"] == "시험용접사" and rb["disp_name"].endswith("시험 호기품")
        assert rb["late_name"] == "정상" and rb["hold_wait"] is False
        re_ = rows[-1]
        assert re_["is_rework"] is True and re_["ncr_no"] == "NCR-T-5" and re_["start_code"] == "stopped"
        assert "중단" in re_["remark_text"] and "재작업 NCR-T-5" in re_["remark_text"] and "재작업 10" in re_["item_group"]
        assert rows[3]["status_name"] == "공정완료" and rows[3]["start_code"] == "proc_done"
        assert rows[2]["late_name"] == "정상" and d.wo_seq == rows[2]["wo_seq"]
        assert wo.wo_list_for_pop(crew_of(s, "WC151-A").crew_seq, D, session=s)[0]["erp_wo_no"] == "T0000000317"
        with_dt = wo.wo_list_for_pop(crew, datetime(2027, 1, 19, 8, 0), session=s)  # 날짜시각도 받는다(d + 7 = 01-26 → c 포함)
        assert c.wo_seq in {r["wo_seq"] for r in with_dt}
