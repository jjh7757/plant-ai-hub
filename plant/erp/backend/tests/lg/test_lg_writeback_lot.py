"""ERP 04 6.6절 수불 단가 되쓰기·기타입출고 전표번호 되쓰기·Lot 등록."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound

from erp.modules.lg import services
from erp.modules.lg.models import LgEtcInout, LgEtcInoutRow, LgLot, LgPjtTransfer
from erp.modules.lg.services import PriceWriteBack
from tests.lg.ledgerhelp import D, ctx, ledger, new_item, rec, whs


def _etc(s, no, item, wh, qty, io_dir=-1):
    h = LgEtcInout(etc_no=no, io_date=D, io_dir=io_dir, etc_kind=code("6023", "불량폐기", session=s), biz_unit_seq=wh.biz_unit_seq)
    s.add(h)
    s.flush()
    s.add(LgEtcInoutRow(etc_seq=h.etc_seq, serl=1, item_seq=item.item_seq, qty=Decimal(qty), wh_seq=wh.wh_seq,
                        biz_unit_seq=wh.biz_unit_seq))
    s.flush()
    return h


def test_write_back_fills_ledger_and_source_row_then_clears(db):  # 6.6 단가 되쓰기: 원장과 원천 행이 같은 값
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-W1"), whs(s)
        rec(s, item, w1, "10", unit_price=Decimal("100"))
        h = _etc(s, "T-ETC-W1", item, w1, "4")
        rec(s, item, w1, "4", kind="기타출고", src=("LGETC", h.etc_seq, 1))
        led = ledger(s, "LGETC", h.etc_seq, 1)[0]
        assert led.unit_price is None and led.amount is None
        n = services.write_back_prices(
            s, biz_unit_seq=w1.biz_unit_seq, ym="202612",
            rows=[PriceWriteBack(unit_price=Decimal("100.12345"), amount=400, src_kind="LGETC", src_seq=h.etc_seq, src_serl=1, io_dir=-1)])
        assert n == 1 and led.unit_price == Decimal("100.1235") and led.amount == 400
        src = s.get(LgEtcInoutRow, (h.etc_seq, 1))
        assert (src.unit_price, src.amount) == (led.unit_price, led.amount)
        # 원장 키로 가리켜도 되고, 금액을 안 주면 수량 × 단가를 원 단위로 반올림한다
        services.write_back_prices(s, rows=[PriceWriteBack(unit_price=Decimal("10.5"), amount=None, ledger_seq=led.ledger_seq)])
        assert led.amount == 42 and src.amount == 42
        # 비우기 (06 결산처리취소)
        n = services.write_back_prices(s, acc_unit_seq=1, ym="202612",
                                       rows=[PriceWriteBack(unit_price=None, amount=None, ledger_seq=led.ledger_seq)])
        assert n == 1 and led.unit_price is None and led.amount is None and src.unit_price is None and src.amount is None
        s.rollback()


def test_write_back_transfer_updates_both_ledger_rows_and_transfer_row(db):  # 6.6 대체: 원천 행 하나, 원장 두 줄
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-W2"), whs(s)
        rec(s, item, w1, "10", unit_price=Decimal("50"))
        s.add(LgPjtTransfer(tr_seq=9001, serl=1, tr_no="T-TR-W2", tr_date=D, item_seq=item.item_seq, qty=Decimal(3), wh_seq=w1.wh_seq,
                            to_pjt_seq=501, biz_unit_seq=w1.biz_unit_seq))
        s.flush()
        rec(s, item, w1, "3", kind="대체출고", src=("LGTRF", 9001, 1))
        rec(s, item, w1, "3", kind="대체입고", src=("LGTRF", 9001, 1), pjt_seq=501)
        out, inn = ledger(s, "LGTRF", 9001, 1, -1)[0], ledger(s, "LGTRF", 9001, 1, 1)[0]
        n = services.write_back_prices(s, biz_unit_seq=w1.biz_unit_seq, ym="202612", rows=[
            PriceWriteBack(unit_price=Decimal("50"), amount=150, ledger_seq=out.ledger_seq),
            PriceWriteBack(unit_price=Decimal("50"), amount=150, ledger_seq=inn.ledger_seq)])  # 06은 대체입고 금액도 채운다
        tr = s.get(LgPjtTransfer, (9001, 1))
        assert n == 2 and (out.amount, inn.amount, tr.unit_price, tr.amount) == (150, 150, Decimal("50"), 150)
        s.rollback()


def test_write_back_skips_unvalued_and_rejects_bad_rows(db):  # 6.6 평가대상 아닌 행은 건너뜀, 입고·범위 밖·없는 행은 거부
    with ctx(), db() as s:
        valued, plain, (w1, _) = new_item(s, "T-L-W3"), new_item(s, "T-L-W4", valued=False), whs(s)
        rec(s, valued, w1, "5", unit_price=Decimal("10"))
        rec(s, plain, w1, "5", src=("PUIN", 3, 1))
        o_plain = rec(s, plain, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1))
        o_val = rec(s, valued, w1, "1", kind="프로젝트출고", src=("PJOUT", 2, 1))
        assert services.write_back_prices(s, rows=[PriceWriteBack(unit_price=Decimal("9"), amount=9, ledger_seq=o_plain.ledger_seq)]) == 0
        in_row = ledger(s, "PUIN", 1, 1)[0]
        bad = [
            PriceWriteBack(unit_price=Decimal("9"), amount=9, ledger_seq=in_row.ledger_seq),  # 입고 행
            PriceWriteBack(unit_price=Decimal("9"), amount=9, ledger_seq=999999),  # 없는 행
            PriceWriteBack(unit_price=Decimal("9"), amount=9),  # 가리키는 키가 없음
            PriceWriteBack(unit_price=Decimal("9"), amount=9, src_kind="PJOUT", src_seq=2),  # 원천 키가 덜 찼음
        ]
        for b in bad:
            with pytest.raises(Invalid):
                services.write_back_prices(s, rows=[b])
        with pytest.raises(Invalid):  # 연월 범위 밖
            services.write_back_prices(s, ym="202611", rows=[PriceWriteBack(unit_price=Decimal(9), amount=9, ledger_seq=o_val.ledger_seq)])
        with pytest.raises(Invalid):  # 사업단위 범위 밖
            services.write_back_prices(s, biz_unit_seq=w1.biz_unit_seq + 999,
                                       rows=[PriceWriteBack(unit_price=Decimal(9), amount=9, ledger_seq=o_val.ledger_seq)])
        s.rollback()


def test_write_back_works_in_closed_month(db):  # 6.6 수불마감과 관계없이 06이 부른다
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-W5"), whs(s)
        rec(s, item, w1, "5", unit_price=Decimal("10"))
        o = rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1))
        services.close_ledger(s, biz_unit_seq=w1.biz_unit_seq, ym="202612", close_kind="자재")
        assert services.write_back_prices(s, biz_unit_seq=w1.biz_unit_seq, ym="202612",
                                          rows=[PriceWriteBack(unit_price=Decimal("10"), amount=10, ledger_seq=o.ledger_seq)]) == 1
        s.rollback()


def test_set_etc_slip(db):  # 6.6 기타입출고 전표번호 되쓰기
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-S1"), whs(s)
        h = _etc(s, "T-ETC-S1", item, w1, "1")
        services.set_etc_slip(s, etc_seq=h.etc_seq, slip_seq=777)
        assert s.get(LgEtcInout, h.etc_seq).slip_seq == 777
        services.set_etc_slip(s, etc_seq=h.etc_seq, slip_seq=None)  # 전표 삭제·결산처리취소
        assert s.get(LgEtcInout, h.etc_seq).slip_seq is None
        with pytest.raises(NotFound):
            services.set_etc_slip(s, etc_seq=999999, slip_seq=1)
        s.rollback()


def test_register_lot_creates_once_and_returns_same_key(db):  # 6.6 Lot 등록: 처음·두 번째
    with ctx(), db() as s:
        item = new_item(s, "T-L-R1", lot=True)
        a = services.register_lot(s, item_seq=item.item_seq, lot_no="  LOT-R1 ", src_kind="PUDELV", src_seq=10, src_serl=1,
                                  heat_no="H-1", maker_name="제조사A", first_in_date=date(2026, 12, 1), cust_seq=None)
        lot = s.get(LgLot, a)
        assert (lot.lot_no, lot.heat_no, lot.maker_name, lot.mill_cert_no) == ("LOT-R1", "H-1", "제조사A", None)
        assert (lot.src_kind, lot.src_seq, lot.src_serl, lot.is_hold) == ("PUDELV", 10, 1, False)
        # 두 번째: 같은 키, 처음 만든 문서·값은 그대로, 비어 있던 칸만 채운다
        b = services.register_lot(s, item_seq=item.item_seq, lot_no="LOT-R1", src_kind="PDIN", src_seq=99, src_serl=2,
                                  heat_no="H-1", mill_cert_no="MC-1", maker_name="다른제조사")
        assert b == a and (lot.src_kind, lot.src_seq, lot.mill_cert_no, lot.maker_name) == ("PUDELV", 10, "MC-1", "제조사A")
        # 용해번호가 다르면 막는다
        with pytest.raises(Invalid, match="용해번호"):
            services.register_lot(s, item_seq=item.item_seq, lot_no="LOT-R1", src_kind="PDIN", src_seq=1, heat_no="H-2")
        # 용해번호가 비어 있던 Lot에는 채운다. 넘기지 않은 값은 건드리지 않는다
        c = services.register_lot(s, item_seq=item.item_seq, lot_no="LOT-R2", src_kind="LGETC", src_seq=1)
        assert s.get(LgLot, c).heat_no is None
        assert services.register_lot(s, item_seq=item.item_seq, lot_no="LOT-R2", src_kind="LGETC", src_seq=2, heat_no="H-9") == c
        assert s.get(LgLot, c).heat_no == "H-9"
        assert len(list(s.scalars(select(LgLot).where(LgLot.item_seq == item.item_seq)))) == 2
        # 같은 LotNo라도 품목이 다르면 다른 Lot
        other = new_item(s, "T-L-R2", lot=True)
        assert services.register_lot(s, item_seq=other.item_seq, lot_no="LOT-R1", src_kind="PDIN", src_seq=1) not in (a, c)
        s.rollback()


def test_register_lot_rejects_empty_lot_no_and_unknown_item(db):  # 6.6 오류
    with ctx(), db() as s:
        item = new_item(s, "T-L-R3", lot=True)
        for lot_no in ("", "   "):
            with pytest.raises(Invalid):
                services.register_lot(s, item_seq=item.item_seq, lot_no=lot_no, src_kind="PDIN", src_seq=1)
        with pytest.raises(Invalid):
            services.register_lot(s, item_seq=999999, lot_no="X", src_kind="PDIN", src_seq=1)
        s.rollback()
