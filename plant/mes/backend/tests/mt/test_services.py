"""03 자재(mt)가 다른 문서에 주는 처리 검사(9.9절): `mt_piece_get`·`mt_tag_get`·`prod_lot_of(create=False)`는 구현했고,
`mt_scan_resolve`는 03 자재 앞부분 묶음이 구현했고(`test_scan.py`), `prod_lot_of(create=True)`·`mt_lineage_input`·`mt_input_add`는 서명만 있다(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

import inspect
from datetime import date, datetime
from decimal import Decimal

import pytest

from plant_common.codes import code

from mes.modules.mt import services as mt
from mes.modules.mt.models import MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot

from ..wo.helpers import NOW, base, make_plan, make_wo
from ..pp.test_services import _result


def _issue(s, plan, out_no: str = "T-OUT-1", **kw) -> MtIssue:
    values = dict(plant_seq=plan.plant_seq, erp_out_no=out_no, erp_out_serl=1, out_kind=code("3510", "출고", session=s), seq_no=1,
                  out_date=date(2027, 1, 10), item_seq=plan.item_seq, lot_no="T-LOT-A", heat_no="T-HEAT-1", mill_cert_no="T-MC-1",
                  qty=Decimal("10"), unit_cd="EA", out_wh_cd="T-WH", sec_grade=plan.sec_grade, data_origin=plan.data_origin,
                  attach_group_seq=None, file_count=2, recv_kind=code("3518", "원자재", session=s),
                  recv_status=code("3509", "식별완료", session=s), first_recv_at=NOW, last_recv_at=NOW, if_request_id="TEST")
    values.update(kw)
    i = MtIssue(**values)
    s.add(i)
    s.flush()
    return i


def _tag(s, plan, issue, tag_no: str = "MIT202701100001", **kw) -> MtIdtag:
    values = dict(tag_no=tag_no, plant_seq=plan.plant_seq, issue_seq=issue.issue_seq, item_seq=plan.item_seq, lot_no="T-LOT-A",
                  heat_no="T-HEAT-1", mill_cert_no="T-MC-1", qty=Decimal("10"), unit_cd="EA", used_qty=Decimal("0"),
                  remain_qty=Decimal("10"), status=code("3511", "대조완료", session=s), pjt_no=plan.pjt_no, unit_no=plan.unit_no,
                  issued_by=1, issued_at=NOW, stamp_heat_no="T-HEAT-1", cert_heat_no="T-HEAT-1",
                  verify_result=code("3512", "일치", session=s), verified_by=2, verified_at=NOW, sec_grade=plan.sec_grade,
                  data_origin=plan.data_origin)
    values.update(kw)
    t = MtIdtag(**values)
    s.add(t)
    s.flush()
    return t


def _piece(s, plan, tag, piece_no: str, **kw) -> MtPiece:
    values = dict(piece_no=piece_no, plant_seq=plan.plant_seq, tag_seq=tag.tag_seq, cut_seq=1, item_seq=plan.item_seq,
                  lot_no="T-LOT-A", heat_no="T-HEAT-1", qty=Decimal("2"), unit_cd="EA", length_mm=1500, is_remnant=False,
                  status=code("3514", "사용가능", session=s), transfer_method=code("3513", "각인", session=s), transfer_mark="T-HEAT-1",
                  transfer_by=1, transfer_at=NOW, verified_by=2, verified_at=NOW, pjt_no=plan.pjt_no, unit_no=plan.unit_no)
    values.update(kw)
    p = MtPiece(**values)
    s.add(p)
    s.flush()
    return p


def test_mt_tag_get(db):  # 03 9.9 mt_tag_get
    with db() as s:
        plan = make_plan(s, "T-PLAN-2001")
        issue = _issue(s, plan)
        tag = _tag(s, plan, issue)
        a = mt.mt_tag_get(tag.tag_seq, session=s)
        assert a["tag_no"] == "MIT202701100001" and a["status_name"] == "대조완료" and a["item_no"] and a["remain_qty"] == Decimal("10")
        assert a["verify"] == {"erp_heat_no": "T-HEAT-1", "stamp_heat_no": "T-HEAT-1", "cert_heat_no": "T-HEAT-1",
                               "result": code("3512", "일치", session=s), "result_name": "일치", "verified_by": 2, "verified_at": NOW}
        assert a["issue"]["erp_out_no"] == "T-OUT-1" and a["issue"]["erp_out_serl"] == 1 and a["issue"]["recv_status_name"] == "식별완료"
        assert a["issue"]["mill_cert_no"] == "T-MC-1" and a["issue"]["file_count"] == 2
        assert mt.mt_tag_get("MIT202701100001", session=s)["tag_seq"] == tag.tag_seq  # str = 식별표 번호
        assert mt.mt_tag_get("NONE", session=s) is None and mt.mt_tag_get(999999, session=s) is None


def test_mt_piece_get_chain_transfer_and_input(db):  # 03 9.9 mt_piece_get
    with db() as s:
        plan = make_plan(s, "T-PLAN-2002")
        issue = _issue(s, plan, "T-OUT-2")
        tag = _tag(s, plan, issue, "MIT202701100002")
        root = _piece(s, plan, tag, "MIT202701100002-01", status=code("3514", "분할", session=s))
        mid = _piece(s, plan, tag, "MIT202701100002-02", parent_piece_seq=root.piece_seq, is_remnant=True)
        leaf = _piece(s, plan, tag, "MIT202701100002-03", parent_piece_seq=mid.piece_seq, verified_at=None, verified_by=None,
                      status=code("3514", "이기대기", session=s))
        wo = make_wo(s, plan, "T0000002001", "P50", "진행")
        res = _result(s, wo, "WRT202701180101", "작업중", end_at=None)
        s.add(MtInput(plant_seq=plan.plant_seq, result_seq=res.result_seq, wo_seq=wo.wo_seq, input_kind=code("3515", "피스", session=s),
                      tag_seq=tag.tag_seq, piece_seq=mid.piece_seq, issue_seq=issue.issue_seq, item_seq=plan.item_seq, lot_no="T-LOT-A",
                      qty=Decimal("2"), unit_cd="EA", status=code("3516", "투입", session=s), other_wo=False, input_by=1, input_at=NOW))
        s.flush()
        a = mt.mt_piece_get("MIT202701100002-02", session=s)  # str = 피스 번호
        assert a["piece_seq"] == mid.piece_seq and a["status_name"] == "사용가능" and a["is_remnant"] is True
        assert a["tag_no"] == "MIT202701100002" and a["mill_cert_no"] == "T-MC-1" and a["heat_no"] == "T-HEAT-1"
        assert a["parent_chain"] == ["MIT202701100002-01"] and a["length_mm"] == 1500
        assert a["transfer"] == {"method": code("3513", "각인", session=s), "method_name": "각인", "mark": "T-HEAT-1", "verified": True,
                                 "verified_by": 2, "verified_at": NOW}
        assert a["input"] == {"input_seq": a["input"]["input_seq"], "wo_seq": wo.wo_seq, "erp_wo_no": "T0000002001",
                              "result_seq": res.result_seq, "result_no": "WRT202701180101"}
        b = mt.mt_piece_get(leaf.piece_seq, session=s)
        assert b["parent_chain"] == ["MIT202701100002-02", "MIT202701100002-01"]  # 가까운 쪽부터
        assert b["transfer"]["verified"] is False and b["input"] is None and b["status_name"] == "이기대기"
        assert mt.mt_piece_get(root.piece_seq, session=s)["parent_chain"] == []
        assert mt.mt_piece_get("NONE", session=s) is None and mt.mt_piece_get(999999, session=s) is None


def test_mt_piece_get_ignores_canceled_input(db):  # 취소된 투입은 `input`에 나오지 않는다
    with db() as s:
        plan = make_plan(s, "T-PLAN-2003")
        issue = _issue(s, plan, "T-OUT-3")
        tag = _tag(s, plan, issue, "MIT202701100003")
        p = _piece(s, plan, tag, "MIT202701100003-01")
        wo = make_wo(s, plan, "T0000002002", "P50", "진행")
        res = _result(s, wo, "WRT202701180102", "작업중", end_at=None)
        s.add(MtInput(plant_seq=plan.plant_seq, result_seq=res.result_seq, wo_seq=wo.wo_seq, input_kind=code("3515", "피스", session=s),
                      piece_seq=p.piece_seq, issue_seq=issue.issue_seq, item_seq=plan.item_seq, lot_no="T-LOT-A", qty=Decimal("2"),
                      unit_cd="EA", status=code("3516", "취소", session=s), other_wo=False, input_by=1, input_at=NOW))
        s.flush()
        assert mt.mt_piece_get(p.piece_seq, session=s)["input"] is None


def test_prod_lot_of_without_create(db):  # 03 7.17 prod_lot_of(create=False)
    with db() as s:
        plan = make_plan(s, "T-PLAN-2004")
        pending = mt.prod_lot_of(plan.plan_seq, session=s)
        assert pending == {"prod_lot_seq": None, "lot_no": "T-PLAN-2004-01", "pending": True}  # 채번하지 않는다
        assert s.query(MtProdLot).filter_by(plan_seq=plan.plan_seq).count() == 0
        lot = MtProdLot(lot_no="T-PLAN-2004-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq,
                        qty=Decimal("2"), is_default=True, status=code("3517", "생산중", session=s))
        s.add(lot)
        s.flush()
        assert mt.prod_lot_of(plan.plan_seq, False, session=s) == {"prod_lot_seq": lot.prod_lot_seq, "lot_no": "T-PLAN-2004-01",
                                                                    "pending": False}
        with pytest.raises(LookupError):
            mt.prod_lot_of(999999, session=s)


# ---------------------------------------------------------------- 구현한 처리(본문 시험은 test_inputs.py·test_prod_lot.py)


def test_implemented_basic(db):  # 03 9.9, 7.17: create=True는 생산계획번호-01을 채번, 없는 작업지시의 계보는 빈 목록
    with db() as s:
        plan = make_plan(s, "T-PLAN-2005")
        lot = mt.prod_lot_of(plan.plan_seq, create=True, session=s)
        assert lot["lot_no"] == "T-PLAN-2005-01" and lot["pending"] is False and lot["prod_lot_seq"]
        assert mt.prod_lot_of(plan.plan_seq, create=True, session=s) == lot  # 있으면 그대로
        assert mt.mt_lineage_input(999999, session=s) == []
        with pytest.raises(mt.MtReject) as e:
            mt.mt_input_add(999999, {"piece_seq": 1}, Decimal("1"), {"worker_seq": 1, "term_seq": 1}, session=s)
        assert e.value.code == "not_found"
        assert mt.mt_scan_resolve("MIT202701100001", session=s) is None  # 구현함: 없는 번호는 None(test_scan.py)


def test_mt_reject_carries_code():  # 03 7.16: 거절은 예외(code)로 낸다
    e = mt.MtReject("consumable", "용접재료는 투입하지 않습니다")
    assert e.code == "consumable" and e.message


def test_signature_names_and_args():  # 03 9.9 표의 이름·인자 이름·순서
    def params(fn):
        return [p for p in inspect.signature(fn).parameters if p != "session"]

    assert params(mt.mt_piece_get) == ["piece_seq"] and params(mt.mt_tag_get) == ["tag_seq"]
    assert params(mt.mt_lineage_input) == ["wo_seq"] and params(mt.mt_input_add) == ["result_seq", "src", "qty", "ctx"]
    assert params(mt.prod_lot_of) == ["plan_seq", "create"] and params(mt.mt_scan_resolve) == ["code"]
    assert inspect.signature(mt.prod_lot_of).parameters["create"].default is False
