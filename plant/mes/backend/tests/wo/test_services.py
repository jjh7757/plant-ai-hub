"""02 작업지시가 다른 문서에 주는 처리 검사(9.5절). 읽기 처리는 구현했고, 상태 전이·판정은 서명만 있다(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdItem, MdWorker
from mes.modules.wo import services as wo

from .helpers import make_assign, make_plan, make_wo, wc_and_crew


def test_wo_get_by_seq_and_no(db):  # 02 9.5 wo_get
    with db() as s:
        plan = make_plan(s)
        w0 = make_wo(s, plan, "T0000000001", "P50", "배분")
        wc, crew = wc_and_crew(s)
        w0.disp_wc_seq, w0.crew_seq, w0.plan_start, w0.plan_end = wc.wc_seq, crew.crew_seq, date(2027, 1, 18), date(2027, 1, 20)
        w0.plan_shift = code("2505", "주간", session=s)
        w = make_wo(s, plan, "T0000000002", "P70", "접수", is_last_proc=True, orig_wo_seq=w0.wo_seq, ncr_no="NCR-T-1",
                    rework_step=1, step_no=None, work_kind=code("6011", "재작업", session=s))
        s.flush()
        a = wo.wo_get(w0.wo_seq, session=s)
        assert a["erp_wo_no"] == "T0000000001" and a["status_name"] == "배분" and a["is_stopped"] is False
        assert a["proc_cd"] == "P50" and a["proc_name"] and a["item_no"] and a["item_name"] and a["routing_cd"]
        assert a["erp_plan_no"] == "T-PLAN-0001" and a["pjt_name"] == "시험 프로젝트" and a["cust_name"] == "시험 매출처"
        assert a["unit_name"] == "시험 호기품" and a["drawing_no"] == "T-DWG-1"
        assert a["disp_wc_cd"] == "WC150" and a["crew_cd"] == "WC150-A" and a["plan_shift_name"] == "주간"
        assert a["plan_start"] == date(2027, 1, 18) and a["wo_qty"] == Decimal("2") and a["unit_cd"] == "EA"
        b = wo.wo_get("T0000000002", session=s)  # str = 작업지시번호
        assert b["wo_seq"] == w.wo_seq and b["is_last_proc"] is True and b["orig_erp_wo_no"] == "T0000000001"
        assert b["orig_wo_seq"] == w0.wo_seq and b["ncr_no"] == "NCR-T-1" and b["work_kind_name"] == "재작업"
        assert b["disp_wc_cd"] is None and b["crew_cd"] is None
        assert wo.wo_get(999999, session=s) is None and wo.wo_get("NOPE", session=s) is None and wo.wo_get(None, session=s) is None


def test_wo_plan_get(db):  # 02 9.5 wo_plan_get
    with db() as s:
        plan = make_plan(s, "T-PLAN-0002")
        a = wo.wo_plan_get(plan.plan_seq, session=s)
        assert a["erp_plan_no"] == "T-PLAN-0002" and a["pjt_name"] == "시험 프로젝트" and a["unit_due_date"] == date(2027, 3, 1)
        assert a["wbs_no"] == "T-W1" and a["wbs_name"] == "시험 WBS" and a["drawing_no"] == "T-DWG-1" and a["plan_qty"] == Decimal("2")
        item = s.get(MdItem, a["item_seq"])
        assert a["item_no"] == item.item_no and a["routing_cd"]
        assert wo.wo_plan_get("T-PLAN-0002", session=s)["plan_seq"] == plan.plan_seq
        assert wo.wo_plan_get("T-NONE", session=s) is None and wo.wo_plan_get(999999, session=s) is None


def test_wo_siblings_order(db):  # 02 9.5 wo_siblings: 공정 순서대로, 재작업지시는 원작업지시 뒤
    with db() as s:
        plan = make_plan(s, "T-PLAN-0003")
        w70 = make_wo(s, plan, "T0000000072", "P70", step_no=20)
        w50 = make_wo(s, plan, "T0000000071", "P50", step_no=10, status="진행")
        rw = make_wo(s, plan, "T0000000073", "P50", step_no=None, rework_step=1, orig_wo_seq=w50.wo_seq,
                     work_kind=code("6011", "재작업", session=s))
        other = make_plan(s, "T-PLAN-0004")
        make_wo(s, other, "T0000000079", "P10")
        rows = wo.wo_siblings(plan.plan_seq, session=s)
        assert [r["erp_wo_no"] for r in rows] == ["T0000000071", "T0000000073", "T0000000072"]
        assert rows[0]["status_name"] == "진행" and rows[0]["proc_cd"] == "P50" and rows[0]["step_no"] == 10
        assert rows[1]["work_kind_name"] == "재작업" and rows[1]["orig_wo_seq"] == w50.wo_seq and rows[1]["rework_step"] == 1
        assert rows[2]["wo_seq"] == w70.wo_seq and rows[2]["is_stopped"] is False and rows[2]["disp_wc_cd"] is None
        assert wo.wo_siblings(999999, session=s) == [] and rw.wo_seq


def test_wo_assignees_excludes_released(db, make_worker):  # 02 9.5 wo_assignees: 해제는 뺀다
    ws = [make_worker(f"TWA{i}", name=f"시험작업자{i}") for i in range(3)]
    with db() as s:
        plan = make_plan(s, "T-PLAN-0005")
        w = make_wo(s, plan, "T0000000081", "P50", "배분")
        make_assign(s, w, ws[0], "용접사")
        make_assign(s, w, ws[1], "작업자", lead=True, check=None)
        make_assign(s, w, ws[2], "용접사", "해제")
        rows = wo.wo_assignees(w.wo_seq, session=s)
        assert [r["worker_name"] for r in rows] == ["시험작업자1", "시험작업자0"]  # 대표 먼저
        assert rows[0]["emp_no"] == s.get(MdWorker, ws[1]).emp_no and rows[0]["role_name"] == "작업자" and rows[0]["is_lead"] is True
        assert rows[1]["assign_status_name"] == "배정" and rows[1]["check_result_name"] == "허용"
        only = wo.wo_assignees(w.wo_seq, "용접사", session=s)
        assert [r["worker_seq"] for r in only] == [ws[0]]
        assert [r["worker_seq"] for r in wo.wo_assignees(w.wo_seq, code("2506", "용접사", session=s), session=s)] == [ws[0]]


def test_wo_open_count_by_routing(db):  # 02 9.5 wo_open_count_by_routing: 배분·진행·공정완료
    with db() as s:
        plan = make_plan(s, "T-PLAN-0006")
        before = wo.wo_open_count_by_routing(plan.routing_seq, session=s)
        for i, st in enumerate(["접수", "배분", "진행", "공정완료", "완료", "취소"]):
            make_wo(s, plan, f"T000000009{i}", "P50", st)
        assert wo.wo_open_count_by_routing(plan.routing_seq, session=s) == before + 3


@pytest.mark.parametrize("status,d,kind,days", [
    ("배분", date(2027, 1, 19), "시작늦음", 1), ("배분", date(2027, 1, 18), "정상", 0), ("배분", date(2027, 1, 22), "종료늦음", 2),
    ("진행", date(2027, 1, 22), "종료늦음", 2), ("진행", date(2027, 1, 19), "정상", 0),  # 진행은 시작늦음이 없다
    ("접수", date(2027, 2, 1), "정상", 0), ("공정완료", date(2027, 2, 1), "정상", 0), ("취소", date(2027, 2, 1), "정상", 0),
])
def test_wo_late_of(db, status, d, kind, days):  # 02 7.10
    with db() as s:
        plan = make_plan(s, "T-PLAN-0007")
        w = make_wo(s, plan, "T0000000100", "P50", status, plan_start=date(2027, 1, 18), plan_end=date(2027, 1, 20))
        r = wo.wo_late_of(w.wo_seq, d, session=s)
        assert r["late_name"] == kind and r["days"] == days and r["late_kind"] == code("2510", kind, session=s)
        assert wo.wo_late_of(999999, d, session=s) is None


def test_wo_rework_of(db):  # 02 9.5 wo_rework_of
    with db() as s:
        plan = make_plan(s, "T-PLAN-0008")
        orig = make_wo(s, plan, "T0000000111", "P70", "공정완료")
        r1 = make_wo(s, plan, "T0000000112", "P50", "배분", step_no=None, rework_step=1, orig_wo_seq=orig.wo_seq, ncr_no="NCR-T-9",
                     plan_start=date(2027, 1, 19), plan_end=date(2027, 1, 21))
        rows = wo.wo_rework_of(orig.wo_seq, session=s)
        assert [(x["wo_seq"], x["erp_wo_no"], x["ncr_no"], x["status_name"]) for x in rows] == [(r1.wo_seq, "T0000000112", "NCR-T-9", "배분")]
        assert rows[0]["plan_start"] == date(2027, 1, 19) and rows[0]["plan_end"] == date(2027, 1, 21)
        assert wo.wo_rework_of(r1.wo_seq, session=s) == []


# ---------------------------------------------------------------- 판정·상태 전이(구현함. 자세한 시험은 test_status·test_pop_list)


def test_not_found_outputs(db):  # 02 9.5: 없는 작업지시 — 목록은 빈 것, 판정은 not_found, 상태 변경은 WoReject(not_found)
    with db() as s:
        assert wo.wo_list_for_pop(999999, date(2027, 1, 18), session=s) == []
        assert wo.wo_can_start(999999, session=s)["code"] == "not_found"
        assert wo.wo_can_start(999999, 2, session=s)["ok"] is False
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(999999, "진행", "시작", {"src_kind": "POP"}, session=s)
        assert e.value.code == "not_found"


def test_wo_reject_carries_code():  # 02 7.5: 거절은 예외(code)로 낸다
    e = wo.WoReject("cannot_start", "시작할 수 없습니다", {"code": "stopped"})
    assert e.code == "cannot_start" and e.detail == {"code": "stopped"} and "cannot_start" in str(e)


def test_signature_names_and_args():  # 02 9.5 표의 이름·인자 이름·순서
    import inspect

    def params(fn):
        return [p for p in inspect.signature(fn).parameters if p != "session"]

    assert params(wo.wo_get) == ["wo_seq"] and params(wo.wo_plan_get) == ["plan_seq"] and params(wo.wo_siblings) == ["plan_seq"]
    assert params(wo.wo_list_for_pop) == ["crew_seq", "d"] and params(wo.wo_can_start) == ["wo_seq", "crew_seq"]
    assert params(wo.wo_set_status) == ["wo_seq", "to_status", "reason", "ctx"] and params(wo.wo_assignees) == ["wo_seq", "role"]
    assert params(wo.wo_open_count_by_routing) == ["routing_seq"] and params(wo.wo_late_of) == ["wo_seq", "d"]
    assert params(wo.wo_rework_of) == ["wo_seq"]
    assert all(inspect.signature(getattr(wo, n)).parameters["session"].kind is inspect.Parameter.KEYWORD_ONLY
               for n in wo.__all__ if n.startswith("wo_"))
