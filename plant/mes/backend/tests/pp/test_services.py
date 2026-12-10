"""03 POP 실적(pp)이 다른 문서에 주는 처리 검사(9.9절): `result_exists`·`pp_result_get`·`pp_results_of_wo`·`@pop_panel`과 서명.
`pp_force_close`·`pp_save_result`·`pp_open_result`·`pp_day_summary`의 본문 시험은 `test_start.py` 등(2026-12-09 구현)."""

from __future__ import annotations

import inspect
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdCrew, MdWorkcenter
from mes.modules.pp import services as pp
from mes.modules.pp.models import PpResult, PpResultWorker, PpStop

from ..wo.helpers import NOW, make_plan, make_wo


def _result(s, wo, result_no: str, status: str = "종료", *, start=NOW, proc_done: bool = False, **kw) -> PpResult:
    crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    wc = s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == "WC150")).one()
    values = dict(result_no=result_no, plant_seq=wo.plant_seq, wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
                  item_seq=wo.item_seq, wc_seq=wc.wc_seq, crew_seq=crew.crew_seq, term_seq=None, work_date=start.date(),
                  status=code("3501", status, session=s), start_at=start, end_at=start.replace(hour=start.hour + 2),
                  worker_cnt=2, labor_hr=Decimal("4"), rep_worker_seq=1, prod_qty=Decimal("1"), good_qty=Decimal("1"),
                  bad_qty=Decimal("0"), is_proc_done=proc_done, prod_lot_seq=1, lot_no="T-LOT-01", started_by=1,
                  last_activity_at=start, src_kind="POP", sec_grade=wo.sec_grade, data_origin=wo.data_origin)
    values.update(kw)
    r = PpResult(**values)
    s.add(r)
    s.flush()
    return r


def test_result_exists(db):  # 03 9.9 result_exists
    with db() as s:
        plan = make_plan(s, "T-PLAN-1001")
        wo = make_wo(s, plan, "T0000001001", "P50", "진행")
        none = pp.result_exists(wo.wo_seq, session=s)
        assert none == {"exists": False, "count": 0, "has_proc_done": False, "last_result_no": None, "last_work_date": None}
        _result(s, wo, "WRT202701180001", "종료", start=datetime(2027, 1, 18, 8, 0))
        _result(s, wo, "WRT202701180002", "취소", start=datetime(2027, 1, 18, 12, 0), is_proc_done=True)  # 취소는 세지 않는다
        r = pp.result_exists(wo.wo_seq, session=s)
        assert r["exists"] and r["count"] == 1 and r["has_proc_done"] is False and r["last_result_no"] == "WRT202701180001"
        _result(s, wo, "WRT202701190001", "작업중", start=datetime(2027, 1, 19, 8, 0), end_at=None)  # 작업중(수량 0 포함)도 센다
        r = pp.result_exists(wo.wo_seq, session=s)
        assert r["count"] == 2 and r["last_result_no"] == "WRT202701190001" and r["last_work_date"] == date(2027, 1, 19)
        assert r["has_proc_done"] is False  # 공정완료는 종료된 실적만
        _result(s, wo, "WRT202701200001", "종료", start=datetime(2027, 1, 20, 8, 0), proc_done=True)
        assert pp.result_exists(wo.wo_seq, session=s)["has_proc_done"] is True


def test_pp_result_get_with_workers_and_stops(db, make_worker):  # 03 9.9 pp_result_get
    wk = make_worker("TPW1", name="시험실적작업자")
    with db() as s:
        plan = make_plan(s, "T-PLAN-1002")
        wo = make_wo(s, plan, "T0000001002", "P50", "진행")
        r = _result(s, wo, "WRT202701180003", "종료", close_kind=code("3502", "정상", session=s))
        s.add(PpResultWorker(result_seq=r.result_seq, serl=1, worker_seq=wk, role=code("2506", "용접사", session=s), is_rep=True,
                             other_crew=False, from_at=NOW, added_by=wk))
        s.add(PpStop(result_seq=r.result_seq, wo_seq=wo.wo_seq, crew_seq=r.crew_seq, term_seq=1,
                     stop_reason=code("3504", "검사대기", session=s), from_at=NOW, stop_min=10, started_by=wk))
        s.flush()
        a = pp.pp_result_get(r.result_seq, session=s)
        assert a["result_no"] == "WRT202701180003" and a["status_name"] == "종료" and a["close_kind_name"] == "정상"
        assert a["erp_wo_no"] == "T0000001002" and a["good_qty"] == Decimal("1")
        assert [(w["worker_name"], w["role_name"], w["is_rep"]) for w in a["workers"]] == [("시험실적작업자", "용접사", True)]
        assert a["workers"][0]["emp_no"] and [p["stop_reason_name"] for p in a["stops"]] == ["검사대기"]
        b = pp.pp_result_get("WRT202701180003", session=s)  # str = 실적번호
        assert b["result_seq"] == r.result_seq
        assert pp.pp_result_get("NONE", session=s) is None and pp.pp_result_get(999999, session=s) is None


def test_pp_results_of_wo_includes_canceled(db):  # 03 9.9 pp_results_of_wo
    with db() as s:
        plan = make_plan(s, "T-PLAN-1003")
        wo = make_wo(s, plan, "T0000001003", "P50", "진행")
        _result(s, wo, "WRT202701190002", "종료", start=datetime(2027, 1, 19, 8, 0), proc_done=True)
        _result(s, wo, "WRT202701180004", "취소", start=datetime(2027, 1, 18, 8, 0))
        rows = pp.pp_results_of_wo(wo.wo_seq, session=s)
        assert [r["result_no"] for r in rows] == ["WRT202701180004", "WRT202701190002"]  # 시작 순
        assert [r["status_name"] for r in rows] == ["취소", "종료"] and rows[1]["is_proc_done"] is True
        assert rows[1]["worker_cnt"] == 2 and rows[1]["labor_hr"] == Decimal("4") and rows[1]["work_date"] == date(2027, 1, 19)
        assert pp.pp_results_of_wo(999999, session=s) == []


