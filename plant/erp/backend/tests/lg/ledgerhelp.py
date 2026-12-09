"""수불 처리 테스트가 같이 쓰는 도우미 (ERP 04 6.6·7.10·7.11절)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common import context as ctxmod

from erp.modules.da import services as da_services
from erp.modules.da.models import DaBizUnit, DaItem, DaWh
from erp.modules.lg import services
from erp.modules.lg.models import LgStock, LgStockLedger
from erp.modules.sy.models import SyEnv
from tests.da.itemhelp import item_kw

D = date(2026, 12, 7)


def ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def new_item(s, no, *, lot=False, stocked=True, valued=True, asset="원자재", class_name="강판", **kw):
    """시험 품목. 재고관리·평가대상은 01이 정하는 값인데, 수불 처리가 그 값을 그대로 따르는지 보려고 직접 맞춘다."""
    seq = da_services.create_item(s, **item_kw(s, no, f"{no} 시험", asset_name=asset, class_name=class_name, is_lot=lot, **kw))
    it = s.get(DaItem, seq)
    it.is_stock, it.is_valued = stocked, valued
    s.flush()
    return it


def whs(s, n=2):
    """사업단위가 같은 창고 n개."""
    rows = list(s.scalars(select(DaWh).where(DaWh.biz_unit_seq.is_not(None)).order_by(DaWh.biz_unit_seq, DaWh.wh_cd)))
    by: dict = {}
    for w in rows:
        by.setdefault(w.biz_unit_seq, []).append(w)
    for lst in by.values():
        if len(lst) >= n:
            return lst[:n]
    raise AssertionError("같은 사업단위의 창고가 모자랍니다")


def rec(s, item, wh, qty, kind="구매입고", src=("PUIN", 1, 1), d=D, **kw):
    sk, sq, sl = src
    return services.record_ledger(s, src_kind=sk, src_seq=sq, src_serl=sl, io_kind=kind, io_date=d, wh_seq=wh.wh_seq,
                                  item_seq=item.item_seq, qty=Decimal(str(qty)), **kw)


def stock(s, wh, item, lot=0, pjt=0, unit=0):
    r = s.get(LgStock, (wh.biz_unit_seq, wh.wh_seq, item.item_seq, lot, pjt, unit))
    return Decimal(str(r.qty)) if r is not None else None


def ledger(s, src_kind, src_seq, src_serl, io_dir=None):
    q = select(LgStockLedger).where(LgStockLedger.src_kind == src_kind, LgStockLedger.src_seq == src_seq,
                                    LgStockLedger.src_serl == src_serl)
    if io_dir is not None:
        q = q.where(LgStockLedger.io_dir == io_dir)
    return list(s.scalars(q))


def set_env(s, key, value):
    s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value
    s.flush()


def biz_units_of_acc(s):
    """사용 중인 사업단위가 둘 이상인 회계단위 하나와 그 사업단위 목록(없으면 None)."""
    rows = list(s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq.is_not(None), DaBizUnit.use_yn.is_(True))
                          .order_by(DaBizUnit.biz_unit_seq)))
    by: dict = {}
    for b in rows:
        by.setdefault(b.acc_unit_seq, []).append(b.biz_unit_seq)
    for acc, lst in by.items():
        if len(lst) >= 2:
            return acc, lst
    return None
