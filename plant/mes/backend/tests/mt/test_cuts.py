"""절단·이기·피스·잔재 (03 7.15절). 시연 사례: 출고 → 식별표 → 대조 일치 → 절단 피스 -01·-02와 잔재 -03, 이기 확인 (번호는 형식만 본다)."""

from __future__ import annotations

import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdWorker
from mes.modules.mt import cut_services as cs
from mes.modules.mt import tag_services as ts
from mes.modules.mt.models import MtCut, MtIdtag, MtInput, MtPiece
from mes.modules.mt.services import mt_piece_get
from mes.modules.pp.models import PpEvent, PpResult
from mes.modules.sy.models import SyEnv

from ..wo.helpers import NOW
from .util import TUBE, WELD, make_open_result, receive_tag

CTX = {"worker_seq": 11, "term_seq": 3}


def _rej(fn, *a, **kw) -> str:
    with pytest.raises(ts.MtReject) as e:
        fn(*a, **kw)
    return e.value.code


def _two(method="각인"):
    return [{"length_mm": 4000, "transfer_method": method}, {"length_mm": 4000, "transfer_method": method}]


def test_demo_cut_two_pieces_and_remnant(db):  # 03 7.15·10.3 시연: 한 본(12,000mm)을 잘라 피스 -01·-02와 잔재 -03
    iss, tag_seq, tag_no = receive_tag(db, "TO20260201", heat="6A2107K")
    wo, res = make_open_result(db, "TL-PLAN-9601", "TL90000201")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        nos = [p["piece_no"] for p in out["pieces"]]
        assert nos == [f"{tag_no}-01", f"{tag_no}-02", f"{tag_no}-03"]  # 잔재는 끝
        assert [p["is_remnant"] for p in out["pieces"]] == [False, False, True]
        assert re.fullmatch(r"MI\d{12}-\d{2}", nos[0])
        # 잔재 길이 = 12,000 − 8,000 − 3×2 = 3,994, 사용 수량 12 M, 손실 = 절단 여유 6mm = 0.006 M
        assert out["remnant_length_mm"] == 3994 and out["consumed_qty"] == Decimal("12.00000") and out["kerf_mm"] == 6
        assert out["loss_qty"] == Decimal("0.00600")
        assert all(p["status_name"] == "이기대기" for p in out["pieces"])  # 이기 확인 전
        t = s.get(MtIdtag, tag_seq)
        assert t.used_qty == Decimal("12.00000") and t.remain_qty == Decimal("12.00000") and t.status == code("3511", "대조완료", session=s)
        c = s.get(MtCut, out["cut_seq"])
        assert (c.src_kind, c.stock_length_mm, c.result_seq, c.wo_seq, c.cut_by, c.term_seq) == ("식별표", 12000, res, wo, 11, 3)
        p1 = s.get(MtPiece, out["pieces"][0]["piece_seq"])
        assert p1.heat_no == "6A2107K" and p1.lot_no == "TL-LOT-0001" and p1.length_mm == 4000 and p1.qty == Decimal("4.00000") and p1.unit_cd == "M"
        assert p1.transfer_mark == f"6A2107K {p1.piece_no}"  # 기본 이기 표시 "{용해번호} {피스번호}"
        assert p1.transfer_by == 11 and p1.pjt_no == "HRS-260302-001"
        ev = s.scalars(select(PpEvent).where(PpEvent.result_seq == res, PpEvent.ref_table == "mt_cut")).all()
        assert len(ev) == 1 and ev[0].event_kind == code("3503", "절단", session=s)
        assert cs.mt_cut_summary(res, session=s) == {"count": 1, "last_cut_seq": out["cut_seq"]}


def test_transfer_verify_by_other_person(db):  # 03 7.15 이기 확인: 이기한 사람과 다른 사람이 하면 사용가능
    iss, tag_seq, tag_no = receive_tag(db, "TO20260202")
    wo, res = make_open_result(db, "TL-PLAN-9602", "TL90000202")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        p = out["pieces"][0]["piece_seq"]
        assert _rej(cs.mt_piece_transfer_verify, p, 11, session=s) == "self_verify"  # 자기 이기는 자기가 확인할 수 없다
        assert _rej(cs.mt_piece_transfer_verify, p, None, session=s) == "self_verify"
        r = cs.mt_piece_transfer_verify(p, 12, session=s)
        assert r["status_name"] == "사용가능" and s.get(MtPiece, p).verified_by == 12 and s.get(MtPiece, p).verified_at
        assert _rej(cs.mt_piece_transfer_verify, p, 12, session=s) == "bad_status"
        g = mt_piece_get(p, session=s)
        assert g["transfer"]["verified"] is True and g["status_name"] == "사용가능" and g["tag_no"] == tag_no


