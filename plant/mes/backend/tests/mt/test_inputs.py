"""03 7.16절 자재투입(`mt_input_add`)·투입 취소·계보(`mt_lineage_input`)와 8.4절 투입 막기(출고 안 됨·대조 전·불일치·보류·출고취소·
다른 프로젝트·이기 확인 전·용접재료·정지 중)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from plant_common.codes import code, code_name

from mes.modules.mt import cut_services as cs
from mes.modules.mt import input_services as mi
from mes.modules.mt import tag_services as ts
from mes.modules.mt.models import MtIdtag, MtIssue, MtPiece
from mes.modules.mt.services import MtReject, mt_input_add, mt_lineage_input
from mes.modules.pp import result_services as rs

from ..pp.helpers import FOREMAN, at, events, freeze, pctx, save, setup_wo, start, worker_seq
from .util import WELD, receive_tag

pytestmark = pytest.mark.usefixtures("no_hold")

PJT = dict(pjt_no="HRS-260302-001", unit_no="2")


@pytest.fixture()
def no_hold(monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


def _weld_item(db) -> None:
    """용접재료 기준(04 `wd_consumable`)에 시험 용접재료 품목을 둔다(test_tags.py와 같은 방식)."""
    from mes.modules.md.models import MdItem
    from mes.modules.sy.models import SyCode
    from mes.modules.wd.models import WdConsumable
    from sqlalchemy import select

    with db() as s:
        it = s.scalars(select(MdItem).where(MdItem.item_no == WELD)).one()
        if s.scalar(select(WdConsumable.cons_seq).where(WdConsumable.item_seq == it.item_seq)) is None:
            form = s.scalar(select(SyCode.code_cd).where(SyCode.major_cd == "4511").order_by(SyCode.code_cd).limit(1))
            s.add(WdConsumable(item_seq=it.item_seq, sfa_spec="5.18", aws_class="ER70S-2", f_no="6", form=form, dia_mm=Decimal("2.4"),
                               processes="GTAW"))


def _open(db, wo_no, **kw):
    freeze(at(9))
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, wo_no, **{**PJT, **kw})
    r = start(db, wo, fm)["result_seq"]
    return fm, wo, r


def _add(db, r, src, qty, w, **ctx):
    with db() as s:
        return mt_input_add(r, src, qty, {"worker_seq": w, **ctx}, session=s)


def _rej(db, r, src, qty, w, **ctx) -> MtReject:
    try:
        _add(db, r, src, qty, w, **ctx)
    except MtReject as e:
        return e
    raise AssertionError("거절되지 않았습니다")


def test_tag_input_and_cancel(db):  # 03 7.16 식별표: 수량 ≤ 남은 수량, 사용 수량 +, 0이면 사용완료, 투입 취소로 되돌림
    fm, wo, r = _open(db, "TPI00001")
    _i, t, tag_no = receive_tag(db, "TOI0000001", qty="10", worker=fm)
    assert _rej(db, r, {"tag_seq": t}, "11", fm).code == "over_qty"
    assert _rej(db, r, {"tag_seq": t}, "0", fm).code == "bad_qty"
    seq = _add(db, r, {"tag_seq": t}, "10", fm)
    with db() as s:
        tag = s.get(MtIdtag, t)
        assert tag.remain_qty == 0 and code_name(tag.status) == "사용완료"
    assert ("투입", f"식별표 {tag_no} 10M") in events(db, r)
    with db() as s:
        with pytest.raises(MtReject) as e:
            mi.input_cancel(seq, "", {"worker_seq": fm}, session=s)
        assert e.value.code == "need_reason"
        mi.input_cancel(seq, "잘못 투입", {"worker_seq": fm}, session=s)
        tag = s.get(MtIdtag, t)
        assert tag.remain_qty == 10 and code_name(tag.status) == "대조완료"
    with db() as s:
        lin = mt_lineage_input(wo, session=s)
    assert len(lin) == 1 and lin[0]["status_name"] == "취소" and lin[0]["tag_no"] == tag_no and lin[0]["heat_no"] == "T-HEAT-A1"


def test_piece_input_whole(db):  # 03 7.16 피스는 그 피스 전부, 이기 확인 전 막기(mt.transfer_verify_required)
    fm, wo, r = _open(db, "TPI00002")
    _i, t, _n = receive_tag(db, "TOI0000002", qty="12", worker=fm)
    x = worker_seq(db, "X250031")
    with db() as s:
        out = cs.mt_cut_save(r, {"tag_seq": t}, [{"length_mm": 3000, "transfer_method": "마커"}], {"worker_seq": x}, stock_length_mm=12000,
                             session=s)
    p = out["pieces"][0]["piece_seq"]
    assert _rej(db, r, {"piece_seq": p}, None, fm).code == "transfer_unverified"
    with db() as s:
        cs.mt_piece_transfer_verify(p, fm, session=s)
    seq = _add(db, r, {"piece_seq": p}, "999", fm)  # 수량은 보지 않는다
    with db() as s:
        piece = s.get(MtPiece, p)
        assert code_name(piece.status) == "투입"
        lin = mt_lineage_input(wo, session=s)
        assert lin[0]["qty"] == Decimal("3.00000") and lin[0]["input_kind_name"] == "피스" and lin[0]["piece_no"] == piece.piece_no
    assert _rej(db, r, {"piece_seq": p}, None, fm).code == "piece_used"  # 이미 투입
    with db() as s:
        mi.input_cancel(seq, "취소", {"worker_seq": fm}, session=s)
        assert code_name(s.get(MtPiece, p).status) == "사용가능"


def test_blocks(db):  # 03 8.4: 대조 전·불일치·용접재료·다른 프로젝트·출고취소·정지 중
    fm, wo, r = _open(db, "TPI00003")
    _i1, t_unv, _ = receive_tag(db, "TOI0000031", qty="5", worker=fm, verified=False)
    assert _rej(db, r, {"tag_seq": t_unv}, "1", fm).code == "not_verified"
    _i2, t_mis, _ = receive_tag(db, "TOI0000032", qty="5", worker=fm, verified=False)
    with db() as s:
        ts.mt_tag_verify(t_mis, "WRONG", "T-HEAT-A1", worker_seq=fm, photo_group_seq=1, session=s)
    assert _rej(db, r, {"tag_seq": t_mis}, "1", fm).code == "mismatch"
    _weld_item(db)
    _i3, t_weld, _ = receive_tag(db, "TOI0000033", qty="5", worker=fm, item=WELD, unit="KG", lot="TL-WELD-1")
    assert _rej(db, r, {"tag_seq": t_weld}, "1", fm).code == "consumable"
    i4, t_can, _ = receive_tag(db, "TOI0000034", qty="5", worker=fm)
    with db() as s:
        s.get(MtIssue, i4).recv_status = code("3509", "출고취소", session=s)
    assert _rej(db, r, {"tag_seq": t_can}, "1", fm).code == "issue_canceled"
    wo2, _ = setup_wo(db, "TPI00004")  # 프로젝트·호기가 다르다(T-PJT)
    r2 = start(db, wo2, worker_seq(db, "X250031"))["result_seq"]
    i5, t_ok, _ = receive_tag(db, "TOI0000035", qty="5", worker=fm)
    assert _rej(db, r2, {"tag_seq": t_ok}, "1", fm).code == "other_project"
    assert _rej(db, r, {}, "1", fm).code == "need_src"
    with db() as s:
        rs.stop_start(r, "자재대기", pctx(fm), session=s)
    assert _rej(db, r, {"tag_seq": t_ok}, "1", fm).code == "paused"


def test_other_wo_confirm(db):  # 03 7.16 작업지시 맞춤: 다른 작업지시 출고(같은 프로젝트·호기)는 경고 뒤 other_wo 표시, `막기`면 막음
    fm, wo, r = _open(db, "TPI00005")
    wo_other, _ = setup_wo(db, "TPI00006", **PJT)
    with db() as s:
        from mes.modules.wo.models import WoWorkorder

        other_no = s.get(WoWorkorder, wo_other).erp_wo_no
    iss, t, _ = receive_tag(db, "TOI0000051", qty="5", worker=fm)
    with db() as s:
        s.get(MtIssue, iss).wo_seq = wo_other
    e = _rej(db, r, {"tag_seq": t}, "1", fm)
    assert e.code == "other_wo" and e.detail["confirmable"] is True and e.detail["other_wo_no"] == other_no
    seq = _add(db, r, {"tag_seq": t}, "1", fm, confirm_other_wo=True)
    with db() as s:
        from mes.modules.mt.models import MtInput

        assert s.get(MtInput, seq).other_wo is True
    from ..pp.helpers import set_env

    set_env(db, "mt.other_wo_input", "막기")
    e = _rej(db, r, {"tag_seq": t}, "1", fm, confirm_other_wo=True)
    assert e.code == "other_wo" and e.detail["confirmable"] is False


def test_closed_today_only(db):  # 03 7.16 실적: 오늘 근무일에 종료한 실적에는 되고, 지난 날·취소 실적은 막는다
    fm, wo, r = _open(db, "TPI00007")
    _i, t, _ = receive_tag(db, "TOI0000071", qty="5", worker=fm)
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r})
    _add(db, r, {"tag_seq": t}, "1", fm)
    freeze(at(9, day=20))
    assert _rej(db, r, {"tag_seq": t}, "1", fm).code == "no_open_result"


def test_cancel_permission(db, pop_worker):  # 03 7.16 투입 취소: 같은 근무일의 자기 투입, 그 밖은 반장
    fm, wo, r = _open(db, "TPI00008")
    w = pop_worker("TPI0081")
    with db() as s:
        rs.worker_add(r, w, pctx(fm), session=s)
    _i, t, _ = receive_tag(db, "TOI0000081", qty="5", worker=fm)
    seq = _add(db, r, {"tag_seq": t}, "1", w)
    other = pop_worker("TPI0082")
    with db() as s:
        with pytest.raises(MtReject) as e:
            mi.input_cancel(seq, "x", {"worker_seq": other}, session=s)
        assert e.value.code == "need_foreman"
        mi.input_cancel(seq, "x", {"worker_seq": other, "foreman_worker_seq": fm}, session=s)


def test_candidates(db):  # 03 5.8 [투입할 수 있는 자재]: 이 작업지시·같은 프로젝트 출고, 용접재료는 빠진다, 막는 사유를 싣는다
    fm, wo, r = _open(db, "TPI00009")
    _a, t1, n1 = receive_tag(db, "TOI0000091", qty="5", worker=fm)
    _b, t2, n2 = receive_tag(db, "TOI0000092", qty="5", worker=fm, verified=False)
    _weld_item(db)
    receive_tag(db, "TOI0000093", qty="5", worker=fm, item=WELD, unit="KG", lot="TL-WELD-9")
    with db() as s:
        rows = [x for x in mi.candidates(wo, session=s) if x["erp_out_no"].startswith("TOI00000")]
    by = {x["tag_no"]: x for x in rows}
    assert by[n1]["can_input"] is True and by[n2]["can_input"] is False and by[n2]["block_code"] == "not_verified"
    assert all(x["item_no"] != WELD for x in rows)


def test_verify_before_input_off(db):  # 03 7.16 mt.verify_before_input을 끄면 대조 전(발행) 식별표도 투입한다. 불일치는 그래도 막는다
    from ..pp.helpers import set_env

    fm, wo, r = _open(db, "TPI00005")
    _i1, t_unv, _ = receive_tag(db, "TOI0000051", qty="5", worker=fm, verified=False)
    assert _rej(db, r, {"tag_seq": t_unv}, "1", fm).code == "not_verified"  # 기본(켬)
    set_env(db, "mt.verify_before_input", "0")
    _add(db, r, {"tag_seq": t_unv}, "1", fm)
    _i2, t_mis, _ = receive_tag(db, "TOI0000052", qty="5", worker=fm, verified=False)
    with db() as s:
        ts.mt_tag_verify(t_mis, "WRONG", "T-HEAT-A1", worker_seq=fm, photo_group_seq=1, session=s)
    assert _rej(db, r, {"tag_seq": t_mis}, "1", fm).code == "mismatch"
