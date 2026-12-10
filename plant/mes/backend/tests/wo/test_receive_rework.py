"""IF-MES-08 재작업지시 받는 처리(02 7.4절)와 재작업지시의 취소(7.3절). 05 `ncr_rework_linked`·04 `joint_cancel_repair`는 가짜."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.ifm.models import IfOutbox
from mes.modules.ifm.services import state_cd
from mes.modules.nc import services as nc_s
from mes.modules.nc.services import NcReject
from mes.modules.wd import services as wd_s
from mes.modules.wo.models import WoRecvLog, WoStatusHist
from mes.modules.wo.services import wo_siblings

from .helpers import erp_body, nt_items, recv, rework_body, send_wo, set_dispatched, status_of, wo_by_no


@pytest.fixture()
def ncr(monkeypatch):
    calls = []

    def fake(ncr_no, wo_seq, *, session=None):
        calls.append((ncr_no, wo_seq))
        return {"ncr_seq": 77}

    monkeypatch.setattr(nc_s, "ncr_rework_linked", fake)
    return calls


def _orig(erp_call, db, crew="WC150-A"):
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000002", proc_cd="P70", step_no=20, is_last_proc=True, wc_cd="WC170")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), crew, status="완료")


def test_rework_linked_to_ncr(erp_call, db, ncr):  # 02 7.4: 원작업지시의 계획 아래, 순서는 rework_step, 05 연결, WO-REWORK
    _orig(erp_call, db)
    r = recv(erp_call, "T00000091", rework=True, plan_no="T-PLN-0001")
    assert r.json()["processed"] == 1
    with db() as s:
        w, o = wo_by_no(s, "T00000091"), wo_by_no(s, "T00000001")
        assert code_name(w.status) == "접수" and code_name(w.work_kind) == "재작업"
        assert w.orig_wo_seq == o.wo_seq and w.plan_seq == o.plan_seq and w.step_no is None and w.rework_step == 10
        assert w.ncr_no == "NCR-T-0001" and w.ncr_seq == 77 and ncr == [("NCR-T-0001", w.wo_seq)]
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)).one()
        assert code_name(h.event_kind) == "재작업수신" and "NCR-T-0001" in h.reason
        lg = s.scalars(select(WoRecvLog).where(WoRecvLog.erp_wo_no == "T00000091")).one()
        assert lg.if_no == "IF-MES-08" and lg.recv_kinds == "재작업지시" and code_name(lg.result) == "반영"
        assert [x["erp_wo_no"] for x in wo_siblings(o.plan_seq, session=s)] == ["T00000001", "T00000091", "T00000002"]
        items = nt_items(s, "WO-REWORK")
        assert items and all(i.merge_key == "NCR:NCR-T-0001" for i in items)


def test_plan_no_differs_uses_orig_plan(erp_call, db, ncr):  # 02 7.4 생산계획: 다르면 원작업지시의 것으로, 경고
    _orig(erp_call, db)
    r = recv(erp_call, "T00000091", rework=True, plan_no="T-PLN-0999")
    assert any("원작업지시의 T-PLN-0001로 저장" in x for x in r.json()["warnings"])


@pytest.mark.parametrize("code_,err", [("not_found", "ncr_not_found"), ("bad_state", "ncr_state")])
def test_ncr_rejection_rolls_back(erp_call, db, monkeypatch, code_, err):  # 02 7.4 부적합 오류 → 422, 전체 되돌림
    _orig(erp_call, db)

    def fake(ncr_no, wo_seq, *, session=None):
        raise NcReject(code_, "부적합 상태가 맞지 않습니다" if code_ == "bad_state" else "")

    monkeypatch.setattr(nc_s, "ncr_rework_linked", fake)
    r = send_wo(erp_call, rework_body("T00000091"), rework=True)
    assert r.status_code == 422 and r.json()["code"] == err
    with db() as s:
        assert wo_by_no(s, "T00000091") is None
        lg = s.scalars(select(WoRecvLog).where(WoRecvLog.erp_wo_no == "T00000091")).one()
        assert code_name(lg.result) == "거부" and lg.err_code == err


def test_no_ncr_no_warns(erp_call, db, ncr):  # 02 7.4 원부적합 없음(불량 실적에서 만든 재작업지시)
    _orig(erp_call, db)
    r = recv(erp_call, "T00000091", rework=True, ncr_no=None)
    assert "원부적합 없음" in r.json()["warnings"] and ncr == []
    with db() as s:
        assert all(i.merge_key is None for i in nt_items(s, "WO-REWORK"))


def test_ncr_link_real_not_found(erp_call, db):  # 05 ncr_rework_linked 구현(2026-12-10): 없는 원부적합이면 진짜 처리가 not_found → 422 ncr_not_found
    _orig(erp_call, db)
    r = send_wo(erp_call, rework_body("T00000091"), rework=True)
    assert r.status_code == 422 and r.json()["code"] == "ncr_not_found"
    with db() as s:
        assert wo_by_no(s, "T00000091") is None


def test_invalid_rework_kind_and_orig(erp_call, db, ncr):  # 02 7.4 형식: 작업구분 재작업, 원작업지시번호 필수
    _orig(erp_call, db)
    b = rework_body("T00000091")
    b["work_kind"] = erp_body()["work_kind"]  # 생산계획
    r = send_wo(erp_call, b, rework=True)
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    b2 = rework_body("T00000092", orig_wo_no=None)
    assert send_wo(erp_call, b2, rework=True).json()["code"] == "invalid_body"


def test_orig_canceled_422(erp_call, db, ncr):  # 02 7.4 원작업지시가 취소면 422 canceled_wo
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2, status="취소")
    r = send_wo(erp_call, rework_body("T00000091"), rework=True)
    assert r.status_code == 422 and r.json()["code"] == "canceled_wo"


def test_orig_missing_held_then_released(erp_call, db, ncr):  # 02 7.4 원작업지시 없음 → 보류, 원작업지시 수신 뒤 풀림
    from tests.md.recv_util import run_dispatch

    r = send_wo(erp_call, rework_body("T00000091"), rework=True)
    assert r.json()["held"] == 1
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-08")).one()
        assert ob.hold_reason == "작업지시 없음 T00000001"
    recv(erp_call, "T00000001")
    run_dispatch()
    with db() as s:
        assert status_of(s, "T00000091") == "접수" and ncr


def test_if02_of_rework_before_08_then_applied(erp_call, db, ncr):  # 02 7.1 ④, 4.4: 먼저 온 IF-MES-02는 08 뒤 다시 처리
    from tests.md.recv_util import run_dispatch

    _orig(erp_call, db)
    b = erp_body("T00000091", 2, work_kind="재작업", step_no=10, is_stopped=True)  # 08(순번 1)보다 먼저 온 중단 통지
    assert send_wo(erp_call, b).json()["held"] == 1
    recv(erp_call, "T00000091", 1, rework=True)
    run_dispatch()
    with db() as s:
        w = wo_by_no(s, "T00000091")
        assert w.is_stopped is True and w.last_seq_no == 2
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02", IfOutbox.if_key == "T00000091")).one()
        assert ob.state == state_cd("성공")


def test_same_number_again_compares_values(erp_call, db, ncr):  # 02 7.4 이미 있는 번호: 7.2 값 비교
    _orig(erp_call, db)
    recv(erp_call, "T00000091", 1, rework=True)
    recv(erp_call, "T00000091", 2, rework=True, wo_qty="2")
    with db() as s:
        lg = list(s.scalars(select(WoRecvLog).where(WoRecvLog.erp_wo_no == "T00000091").order_by(WoRecvLog.recv_seq)))[-1]
        assert lg.recv_kinds == "변경" and len(ncr) == 1


def test_rework_cancel_calls_joint_cancel_repair(erp_call, db, ncr, monkeypatch):  # 02 7.3 재작업지시의 취소 → 04
    calls = []
    monkeypatch.setattr(wd_s, "joint_cancel_repair",
                        lambda repair_seq, reason, *, rework_wo_seq=None, session=None:
                        calls.append((repair_seq, reason, rework_wo_seq)) or {"ok": True, "canceled": 1})
    _orig(erp_call, db)
    recv(erp_call, "T00000091", 1, rework=True)
    recv(erp_call, "T00000091", 2, work_kind="재작업", status="취소")
    with db() as s:
        w = wo_by_no(s, "T00000091")
        assert code_name(w.status) == "취소" and calls == [(None, "재작업지시 취소", w.wo_seq)]


def test_rework_cancel_rejected_when_repair_started(erp_call, db, ncr, monkeypatch):  # 02 7.3: 04 repair_started → 409
    monkeypatch.setattr(wd_s, "joint_cancel_repair",
                        lambda repair_seq, reason, *, rework_wo_seq=None, session=None:
                        {"ok": False, "code": "repair_started", "message": "보수 기록 있음"})
    _orig(erp_call, db)
    recv(erp_call, "T00000091", 1, rework=True)
    r = send_wo(erp_call, erp_body("T00000091", 2, work_kind="재작업", status="취소"))
    assert r.status_code == 409 and r.json()["code"] == "result_exists" and "보수 기록 있음" in r.json()["message"]
    with db() as s:
        assert status_of(s, "T00000091") == "접수"