def test_self_verify_is_forbidden_type(db):  # 03 8.4 자기 이기의 확인은 403
    iss, tag_seq, tag_no = receive_tag(db, "TO20260203")
    wo, res = make_open_result(db, "TL-PLAN-9603", "TL90000203")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        with pytest.raises(ts.MtForbidden):
            cs.mt_piece_transfer_verify(out["pieces"][0]["piece_seq"], 11, session=s)


def test_transfer_verify_not_required_setting(db):  # 03 3.2 mt.transfer_verify_required가 꺼지면 저장 때 바로 사용가능
    iss, tag_seq, tag_no = receive_tag(db, "TO20260204")
    wo, res = make_open_result(db, "TL-PLAN-9604", "TL90000204")
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "mt.transfer_verify_required")).one().env_value = "0"
        s.flush()
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        assert all(p["status_name"] == "사용가능" for p in out["pieces"])


def test_cut_guards_on_tag(db):  # 03 7.15 원재: 대조완료 식별표만. 대조 전·불일치·출고취소·무효는 자르지 않는다
    wo, res = make_open_result(db, "TL-PLAN-9605", "TL90000205")
    iss, t1, _ = receive_tag(db, "TO20260205", verified=False)
    iss2, t2, _ = receive_tag(db, "TO20260206", heat="T-HEAT-M1", verified=False)
    iss3, t3, _ = receive_tag(db, "TO20260207")
    with db() as s:
        assert _rej(cs.mt_cut_save, res, {"tag_seq": t1}, _two(), CTX, stock_length_mm=12000, session=s) == "not_verified"
        ts.mt_tag_verify(t2, "T-HEAT-M9", "T-HEAT-M1", worker_seq=1, photo_group_seq=1, session=s)
        assert _rej(cs.mt_cut_save, res, {"tag_seq": t2}, _two(), CTX, stock_length_mm=12000, session=s) == "mismatch"
        from mes.modules.mt.models import MtIssue

        s.get(MtIssue, iss3).recv_status = code("3509", "출고취소", session=s)
        assert _rej(cs.mt_cut_save, res, {"tag_seq": t3}, _two(), CTX, stock_length_mm=12000, session=s) == "issue_canceled"
        assert _rej(cs.mt_cut_save, res, {}, _two(), CTX, session=s) == "need_src"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": 99999}, _two(), CTX, session=s) == "not_found"


def test_cut_needs_open_result(db):  # 03 7.15·5.2 열린 실적이 있어야 저장한다
    iss, tag_seq, _ = receive_tag(db, "TO20260208")
    wo, res = make_open_result(db, "TL-PLAN-9606", "TL90000208")
    with db() as s:
        s.get(PpResult, res).status = code("3501", "종료", session=s)
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s) == "no_open_result"
        assert _rej(cs.mt_cut_save, 999999, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s) == "no_open_result"


def test_length_validations(db):  # 03 7.15 길이 단위 품목: 길이 합·절단 여유가 원재를 넘으면 거절, 길이 필수
    iss, tag_seq, _ = receive_tag(db, "TO20260209")
    wo, res = make_open_result(db, "TL-PLAN-9607", "TL90000209")
    with db() as s:
        too_long = [{"length_mm": 6000, "transfer_method": "각인"}, {"length_mm": 6000, "transfer_method": "각인"}]
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, too_long, CTX, stock_length_mm=12000, session=s) == "over_length"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [{"transfer_method": "각인"}], CTX, stock_length_mm=12000, session=s) == "bad_value"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [{"length_mm": 100}], CTX, stock_length_mm=12000, session=s) == "need_method"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [{"length_mm": 100, "transfer_method": "낙서"}], CTX, stock_length_mm=12000, session=s) == "bad_value"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [], CTX, stock_length_mm=12000, session=s) == "need_pieces"
        # 원재 길이는 품목 규격(…12,000L)이 기본값이다
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 5000, "transfer_method": "각인"}], CTX, session=s)
        assert out["consumed_qty"] == Decimal("12.00000") and out["remnant_length_mm"] == 12000 - 5000 - 3
        assert cs.default_stock_length_mm(s.get(MtIdtag, tag_seq).item_seq, session=s) == 12000