# ---------------------------------------------------------------- @pop_panel (5.2절)


@pytest.fixture()
def clean_panels():
    saved = dict(pp.PANELS)
    yield
    pp.PANELS.clear()
    pp.PANELS.update(saved)


def _panel_obj():
    class Panel:
        @staticmethod
        def state(ctx):
            return {"can_save": True, "can_proc_done": True, "block_codes": [], "messages": [], "progress": None,
                    "pending_input": False, "selection": None}

        @staticmethod
        def on_close(ctx):
            return None

        @staticmethod
        def linked_count(result_seq):
            return 3

    return Panel


def test_pop_panel_registers_three_handlers(clean_panels):  # 03 5.2
    panel = pp.pop_panel("TX_PANEL", "작업조건", "09")(_panel_obj())
    spec = pp.get_panel("TX_PANEL")
    assert spec is pp.PANELS["TX_PANEL"] and spec.slot == "작업조건" and spec.owner_doc == "09" and spec.impl is panel
    assert spec.state({})["can_proc_done"] is True and spec.on_close({}) is None and spec.linked_count(7) == 3
    assert pp.get_panel("TX_NONE") is None


def test_pop_panel_slot_by_code_and_validation(clean_panels):  # 03 5.2, 3508
    pp.pop_panel("TX_Q", "3508002", "09")(_panel_obj())
    assert pp.PANELS["TX_Q"].slot == "품질검사"
    with pytest.raises(ValueError):
        pp.pop_panel("TX_BAD", "기타자리", "09")
    class Incomplete:
        @staticmethod
        def state(ctx):
            return {}
    with pytest.raises(TypeError, match="on_close"):
        pp.pop_panel("TX_INC", "작업조건", "09")(Incomplete)
    assert "TX_INC" not in pp.PANELS


def test_pop_panel_duplicate_code_rejected(clean_panels):  # 같은 패널코드를 다른 곳에서 다시 등록하지 못한다
    class PanelA:
        state = staticmethod(lambda ctx: {})
        on_close = staticmethod(lambda ctx: None)
        linked_count = staticmethod(lambda r: 0)

    class PanelB(PanelA):
        pass

    pp.pop_panel("TX_DUP", "작업조건", "09")(PanelA)
    with pytest.raises(ValueError, match="TX_DUP"):
        pp.pop_panel("TX_DUP", "작업조건", "09")(PanelB)  # 다른 곳(이름이 다른 객체)
    pp.pop_panel("TX_DUP", "작업조건", "09")(PanelA)  # 같은 객체를 다시 장식(모듈 다시 불러오기)은 허용
    assert pp.PANELS["TX_DUP"].impl is PanelA


def test_pop_panel_works_on_module_like_object(clean_panels):  # 모듈·인스턴스도 장식 대상이 된다
    from types import SimpleNamespace

    obj = SimpleNamespace(state=lambda ctx: {}, on_close=lambda ctx: None, linked_count=lambda r: 0)
    pp.pop_panel("TX_NS", "품질검사", "09")(obj)
    assert pp.PANELS["TX_NS"].linked_count(1) == 0


# ---------------------------------------------------------------- 구현한 처리의 빈 경우 (본문 시험은 test_start.py 등)


def test_implemented_empty_cases(db):  # 03 9.9: 열린 실적이 없으면 0·None, 없는 동작은 거절
    with db() as s:
        plan = make_plan(s, "T-PLAN-1009")
        wo = make_wo(s, plan, "T0000001009", "P50", "진행")
        assert pp.pp_force_close(wo.wo_seq, NOW, "ERP 중단", session=s) == 0
        assert pp.pp_open_result(wo.wo_seq, 1, 1, session=s) is None
        with pytest.raises(pp.PpReject) as e:
            pp.pp_save_result("없는동작", {"src_kind": "POP"}, {}, session=s)
        assert e.value.code == "bad_value"
        crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
        sm = pp.pp_day_summary(crew.crew_seq, date(2027, 1, 18), session=s)
        assert sm["result_cnt"] == 0 and sm["open_cnt"] == 0 and sm["labor_hr"] == Decimal("0")


def test_pp_reject_carries_code():  # 03 7.7: 거절은 예외(code)로 낸다
    e = pp.PpReject("not_open", "이미 종료된 실적입니다")
    assert e.code == "not_open" and e.detail == {}


def test_signature_names_and_args():  # 03 9.9 표의 이름·인자 이름·순서
    def params(fn):
        return [p for p in inspect.signature(fn).parameters if p != "session"]

    assert params(pp.result_exists) == ["wo_seq"] and params(pp.pp_force_close) == ["wo_seq", "at", "reason"]
    assert params(pp.pp_save_result) == ["op", "ctx", "data"] and params(pp.pp_open_result) == ["wo_seq", "worker_seq", "term_seq"]
    assert params(pp.pp_result_get) == ["result_seq"] and params(pp.pp_results_of_wo) == ["wo_seq"]
    assert params(pp.pp_day_summary) == ["crew_seq", "d"] and params(pp.pop_panel) == ["panel_cd", "slot", "owner_doc"]
