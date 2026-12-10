"""QR·바코드 읽기 해석 `mt_scan_resolve` (03 9.9절, 9.10절 scan)."""

from __future__ import annotations

from decimal import Decimal

from plant_common.codes import code

from mes.modules.mt import cut_services as cs
from mes.modules.mt.models import MtProdLot
from mes.modules.mt.services import mt_scan_resolve

from ..wo.helpers import make_plan
from .util import make_open_result, receive_tag


def test_resolve_kinds(db):  # 03 9.9 {kind: 식별표·피스·생산Lot, seq, no}
    iss, tag_seq, tag_no = receive_tag(db, "TO20260701", heat="6A2107K")
    wo, res = make_open_result(db, "TL-PLAN-9901", "TL90000701")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 4000, "transfer_method": "각인"}], {"worker_seq": 11, "term_seq": 3},
                             stock_length_mm=12000, session=s)
        piece = out["pieces"][0]
        plan = make_plan(s, "TL-PLAN-9902")
        lot = MtProdLot(lot_no="TL-PLAN-9902-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=Decimal("1"),
                        is_default=True, status=code("3517", "생산중", session=s))
        s.add(lot)
        s.flush()
        assert mt_scan_resolve(tag_no, session=s) == {"kind": "식별표", "seq": tag_seq, "no": tag_no}
        assert mt_scan_resolve(piece["piece_no"], session=s) == {"kind": "피스", "seq": piece["piece_seq"], "no": piece["piece_no"]}
        assert mt_scan_resolve("TL-PLAN-9902-01", session=s) == {"kind": "생산Lot", "seq": lot.prod_lot_seq, "no": "TL-PLAN-9902-01"}


def test_resolve_is_forgiving_about_case_and_space(db):  # 정함: 앞뒤 공백, 식별표·피스 번호는 대소문자 무시
    iss, tag_seq, tag_no = receive_tag(db, "TO20260702")
    with db() as s:
        assert mt_scan_resolve(f"  {tag_no.lower()}\r\n", session=s)["seq"] == tag_seq
        assert mt_scan_resolve(tag_no + " x", session=s) is None


def test_resolve_none_for_unknown_and_joint_tags(db):  # 03 9.9 이음 꼬리표는 04 형식이므로 None, 없는 번호는 None
    with db() as s:
        for text in ("", "   ", None, "HPEV-CW-017", "MI999999990001", "MI999999990001-01", "NOPE", "202612150002-01", "x" * 200):
            assert mt_scan_resolve(text, session=s) is None


def test_scan_does_not_guess_lot_from_tag_shape(db):  # 번호 모양이 식별표라도 DB에 없으면 생산 Lot으로 넘기지 않는다
    with db() as s:
        s.add(MtProdLot(lot_no="MI202699990001", plant_seq=1, plan_seq=1, item_seq=1, qty=Decimal("1"), is_default=False,
                        status=code("3517", "생산중", session=s)))
        s.flush()
        assert mt_scan_resolve("MI202699990001", session=s) is None