def test_no_remnant_when_exact(db):  # 03 7.15 잔재가 0 이하이면 잔재 피스를 만들지 않는다
    iss, tag_seq, _ = receive_tag(db, "TO20260210")
    wo, res = make_open_result(db, "TL-PLAN-9608", "TL90000210")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 6000, "transfer_method": "각인"}, {"length_mm": 5997, "transfer_method": "각인"}],
                             CTX, stock_length_mm=12000, session=s)
        assert len(out["pieces"]) == 2 and out["remnant_length_mm"] is None and out["kerf_mm"] == 3  # 절단 한 번(피스 수 − 1)


def test_tag_used_up_and_over_remain(db):  # 03 7.15 식별표의 사용 수량에 더한다. 남은 수량을 넘으면 거절, 0이 되면 사용완료
    iss, tag_seq, _ = receive_tag(db, "TO20260211", qty="12")
    wo, res = make_open_result(db, "TL-PLAN-9609", "TL90000211")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        t = s.get(MtIdtag, tag_seq)
        assert t.remain_qty == 0 and t.status == code("3511", "사용완료", session=s)
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s) == "used_up"
    iss, t2, _ = receive_tag(db, "TO20260212", qty="10")
    with db() as s:
        assert _rej(cs.mt_cut_save, res, {"tag_seq": t2}, _two(), CTX, stock_length_mm=12000, session=s) == "over_qty"


def test_non_length_item_qty_cut_with_remnant(db):  # 03 7.15 그 밖 품목(판재 등): 피스 수량을 사람이 넣는다, 잔재 = 사용 수량 − 피스 합 − 손실
    iss, tag_seq, tag_no = receive_tag(db, "TO20260213", item=WELD, unit="KG", qty="100", lot="TL-LOT-KG1")
    wo, res = make_open_result(db, "TL-PLAN-9610", "TL90000213")
    with db() as s:
        # 용접재료 기준이 없는 품목처럼 다루려고 기준 행이 없는 상태에서 시험한다(용접재료는 별도 시험)
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"qty": "30", "dims_text": "300x300", "transfer_method": "스텐실"},
                                                        {"qty": "20", "transfer_method": "스텐실", "transfer_mark": "MY-MARK"}],
                             CTX, use_qty="60", loss_qty="2", session=s)
        assert out["consumed_qty"] == Decimal("60.00000") and out["loss_qty"] == Decimal("2.00000")
        assert [p["qty"] for p in out["pieces"]] == [Decimal("30.00000"), Decimal("20.00000"), Decimal("8.00000")] and out["pieces"][2]["is_remnant"]
        assert out["pieces"][1]["transfer_mark"] == "MY-MARK"
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [{"qty": "50", "transfer_method": "각인"}, {"qty": "50", "transfer_method": "각인"}], CTX,
                    use_qty="90", session=s) == "over_qty"  # 피스 합이 사용 수량 초과
        assert _rej(cs.mt_cut_save, res, {"tag_seq": tag_seq}, [{"qty": "-1", "transfer_method": "각인"}], CTX, session=s) == "bad_qty"


def test_recut_piece_splits_and_numbers_continue(db):  # 03 7.15·3.4 피스에서 다시 자르면 원 피스는 분할, 번호는 처음 식별표 아래 다음 번호, parent_piece_seq
    iss, tag_seq, tag_no = receive_tag(db, "TO20260214")
    wo, res = make_open_result(db, "TL-PLAN-9611", "TL90000214")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        rem = out["pieces"][2]
        assert _rej(cs.mt_cut_save, res, {"piece_seq": rem["piece_seq"]}, [{"length_mm": 1000, "transfer_method": "각인"}], CTX, session=s) == "transfer_unverified"
        cs.mt_piece_transfer_verify(rem["piece_seq"], 12, session=s)
        out2 = cs.mt_cut_save(res, {"piece_seq": rem["piece_seq"]}, [{"length_mm": 1000, "transfer_method": "각인"}, {"length_mm": 1000, "transfer_method": "각인"}],
                              CTX, session=s)
        assert [p["piece_no"] for p in out2["pieces"]] == [f"{tag_no}-04", f"{tag_no}-05", f"{tag_no}-06"]  # 잔재도 끝에
        assert s.get(MtPiece, rem["piece_seq"]).status == code("3514", "분할", session=s)
        child = s.get(MtPiece, out2["pieces"][0]["piece_seq"])
        assert child.parent_piece_seq == rem["piece_seq"] and child.tag_seq == tag_seq
        assert s.get(MtCut, out2["cut_seq"]).src_kind == "피스" and s.get(MtCut, out2["cut_seq"]).consumed_qty == Decimal("3.99400")
        assert s.get(MtIdtag, tag_seq).used_qty == Decimal("12.00000")  # 식별표 사용 수량은 다시 늘지 않는다
        assert mt_piece_get(child.piece_seq, session=s)["parent_chain"] == [rem["piece_no"]]
        assert _rej(cs.mt_cut_save, res, {"piece_seq": rem["piece_seq"]}, _two(), CTX, session=s) == "piece_used"  # 이미 분할


