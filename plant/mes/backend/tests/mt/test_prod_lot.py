"""03 7.17절 생산 Lot: 첫 실적 시작 때 `생산계획번호-01`, 같은 계획의 다른 작업지시는 같은 Lot, 마지막 공정의 공정완료 → 완성·생산입고 대상,
공정완료가 풀리면 대상취소·생산중, 사내제작품 투입 → 상위투입, 7.8절 실적 취소 때 투입 되돌림."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.mt.models import MtIssue, MtProdLot
from mes.modules.mt.services import MtReject, mt_input_add, prod_lot_of

from ..pp.helpers import FOREMAN, at, freeze, outbox, pctx, result, save, setup_wo, start, worker_seq
from ..pp.scr import quiet_panels  # noqa: F401  04·05 패널이 공정완료를 막지 않게
from .util import receive_tag

PJT = dict(pjt_no="HRS-260302-001", unit_no="2")


@pytest.fixture(autouse=True)
def _no_hold(quiet_panels, monkeypatch):
    from mes.modules.qi import services as qi_s
    from mes.modules.wd import services as wd_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    monkeypatch.setattr(wd_s, "wo_weld_done", lambda wo_seq, *, session=None: {"done": True, "welded": 1, "total": 1, "pending_joints": [],
                                                                                "message": ""})


def _lot(db, plan):
    with db() as s:
        lot = s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan)).one()
        s.expunge(lot)
        return lot


def test_lot_created_on_first_start(db):  # 03 7.17 번호·만드는 때, 9.9 prod_lot_of(create=False)의 예정 번호
    freeze(at(9))
    fm = worker_seq(db, FOREMAN)
    wo1, plan = setup_wo(db, "TPL00001", proc="P50")
    wo2, _ = setup_wo(db, "TPL00002", proc="P70", last=True, plan_seq=plan)
    with db() as s:
        assert prod_lot_of(plan, session=s) == {"prod_lot_seq": None, "lot_no": "TP-PL-TPL00001-01", "pending": True}
    r1 = start(db, wo1, fm)["result_seq"]
    lot = _lot(db, plan)
    assert lot.lot_no == "TP-PL-TPL00001-01" and lot.is_default and lot.last_wo_seq == wo2 and lot.qty == Decimal("2")
    save(db, "종료", pctx(fm), {"result_seq": r1})
    r2 = start(db, wo2, fm)["result_seq"]
    assert result(db, r2)["lot_no"] == lot.lot_no  # 실적의 LotNo = 그 계획의 생산 LotNo(7.1)


def test_done_and_undo(db):  # 03 7.17 완성·생산입고 대상, 대상취소(정정으로 공정완료 끔)
    freeze(at(9))
    fm = worker_seq(db, FOREMAN)
    wo, plan = setup_wo(db, "TPL00011", proc="P70", last=True)
    r = start(db, wo, fm)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    lot = _lot(db, plan)
    assert code_name(lot.status) == "완성" and lot.done_result_seq == r and lot.in_target_seq_no == 1
    save(db, "정정", pctx(fm), {"result_seq": r, "is_proc_done": False, "reason": "판정 남음"})
    lot = _lot(db, plan)
    assert code_name(lot.status) == "생산중" and lot.done_result_seq is None and lot.in_target_seq_no == 2
    no = result(db, r)["result_no"]
    assert [o["body"]["target_kind"] for o in outbox(db, "IF-MES-05", no, states=("대기", "취소"))] == ["대상", "대상취소"]


def test_own_made_input(db):  # 03 7.16 사내제작 하위 품목: 완성된 생산 Lot의 출고 통지 → 상위 작업지시 투입 → 상위투입, 취소하면 완성
    freeze(at(9))
    fm = worker_seq(db, FOREMAN)
    sub, plan = setup_wo(db, "TPL00021", proc="P70", last=True)
    r = start(db, sub, fm)["result_seq"]
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    lot = _lot(db, plan)
    up, _ = setup_wo(db, "TPL00022", proc="P40", **PJT)
    ru = start(db, up, fm)["result_seq"]
    with db() as s:
        e = None
        try:
            mt_input_add(ru, {"prod_lot_seq": lot.prod_lot_seq}, None, {"worker_seq": fm}, session=s)
        except MtReject as ex:
            e = ex
        assert e is not None and e.code == "not_issued"  # ERP에서 출고되지 않은 생산 Lot
    iss, _t, _n = receive_tag(db, "TOL0000021", qty="1", worker=fm, verified=False)
    with db() as s:
        i = s.get(MtIssue, iss)
        i.prod_lot_seq, i.recv_kind, i.lot_no = lot.prod_lot_seq, code("3518", "사내제작품", session=s), lot.lot_no
    with db() as s:
        seq = mt_input_add(ru, {"prod_lot_seq": lot.prod_lot_seq}, None, {"worker_seq": fm}, session=s)
    got = _lot(db, plan)
    assert code_name(got.status) == "상위투입" and got.used_input_seq == seq and got.used_wo_seq == up
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": ru})
    save(db, "취소", pctx(fm), {"result_seq": ru, "reason": "잘못 투입"})  # 7.8 취소: 투입도 함께 취소(송신 없음)
    assert code_name(_lot(db, plan).status) == "완성"
