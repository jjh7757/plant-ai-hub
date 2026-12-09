"""발주 도우미 (ERP 03 7.1·7.7절): 납품·입고 수량과 진행상태 다시 합산(다음 묶음의 납품·입고 화면이 부른다)."""

from datetime import timedelta
from decimal import Decimal

import pytest

from plant_common import clock
from plant_common.codes import code

from erp.modules.pu import po_services as pos
from erp.modules.pu.models import PuDelvRow, PuInRow, PuPoRow

from .pu_helpers import biz_unit, ctx, cust, item, make_appro, make_delv, make_in, make_po, pj_unit, project, unit_ea

TODAY = clock.today()


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s)
        e = {"pjt": p.pjt_seq, "u1": u1.unit_seq, "item": it.item_seq, "unit": unit_ea(s).unit_seq, "c1": cust(s, 0).cust_seq}
        ap = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"], cust_seq=e["c1"], qty="100")
        e["po"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"], cust_seq=e["c1"], qty="100",
                          appro_key=ap)
        return e


def delv(s, env, qty, **kw):
    return make_delv(s, po_key=env["po"], qty=qty, cust_seq=env["c1"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"],
                     unit_seq=env["u1"], **kw)


def test_sync_po_progress_sums_delivery_and_in(db, env):  # 7.1 발주(납품) 납품수량 ≥ 발주수량 → 완료, 발주(입고) 입고수량 ≥ 발주수량 → 완료
    with ctx(), db() as s:
        d1 = delv(s, env, "40")
        pos.sync_po_progress(s, {env["po"]})
        r = s.get(PuPoRow, env["po"])
        assert (r.delv_qty, r.in_qty) == (40, 0) and r.delv_progress == code("5006", "미완료") and r.in_progress == code("5006", "미완료")
        d2 = delv(s, env, "60", delv_date=TODAY)
        make_in(s, delv_key=d1, qty="40", cust_seq=env["c1"], item_seq=env["item"], unit_code=env["unit"])
        make_in(s, delv_key=d2, qty="10", cust_seq=env["c1"], item_seq=env["item"], unit_code=env["unit"])
        pos.sync_po_progress(s, {env["po"]})
        r = s.get(PuPoRow, env["po"])
        assert (r.delv_qty, r.in_qty) == (100, 50) and r.delv_progress == code("5006", "완료") and r.in_progress == code("5006", "미완료")
        make_in(s, delv_key=d2, qty="50", cust_seq=env["c1"], item_seq=env["item"], unit_code=env["unit"])
        pos.sync_po_progress(s, {env["po"]})
        assert s.get(PuPoRow, env["po"]).in_progress == code("5006", "완료")
        # 납품을 지우면 다시 미완료
        for x in list(s.query(PuInRow)):
            s.delete(x)
        s.delete(s.get(PuDelvRow, d2))
        s.flush()
        pos.sync_po_progress(s, {env["po"]})
        r = s.get(PuPoRow, env["po"])
        assert (r.delv_qty, r.in_qty) == (40, 0) and r.delv_progress == code("5006", "미완료")
        assert pos.sync_po_progress(s, {(-1, 1)}) is None  # 없는 행은 건너뛴다


def test_delay_days_rules(db, env):  # 7.7 미납이 있으면 기준일 = 오늘(인자), 다 납품됐으면 마지막 납품일, 중단은 0
    with ctx(), db() as s:
        r = s.get(PuPoRow, env["po"])
        r.due_date = TODAY - timedelta(days=4)
        assert pos.delay_days(r, TODAY, None) == 4 and pos.delay_days(r, TODAY - timedelta(days=10), None) == 0
        r.delv_qty = r.po_qty
        assert pos.delay_days(r, TODAY, TODAY - timedelta(days=1)) == 3 and pos.delay_days(r, TODAY, None) == 0
        r.delv_qty, r.is_stopped = Decimal(0), True
        assert pos.delay_days(r, TODAY, None) == 0
