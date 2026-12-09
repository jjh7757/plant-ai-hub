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


# ---------------------------------------------------------------- 화면 테스트용 (물류 조회 화면·기타출고입력)

def make_stock(db, item_no, entries, *, lot=False, lot_nos=("L1",), asset="원자재"):
    """시험 품목 하나와 창고를 만들고 수불을 쌓아 커밋한다. 화면 API가 그 행을 읽는다.

    `entries`: `(종류, 수량, 일자, 옵션 dict)` 목록. 옵션은 `record_ledger`의 키워드(프로젝트·호기·Lot 등)이고 `wh`로 두 번째 창고를 고른다.
    원천 키는 종류별로 임의로 매긴다(같은 품목 안에서만 겹치지 않으면 된다). 반환: `(item_seq, wh1_seq, wh2_seq, lot_seqs)`.
    """
    n = [0]
    with ctx(), db() as s:
        item = new_item(s, item_no, lot=lot, asset=asset)
        w1, w2 = whs(s)
        lots = []
        if lot:
            for ln in lot_nos:
                lots.append(services.register_lot(s, item_seq=item.item_seq, lot_no=f"{item_no}-{ln}", src_kind="PUDELV", src_seq=1, src_serl=1,
                                                  heat_no=f"H-{item_no}-{ln}"))
        for kind, qty, d, opt in entries:
            opt = dict(opt)
            wh = w2 if opt.pop("wh", 1) == 2 else w1
            if "lot" in opt:
                opt["lot_seq"] = lots[opt.pop("lot")]
            n[0] += 1
            ik = services.io_kind_of(kind)
            services.record_ledger(s, src_kind=ik.src_kind, src_seq=9_000_000 + n[0], src_serl=1, io_kind=kind, io_date=d,
                                   wh_seq=wh.wh_seq, item_seq=item.item_seq, qty=Decimal(str(qty)), **opt)
        s.commit()
        return item.item_seq, w1.wh_seq, w2.wh_seq, lots