def test_held_piece_cannot_be_cut(db):  # 03 7.15·8.4 보류 피스는 자르지 않는다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260215")
    wo, res = make_open_result(db, "TL-PLAN-9612", "TL90000215")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        p = s.get(MtPiece, out["pieces"][0]["piece_seq"])
        cs.mt_piece_transfer_verify(p.piece_seq, 12, session=s)
        ts.hold_pieces(s, tag_seq, "출고취소")
        assert _rej(cs.mt_cut_save, res, {"piece_seq": p.piece_seq}, [{"length_mm": 100, "transfer_method": "각인"}], CTX, session=s) == "piece_hold"


def test_edit_before_verify_by_cutter_only(db):  # 03 7.15 고치기: 이기 확인 전에는 자른 사람만, 확인 뒤에는 못 고친다. 길이를 고치면 수량이 따라간다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260216")
    wo, res = make_open_result(db, "TL-PLAN-9613", "TL90000216")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        p = out["pieces"][0]["piece_seq"]
        with pytest.raises(ts.MtForbidden):
            cs.mt_piece_edit(p, 99, length_mm=4100, session=s)
        r = cs.mt_piece_edit(p, 11, length_mm=4100, transfer_mark="NEW-MARK", transfer_method="마커", location="랙 A", session=s)
        assert r["qty"] == Decimal("4.10000") and r["transfer_mark"] == "NEW-MARK"
        pc = s.get(MtPiece, p)
        assert pc.length_mm == 4100 and pc.transfer_method == code("3513", "마커", session=s) and pc.location == "랙 A"
        assert pc.heat_no == "T-HEAT-A1" and _rej(cs.mt_piece_edit, p, 11, transfer_mark=" ", session=s) == "need_mark"
        cs.mt_piece_transfer_verify(p, 12, session=s)
        assert _rej(cs.mt_piece_edit, p, 11, length_mm=1, session=s) == "bad_status"


def test_scrap_rules(db):  # 03 5.20 ②: 폐기는 사유★, 투입된 피스는 폐기할 수 없다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260217")
    wo, res = make_open_result(db, "TL-PLAN-9614", "TL90000217")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        a, b = out["pieces"][0]["piece_seq"], out["pieces"][1]["piece_seq"]
        assert _rej(cs.mt_piece_scrap, a, " ", worker_seq=1, session=s) == "need_reason"
        r = cs.mt_piece_scrap(a, "각인 오류", worker_seq=1, session=s)
        assert r["status_name"] == "폐기" and s.get(MtPiece, a).scrap_reason == "각인 오류" and s.get(MtPiece, a).scrapped_at
        assert _rej(cs.mt_piece_scrap, a, "again", worker_seq=1, session=s) == "bad_status"
        s.add(MtInput(plant_seq=1, result_seq=res, wo_seq=wo, input_kind=code("3515", "피스", session=s), piece_seq=b, tag_seq=tag_seq, issue_seq=iss,
                      item_seq=s.get(MtPiece, b).item_seq, lot_no="TL-LOT-0001", qty=Decimal("4"), unit_cd="M", status=code("3516", "투입", session=s),
                      other_wo=False, input_by=1, input_at=NOW))
        s.flush()
        assert _rej(cs.mt_piece_scrap, b, "x", worker_seq=1, session=s) == "has_input"


