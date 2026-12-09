"""ERP 04 7.11절 Lot 보류: `lg.services.set_lot_hold` — 켜고 끄기, 변경내역, 보류 Lot은 출고할 수 없다."""

import pytest
from sqlalchemy import select

from plant_common.errors import NotFound

from erp.modules.lg import services
from erp.modules.lg.models import LgLot
from erp.modules.sy.models import SyDataChangeLog

from . import ledgerhelp as h


def _lot(s, no="THOLD-1"):
    item = h.new_item(s, no, lot=True)
    lot_seq = services.register_lot(s, item_seq=item.item_seq, lot_no="L-H1", src_kind="PUDELV", src_seq=1, heat_no="H1")
    return item, lot_seq


def test_set_lot_hold_on_off_returns_changed(db):  # 7.11 켜면 참, 같은 값이면 거짓, 끄면 참
    with h.ctx(), db() as s:
        _, lot_seq = _lot(s)
        assert services.set_lot_hold(s, lot_seq, True, "NCR-T-1 발행") is True
        assert s.get(LgLot, lot_seq).is_hold is True
        assert services.set_lot_hold(s, lot_seq, True, "다시") is False
        assert services.set_lot_hold(s, lot_seq, False, "NCR-T-1 종결") is True
        assert s.get(LgLot, lot_seq).is_hold is False
        assert services.set_lot_hold(s, lot_seq, False) is False
        s.rollback()


def test_set_lot_hold_writes_change_log(db):  # 변경내역(작업 보류·보류해제, 사유)
    with h.ctx(), db() as s:
        _, lot_seq = _lot(s, "THOLD-2")
        services.set_lot_hold(s, lot_seq, True, "NCR-T-2 발행")
        services.set_lot_hold(s, lot_seq, False, "NCR-T-2 종결")
        rows = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "lg_lot", SyDataChangeLog.row_key == str(lot_seq))
                              .order_by(SyDataChangeLog.log_seq)))
        assert [r.work_kind for r in rows] == ["보류", "보류해제"] and "NCR-T-2 발행" in rows[0].changes
        s.rollback()


def test_set_lot_hold_unknown_lot_404(db):
    with h.ctx(), db() as s:
        with pytest.raises(NotFound):
            services.set_lot_hold(s, 999999, True, "x")


def test_held_lot_cannot_be_issued(db):  # 7.11 보류 Lot은 출고·이동·대체할 수 없다
    from erp.modules.lg.services import LotHoldError

    with h.ctx(), db() as s:
        item, lot_seq = _lot(s, "THOLD-3")
        wh = h.whs(s)[0]
        h.rec(s, item, wh, 10, lot_seq=lot_seq, src=("PUIN", 9301, 1))
        services.set_lot_hold(s, lot_seq, True, "NCR")
        with pytest.raises(LotHoldError):
            h.rec(s, item, wh, 1, kind="프로젝트출고", src=("PJOUT", 9301, 1), lot_seq=lot_seq)
        services.set_lot_hold(s, lot_seq, False, "종결")
        h.rec(s, item, wh, 1, kind="프로젝트출고", src=("PJOUT", 9301, 1), lot_seq=lot_seq)
        s.rollback()
