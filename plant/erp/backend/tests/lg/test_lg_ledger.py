"""ERP 04 6.6절 수불 기록·취소, 7.10절 수불마감 차단, 7.11절 재고 규칙."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid

from erp.modules.lg import services
from erp.modules.lg.models import LgClose, LgLot, LgStock, LgStockLedger
from tests.lg.ledgerhelp import D, ctx, ledger, new_item, rec, set_env, stock, whs


def test_inbound_raises_stock_and_outbound_lowers_it(db):  # 6.6 수불 기록: 방향·현재고 증감
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-A1"), whs(s)
        r = rec(s, item, w1, "10", unit_price=Decimal("1500.5"))
        assert (r.io_dir, r.qty, r.is_valued, r.is_stocked) == (1, Decimal("10"), True, True)
        assert r.amount == 15005 and r.unit_price == Decimal("1500.5000")  # 금액 = 수량 × 단가
        assert stock(s, w1, item) == Decimal("10")
        led = ledger(s, "PUIN", 1, 1)[0]
        assert led.ym == "202612" and led.io_kind == "6020001" and led.biz_unit_seq == w1.biz_unit_seq
        assert s.get(LgStock, (w1.biz_unit_seq, w1.wh_seq, item.item_seq, 0, 0, 0)).last_io_date == D
        o = rec(s, item, w1, "4", kind="프로젝트출고", src=("PJOUT", 7, 1), unit_price=Decimal("999"))
        assert o.io_dir == -1 and o.unit_price is None and o.amount is None  # 출고는 단가를 비운다(06이 되쓴다)
        assert stock(s, w1, item) == Decimal("6")
        s.rollback()


def test_quantity_and_price_precision_and_amount_rounding(db):  # 개요 4.7 수량 5자리·단가 4자리·원화 정수
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-A2"), whs(s)
        r = rec(s, item, w1, "1.234567", unit_price=Decimal("1000.12345"))
        assert r.qty == Decimal("1.23457") and r.unit_price == Decimal("1000.1235")
        assert r.amount == round(Decimal("1.23457") * Decimal("1000.1235"))  # 1234.7... → 1235
        r2 = rec(s, item, w1, "1", src=("PUIN", 2, 1), unit_price=Decimal("0.5"))
        assert r2.amount == 1  # 0.5는 올림
        s.rollback()


def test_same_source_key_rewrites_and_adjusts_stock(db):  # 6.6 같은 원천 키 재호출 = 수정
    with ctx(), db() as s:
        item, (w1, w2) = new_item(s, "T-L-A3"), whs(s)
        rec(s, item, w1, "10")
        rec(s, item, w1, "7")  # 수량 수정
        assert stock(s, w1, item) == Decimal("7") and len(ledger(s, "PUIN", 1, 1)) == 1
        rec(s, item, w2, "7")  # 창고 수정: 옛 창고에서 빠지고 새 창고로
        assert stock(s, w1, item) == Decimal("0") and stock(s, w2, item) == Decimal("7")
        rec(s, item, w2, "9", d=D.replace(day=20))  # 일자 수정
        assert ledger(s, "PUIN", 1, 1)[0].io_date == D.replace(day=20) and stock(s, w2, item) == Decimal("9")
        s.rollback()


def test_rewrite_that_would_go_negative_is_rejected(db):  # 6.6 입고 수정이 이미 쓴 재고를 깎는 경우
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-A4"), whs(s)
        rec(s, item, w1, "10")
        rec(s, item, w1, "8", kind="프로젝트출고", src=("PJOUT", 1, 1))
        with pytest.raises(services.NegativeStockError):
            rec(s, item, w1, "5")  # 입고를 5로 줄이면 현재고 -3
        assert stock(s, w1, item) == Decimal("2")
        s.rollback()


def test_two_direction_documents_use_two_ledger_rows(db):  # 6.6 이동·대체: 원천 한 행이 입고와 출고 두 줄
    with ctx(), db() as s:
        item, (w1, w2) = new_item(s, "T-L-B1"), whs(s)
        rec(s, item, w1, "10")
        rec(s, item, w1, "6", kind="이동출고", src=("LGMOV", 3, 1))
        rec(s, item, w2, "6", kind="이동입고", src=("LGMOV", 3, 1))
        assert sorted(r.io_dir for r in ledger(s, "LGMOV", 3, 1)) == [-1, 1]
        assert stock(s, w1, item) == Decimal("4") and stock(s, w2, item) == Decimal("6")
        # 한 방향만 취소하면 그 방향만 지워진다
        assert services.cancel_ledger(s, src_kind="LGMOV", src_seq=3, src_serl=1, io_dir=1) == 1
        assert [r.io_dir for r in ledger(s, "LGMOV", 3, 1)] == [-1] and stock(s, w2, item) == Decimal("0")
        # 방향을 안 주면 남은 모두
        assert services.cancel_ledger(s, src_kind="LGMOV", src_seq=3, src_serl=1) == 1
        assert stock(s, w1, item) == Decimal("10")
        s.rollback()


def test_io_kind_and_src_kind_must_match_and_inputs_are_checked(db):  # 6.6 입출고종류와 원천 종류 대조
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-B2"), whs(s)
        for kw in (dict(kind="구매입고", src=("PJOUT", 1, 1)), dict(kind="없는종류"), dict(kind="구매입고", qty="0"),
                   dict(kind="구매입고", qty="-1")):
            qty = kw.pop("qty", "1")
            with pytest.raises(Invalid):
                rec(s, item, w1, qty, **kw)
        with pytest.raises(Invalid):  # 없는 창고·품목
            services.record_ledger(s, src_kind="PUIN", src_seq=9, src_serl=1, io_kind="6020001", io_date=D, wh_seq=999999,
                                   item_seq=item.item_seq, qty=Decimal(1))
        with pytest.raises(Invalid):
            services.record_ledger(s, src_kind="PUIN", src_seq=9, src_serl=1, io_kind="6020001", io_date=D, wh_seq=w1.wh_seq,
                                   item_seq=999999, qty=Decimal(1))
        # 코드값으로도 부를 수 있다
        assert services.record_ledger(s, src_kind="PDIN", src_seq=1, src_serl=1, io_kind="6020006", io_date=D,
                                      wh_seq=w1.wh_seq, item_seq=item.item_seq, qty=Decimal(1)).io_dir == 1
        s.rollback()


def test_unstocked_item_goes_to_ledger_only(db):  # 7.11 현재고 반영: 재고관리 안 하는 품목은 원장만, 마이너스 검사도 없음
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-C1", stocked=False), whs(s)
        r = rec(s, item, w1, "3", kind="판매출고", src=("SLINV", 1, 1))  # 재고가 없어도 출고된다
        assert r.is_stocked is False and ledger(s, "SLINV", 1, 1)[0].is_stocked is False
        assert stock(s, w1, item) is None
        assert services.cancel_ledger(s, src_kind="SLINV", src_seq=1, src_serl=1) == 1
        assert stock(s, w1, item) is None
        s.rollback()


def test_unvalued_item_has_no_price_or_amount(db):  # 7.11 평가대상: 0이면 금액 없는 수량 수불
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-C2", valued=False), whs(s)
        r = rec(s, item, w1, "3", unit_price=Decimal("100"))
        assert r.is_valued is False and r.unit_price is None and r.amount is None
        assert stock(s, w1, item) == Decimal("3")  # 수량은 현재고에 들어간다
        s.rollback()


def test_inbound_without_price_has_no_amount(db):  # 단가가 없는 평가대상 입고(예: 이동입고·대체입고): 금액은 비어 둔다
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-C3"), whs(s)
        r = rec(s, item, w1, "3", kind="이동입고", src=("LGMOV", 1, 1))
        assert r.is_valued is True and r.unit_price is None and r.amount is None
        s.rollback()


def test_minus_stock_rejected_then_allowed(db):  # 7.11 마이너스 재고
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-D1"), whs(s)
        rec(s, item, w1, "2")
        with pytest.raises(services.NegativeStockError) as e:
            rec(s, item, w1, "3", kind="기타출고", src=("LGETC", 1, 1))
        assert isinstance(e.value, Conflict) and e.value.status == 409
        assert ledger(s, "LGETC", 1, 1) == [] and stock(s, w1, item) == Decimal("2")
        rec(s, item, w1, "2", kind="기타출고", src=("LGETC", 1, 1))  # 정확히 0까지는 된다
        assert stock(s, w1, item) == Decimal("0")
        set_env(s, "LG_MINUS_STOCK", "1")
        rec(s, item, w1, "3", kind="기타출고", src=("LGETC", 2, 1))  # 허용하면 마이너스로 저장된다
        assert stock(s, w1, item) == Decimal("-3")
        s.rollback()


def test_cancel_inbound_that_would_make_negative(db):  # 6.6 수불 취소: 입고를 지우면 마이너스가 되는 경우
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-D2"), whs(s)
        rec(s, item, w1, "5")
        rec(s, item, w1, "4", kind="프로젝트출고", src=("PJOUT", 1, 1))
        with pytest.raises(services.NegativeStockError):
            services.cancel_ledger(s, src_kind="PUIN", src_seq=1, src_serl=1)
        assert len(ledger(s, "PUIN", 1, 1)) == 1 and stock(s, w1, item) == Decimal("1")
        set_env(s, "LG_MINUS_STOCK", "1")
        assert services.cancel_ledger(s, src_kind="PUIN", src_seq=1, src_serl=1) == 1
        assert stock(s, w1, item) == Decimal("-4")
        s.rollback()


def test_cancel_nothing_is_idempotent(db):  # 6.6 수불 취소: 없는 키는 0건
    with ctx(), db() as s:
        assert services.cancel_ledger(s, src_kind="PUIN", src_seq=88888, src_serl=1) == 0
        s.rollback()


def test_other_project_or_common_stock_is_not_used(db):  # 7.11 프로젝트 재고
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-E1"), whs(s)
        rec(s, item, w1, "10", src=("PUIN", 1, 1), pjt_seq=501, unit_seq=11)  # 프로젝트 501 호기 11 재고
        rec(s, item, w1, "10", src=("PUIN", 2, 1))  # 공용재고
        assert stock(s, w1, item, pjt=501, unit=11) == Decimal("10") and stock(s, w1, item) == Decimal("10")
        # 다른 프로젝트의 출고는 그 재고를 쓰지 못한다 (재고가 그 프로젝트 축에 없고 다른 곳에 있다)
        with pytest.raises(services.ProjectStockError):
            rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=502, unit_seq=12)
        # 같은 프로젝트의 다른 호기도 안 된다
        with pytest.raises(services.ProjectStockError):
            rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=501, unit_seq=12)
        # 호기 공통 출고는 같은 (프로젝트, 호기) 축에서만 줄인다 — 호기별 재고에서는 빠지지 않는다
        with pytest.raises(services.ProjectStockError):
            rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=501)
        # 같은 축 출고는 된다
        rec(s, item, w1, "4", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=501, unit_seq=11)
        assert stock(s, w1, item, pjt=501, unit=11) == Decimal("6") and stock(s, w1, item) == Decimal("10")
        # 프로젝트 없는 출고는 공용재고에서만 줄인다
        rec(s, item, w1, "3", kind="기타출고", src=("LGETC", 1, 1))
        assert stock(s, w1, item) == Decimal("7") and stock(s, w1, item, pjt=501, unit=11) == Decimal("6")
        s.rollback()


def test_project_stock_rule_with_minus_allowed(db):  # 7.11
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-E2"), whs(s)
        set_env(s, "LG_MINUS_STOCK", "1")
        rec(s, item, w1, "5", pjt_seq=501)
        with pytest.raises(services.ProjectStockError):  # 다른 프로젝트에 재고가 있으면 허용 설정과 상관없이 대체를 먼저
            rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=502)
        other = new_item(s, "T-L-E3")
        rec(s, other, w1, "1", kind="프로젝트출고", src=("PJOUT", 2, 1), pjt_seq=503)  # 어디에도 재고가 없으면 마이너스
        assert stock(s, w1, other, pjt=503) == Decimal("-1")
        s.rollback()


def test_project_stock_error_is_not_raised_when_no_stock_anywhere(db):  # 7.11: 재고가 어디에도 없으면 마이너스 재고 오류
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-E4"), whs(s)
        with pytest.raises(services.NegativeStockError):
            rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), pjt_seq=501)
        s.rollback()


def test_hold_lot_cannot_be_issued_but_can_be_received(db):  # 7.11 보류 Lot
    with ctx(), db() as s:
        item, (w1, w2) = new_item(s, "T-L-F1", lot=True), whs(s)
        lot = services.register_lot(s, item_seq=item.item_seq, lot_no="LOT-F1", src_kind="PUDELV", src_seq=1, heat_no="H1")
        with pytest.raises(Invalid):  # Lot 관리 품목은 Lot이 필수
            rec(s, item, w1, "5")
        rec(s, item, w1, "5", lot_seq=lot)
        assert stock(s, w1, item, lot=lot) == Decimal("5")
        s.get(LgLot, lot).is_hold = True
        s.flush()
        for kind, src in (("프로젝트출고", ("PJOUT", 1, 1)), ("이동출고", ("LGMOV", 1, 1)), ("대체출고", ("LGTRF", 1, 1))):
            with pytest.raises(services.LotHoldError):
                rec(s, item, w1, "1", kind=kind, src=src, lot_seq=lot)
        rec(s, item, w2, "1", kind="이동입고", src=("LGMOV", 1, 1), lot_seq=lot)  # 입고는 된다
        s.get(LgLot, lot).is_hold = False
        s.flush()
        rec(s, item, w1, "1", kind="프로젝트출고", src=("PJOUT", 1, 1), lot_seq=lot)
        s.rollback()


def test_lot_must_belong_to_item_and_non_lot_item_drops_lot(db):  # 6.6 Lot은 Lot 관리 품목만, 품목의 Lot이어야 한다
    with ctx(), db() as s:
        lot_item, plain = new_item(s, "T-L-F2", lot=True), new_item(s, "T-L-F3")
        w1, _ = whs(s)
        lot = services.register_lot(s, item_seq=lot_item.item_seq, lot_no="LOT-F2", src_kind="PUDELV", src_seq=1)
        with pytest.raises(Invalid):
            rec(s, lot_item, w1, "1", lot_seq=lot + 999)
        other_lot = services.register_lot(s, item_seq=plain.item_seq, lot_no="LOT-F3", src_kind="PUDELV", src_seq=1)
        with pytest.raises(Invalid):  # 다른 품목의 Lot
            rec(s, lot_item, w1, "1", lot_seq=other_lot)
        rec(s, plain, w1, "1", lot_seq=lot)  # Lot 관리 품목이 아니면 Lot을 비운다
        assert ledger(s, "PUIN", 1, 1)[0].lot_seq is None and stock(s, w1, plain) == Decimal("1")
        s.rollback()


def test_closed_month_blocks_record_and_cancel_per_close_kind(db):  # 7.10 마감된 달: 자재·제상품 각각
    with ctx(), db() as s:
        raw = new_item(s, "T-L-G1")  # 자산분류 원자재 → 자재
        goods = new_item(s, "T-L-G2", asset="상품", class_name="밸브", unit_cd="EA")  # 상품 → 제상품
        assert (services.item_close_kind(s, raw.item_seq), services.item_close_kind(s, goods.item_seq)) == ("자재", "제상품")
        w1, _ = whs(s)
        rec(s, raw, w1, "5")
        rec(s, goods, w1, "5", src=("PUIN", 2, 1))
        s.add(LgClose(biz_unit_seq=w1.biz_unit_seq, close_ym="202612", close_kind=code("6040", "자재", session=s), is_closed=True))
        s.flush()
        with pytest.raises(services.LedgerClosedError):  # 자재 마감 → 자재 품목만 막힌다
            rec(s, raw, w1, "1", src=("PUIN", 3, 1))
        rec(s, goods, w1, "1", src=("PUIN", 3, 1))  # 제상품은 마감 전
        with pytest.raises(services.LedgerClosedError):  # 수정으로 마감된 달 수불을 바꿀 수 없다
            rec(s, raw, w1, "9")
        with pytest.raises(services.LedgerClosedError):  # 다른 달로 옮기는 수정도 막는다(기존 행이 마감된 달)
            rec(s, raw, w1, "5", d=D.replace(month=11))
        with pytest.raises(services.LedgerClosedError):
            services.cancel_ledger(s, src_kind="PUIN", src_seq=1, src_serl=1)
        assert services.cancel_ledger(s, src_kind="PUIN", src_seq=2, src_serl=1) == 1  # 제상품은 취소된다
        rec(s, raw, w1, "5", src=("PUIN", 4, 1), d=D.replace(month=11))  # 열린 달의 기록은 된다
        s.add(LgClose(biz_unit_seq=w1.biz_unit_seq, close_ym="202611", close_kind=code("6040", "제상품", session=s), is_closed=True))
        s.flush()
        rec(s, raw, w1, "1", src=("PUIN", 5, 1), d=D.replace(month=11))  # 11월은 제상품만 마감 → 자재는 된다
        with pytest.raises(services.LedgerClosedError):
            rec(s, goods, w1, "1", src=("PUIN", 6, 1), d=D.replace(month=11))
        s.rollback()


def test_other_biz_unit_close_does_not_block(db):  # 7.10 마감은 사업단위별
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-G3"), whs(s)
        s.add(LgClose(biz_unit_seq=w1.biz_unit_seq + 999, close_ym="202612", close_kind=code("6040", "자재", session=s),
                      is_closed=True))
        s.flush()
        rec(s, item, w1, "1")
        s.rollback()


def test_ledger_sum_matches_stock_total(db):  # 6.6 lg_stock.qty = is_stocked 원장 행의 합계
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-H1"), whs(s)
        rec(s, item, w1, "10")
        rec(s, item, w1, "3", kind="프로젝트출고", src=("PJOUT", 1, 1))
        rec(s, item, w1, "2", kind="기타입고", src=("LGETC", 1, 1))
        rec(s, item, w1, "4", src=("PUIN", 1, 1))
        services.cancel_ledger(s, src_kind="PJOUT", src_seq=1, src_serl=1)
        total = sum(r.io_dir * Decimal(str(r.qty)) for r in s.scalars(select(LgStockLedger).where(
            LgStockLedger.item_seq == item.item_seq, LgStockLedger.is_stocked.is_(True))))
        assert total == stock(s, w1, item) == Decimal("6")
        s.rollback()


def test_amt_argument_overrides_qty_times_price(db):  # 6.6 선택 인자 `amt`: 03 구매입고가 정산 금액과 1원도 다르지 않게 금액을 그대로 넘긴다
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-A3"), whs(s)
        r = rec(s, item, w1, "30000", unit_price=Decimal("3.3333"))
        assert r.amount == 99_999  # 인자가 없으면 수량 × 단가
        r = rec(s, item, w1, "30000", unit_price=Decimal("3.3333"), amt=100_000)  # 같은 원천 키로 고쳐 쓴다
        assert r.amount == 100_000 and ledger(s, "PUIN", 1, 1)[0].amount == 100_000
        r = rec(s, item, w1, "30000", src=("PUIN", 2, 1), amt=100_000)  # 단가를 비우면 금액 ÷ 수량
        assert r.amount == 100_000 and r.unit_price == Decimal("3.3333")
        o = rec(s, item, w1, "4", kind="프로젝트출고", src=("PJOUT", 7, 1), amt=500)  # 출고는 무시한다
        assert o.amount is None
        s.rollback()
