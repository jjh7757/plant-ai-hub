"""상태 변경 처리 `wo_set_status`(02 7.5절, 4.7절, 개요 4.2절) — 허락·거절 표 전부. 03 `result_exists`·05 `hold_check`는 가짜."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.pp import services as pp_s
from mes.modules.qi import services as qi_s
from mes.modules.wo import services as wo
from mes.modules.wo.models import WoStatusHist

from .helpers import crew_of, make_plan, make_wo, set_dispatched

CTX = {"src_kind": "POP", "result_no": "WR-T-0001", "worker_seq": 11, "term_seq": 22}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    state = {"exists": False, "waiting": False}
    monkeypatch.setattr(pp_s, "result_exists", lambda wo_seq, *, session=None: {
        "exists": state["exists"], "count": int(state["exists"]), "has_proc_done": False,
        "last_result_no": "WR-T-9" if state["exists"] else None, "last_work_date": None})
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {
        "waiting": state["waiting"], "points": [], "message": "ITP 미확정 ITP-T-1" if state["waiting"] else ""})
    return state


def _wo(s, status: str, **kw):
    plan = make_plan(s, "T-PLAN-ST")
    w = make_wo(s, plan, "T0000000200", "P50", status, **kw)
    if status not in ("접수",):
        set_dispatched(s, w, status=status)
    return w


ALLOWED = [("배분", "진행", "시작"), ("진행", "공정완료", "공정완료"), ("공정완료", "진행", "공정완료취소"), ("진행", "배분", "시작취소")]


@pytest.mark.parametrize("frm,to,event", ALLOWED)
def test_allowed_transitions_write_history(db, frm, to, event):  # 02 7.5 표, 4.7 사건, 개요 4.2의 네 전이
    with db() as s:
        w = _wo(s, frm)
        out = wo.wo_set_status(w.wo_seq, to, "사유 T", CTX, session=s)
        assert out == {"from": frm, "to": to}
        assert code_name(w.status) == to
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)).one()
        assert code_name(h.event_kind) == event and h.src_kind == "POP" and h.result_no == "WR-T-0001"
        assert h.worker_seq == 11 and h.term_seq == 22 and h.reason == "사유 T"
        assert code_name(h.from_status) == frm and code_name(h.to_status) == to
        if event == "시작":
            assert w.started_at is not None
        if event == "공정완료":
            assert w.proc_done_at is not None


def test_second_start_is_noop(db):  # 02 7.5 진행 → 진행: 아무것도 바꾸지 않고 참
    with db() as s:
        w = _wo(s, "진행")
        assert wo.wo_set_status(w.wo_seq, "진행", None, CTX, session=s) == {"from": "진행", "to": "진행"}
        assert s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)).first() is None


def test_started_at_kept_on_restart(db):  # 02 7.5 첫 진행이면 started_at
    with db() as s:
        w = _wo(s, "배분")
        wo.wo_set_status(w.wo_seq, "진행", None, CTX, session=s)
        first = w.started_at
        wo.wo_set_status(w.wo_seq, "배분", None, CTX, session=s)
        wo.wo_set_status(w.wo_seq, code("2501", "진행", session=s), None, {**CTX, "at": first.replace(year=2030)}, session=s)
        assert w.started_at == first  # 코드값으로도 받는다


@pytest.mark.parametrize("frm,to,code_", [
    ("완료", "진행", "done_by_erp"), ("완료", "배분", "done_by_erp"), ("완료", "공정완료", "done_by_erp"),
    ("접수", "진행", "bad_transition"), ("접수", "배분", "bad_transition"), ("배분", "공정완료", "bad_transition"),
    ("배분", "접수", "bad_transition"), ("진행", "완료", "bad_transition"), ("진행", "취소", "bad_transition"),
    ("공정완료", "배분", "bad_transition"), ("공정완료", "완료", "bad_transition"), ("취소", "진행", "bad_transition"),
    ("배분", "배분", "bad_transition"),
])
def test_rejected_transitions(db, frm, to, code_):  # 02 7.5 그 밖 → bad_transition, 완료에서 → done_by_erp
    with db() as s:
        w = _wo(s, frm)
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, to, None, CTX, session=s)
        assert e.value.code == code_ and code_name(w.status) == frm


def test_start_rejected_with_can_start_detail(db, fakes):  # 02 7.5 배분 → 진행: wo_can_start가 거짓이면 cannot_start + 사유 코드
    with db() as s:
        w = _wo(s, "배분")
        w.is_stopped = True
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, "진행", None, CTX, session=s)
        assert e.value.code == "cannot_start" and e.value.detail["code"] == "stopped"
        w.is_stopped = False
        fakes["waiting"] = True
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, "진행", None, CTX, session=s)
        assert e.value.detail["code"] == "hold_wait" and "ITP 미확정" in e.value.message
        fakes["waiting"] = False
        other = crew_of(s, "WC151-A").crew_seq
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, "진행", None, {**CTX, "crew_seq": other}, session=s)
        assert e.value.detail["code"] == "other_crew"


def test_proc_done_blocked_when_stopped(db):  # 02 7.5 진행 → 공정완료: 중단 표시면 stopped
    with db() as s:
        w = _wo(s, "진행")
        w.is_stopped = True
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, "공정완료", None, CTX, session=s)
        assert e.value.code == "stopped"


def test_cancel_start_blocked_by_results(db, fakes):  # 02 7.5 진행 → 배분: 03 result_exists가 참이면 result_exists
    with db() as s:
        w = _wo(s, "진행")
        fakes["exists"] = True
        with pytest.raises(wo.WoReject) as e:
            wo.wo_set_status(w.wo_seq, "배분", None, CTX, session=s)
        assert e.value.code == "result_exists" and e.value.detail["last_result_no"] == "WR-T-9"
        assert code_name(w.status) == "진행"


def test_default_src_and_plan_dates(db):  # 02 7.5: 출처 기본 POP
    with db() as s:
        w = _wo(s, "배분")
        wo.wo_set_status(w.wo_seq, "진행", None, {}, session=s)
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)).one()
        assert h.src_kind == "POP" and w.plan_start == date(2027, 1, 20)