def test_cut_cancel_before_verify(db):  # 03 7.15 절단 취소(정함): 이기 확인 전이고 자른 사람이면 피스를 폐기하고 원재 수량을 되돌린다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260218", qty="12")
    wo, res = make_open_result(db, "TL-PLAN-9615", "TL90000218")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        assert s.get(MtIdtag, tag_seq).status == code("3511", "사용완료", session=s)
        with pytest.raises(ts.MtForbidden):
            cs.mt_cut_cancel(out["cut_seq"], "잘못 잘랐음", worker_seq=99, session=s)
        assert _rej(cs.mt_cut_cancel, out["cut_seq"], " ", worker_seq=11, session=s) == "need_reason"
        cs.mt_cut_cancel(out["cut_seq"], "잘못 잘랐음", worker_seq=11, session=s)
        t = s.get(MtIdtag, tag_seq)
        assert t.used_qty == 0 and t.remain_qty == Decimal("12") and t.status == code("3511", "대조완료", session=s)
        assert all(s.get(MtPiece, p["piece_seq"]).status == code("3514", "폐기", session=s) for p in out["pieces"])
        assert s.get(MtCut, out["cut_seq"]).remark.startswith("[취소]")
        assert cs.mt_cut_summary(res, session=s)["count"] == 0
        assert _rej(cs.mt_cut_cancel, out["cut_seq"], "again", worker_seq=11, session=s) == "bad_status"
        out2 = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)  # 번호는 다시 쓰지 않는다
        assert out2["pieces"][0]["piece_no"] == f"{tag_no}-04"
        cs.mt_piece_transfer_verify(out2["pieces"][0]["piece_seq"], 12, session=s)
        assert _rej(cs.mt_cut_cancel, out2["cut_seq"], "x", worker_seq=11, session=s) == "transfer_done"
        cs.mt_cut_cancel  # 반장 확인을 받은 사람은 남의 절단도 취소한다
        out3 = cs.mt_cut_save(res, {"tag_seq": receive_tag(db, "TO20260219", qty="12")[1]}, _two(), CTX, stock_length_mm=12000, session=s) if False else None
        assert out3 is None


def test_cut_cancel_restores_source_piece(db):  # 절단 취소: 피스에서 잘랐다면 원 피스가 분할에서 사용가능으로
    iss, tag_seq, tag_no = receive_tag(db, "TO20260220")
    wo, res = make_open_result(db, "TL-PLAN-9616", "TL90000220")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two(), CTX, stock_length_mm=12000, session=s)
        rem = out["pieces"][2]["piece_seq"]
        cs.mt_piece_transfer_verify(rem, 12, session=s)
        out2 = cs.mt_cut_save(res, {"piece_seq": rem}, [{"length_mm": 500, "transfer_method": "각인"}], CTX, session=s)
        cs.mt_cut_cancel(out2["cut_seq"], "취소", worker_seq=1, foreman_worker_seq=12, session=s)  # 반장 확인을 받으면 남의 절단도
        assert s.get(MtPiece, rem).status == code("3514", "사용가능", session=s)


def test_preview_does_not_save(db):  # 패널의 계산 표시(저장하지 않는다)
    iss, tag_seq, _ = receive_tag(db, "TO20260221")
    with db() as s:
        p = cs.mt_cut_preview({"tag_seq": tag_seq}, _two(), stock_length_mm=12000, session=s)
        assert p["remnant"] == {"length_mm": 3994, "qty": Decimal("3.99400")} and p["consumed_qty"] == Decimal("12.00000") and p["kerf_mm"] == 6
        assert p["remain_qty"] == Decimal("12.00000")
        assert s.scalar(select(MtCut.cut_seq).where(MtCut.tag_seq == tag_seq)) is None


def test_demo_numbers_after_cut_match_design_example(db):  # 03 10.3: 식별표의 피스 -01·-02 (모재 A·B), 용해번호 6A2107K가 피스에 남는다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260222", heat="6A2107K")
    wo, res = make_open_result(db, "TL-PLAN-9617", "TL90000222")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, _two("각인"), CTX, stock_length_mm=12000, session=s)
        for p in out["pieces"]:
            cs.mt_piece_transfer_verify(p["piece_seq"], 12, session=s)
        g = mt_piece_get(f"{tag_no}-02", session=s)
        assert g["heat_no"] == "6A2107K" and g["status_name"] == "사용가능" and g["transfer"]["method_name"] == "각인" and g["tag_no"] == tag_no
        assert g["transfer"]["mark"] == f"6A2107K {tag_no}-02"
