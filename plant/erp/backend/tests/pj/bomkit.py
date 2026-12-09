"""재료자원·자재출고 화면 테스트(S33~S40)가 같이 쓰는 도우미.

```python
from .bomkit import BOM, add_bom, std_item, nonstd_row
pjt = make_confirmed_project(admin, db, units=2)
serl = add_bom(admin, db, pjt, "1", proc="구매", ...)
```
"""

from __future__ import annotations

import itertools
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da import services as da_services
from erp.modules.da.models import DaBizUnit, DaItem, DaItemAsset, DaItemClass, DaUnit, DaWh
from erp.modules.pj.models import PjBom, PjItemDefault, PjProject

from .projectkit import ok

BOM = "/api/v1/pj/FrmWPJBom"
BOM_LIST = "/api/v1/pj/FrmWPJBomList"
_n = itertools.count(1)


def new_std_item(db, *, lot: bool = False, valued: bool = True, name: str = "시험자재", proc: str = "구매", unit_cd: str = "EA") -> int:
    """표준품(프로젝트에 종속되지 않은 품목) 하나. 품번은 시연과 겹치지 않게 짓는다."""
    n = next(_n)
    with db() as s:
        a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "원자재")).one()
        c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == "강판")).one()
        u = s.scalars(select(DaUnit).where(DaUnit.unit_cd == unit_cd)).one()
        seq = da_services.create_item(s, asset_seq=a.asset_seq, class_s_seq=c.class_seq, item_name=f"{name}{n}", item_no=f"TBOM-{n:04d}",
                                      spec="규격", proc_type=proc, base_unit_seq=u.unit_seq, item_status="사용", dom_imp="내자",
                                      vat_kind="일반과세율", vat_type="과세", is_lot=lot)
        it = s.get(DaItem, seq)
        it.is_valued = valued
        s.commit()
        return seq


def unit_seq_of(db, unit_cd: str = "EA") -> int:
    with db() as s:
        return s.scalars(select(DaUnit).where(DaUnit.unit_cd == unit_cd)).one().unit_seq


def item_default(db, pjt_seq: int, class_name: str = "구매품(전용)", asset_name: str = "원자재") -> tuple[int, int]:
    """프로젝트 사업단위의 품목생성기본값 (자산분류, 소분류) 키."""
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == asset_name)).one()
        c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == class_name)).one()
        d = s.scalars(select(PjItemDefault).where(PjItemDefault.biz_unit_seq == p.biz_unit_seq, PjItemDefault.asset_seq == a.asset_seq,
                                                  PjItemDefault.class_s_seq == c.class_seq)).one()
        return d.asset_seq, d.class_s_seq


def head_of(db, pjt_seq: int) -> dict:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        return {"pjt_seq": pjt_seq, "biz_unit_seq": p.biz_unit_seq}


def bom_row(db, level: str, *, item_seq: int | None = None, proc: str = "전용자재", base: str = "2", make: str | None = None,
            spare: str = "0", price: str | None = None, unit_seq: int | None = None, pur_unit: int | None = None, **over) -> dict:
    """표준품 행(`item_seq` 있음) 한 줄. 비표준품은 `nonstd_row`."""
    with db() as s:
        proc_cd = code("7010", proc, session=s)
        it = s.get(DaItem, item_seq)
        pu = pur_unit or it.purchase_unit_seq or it.base_unit_seq
    r = {"_state": "A", "bom_level": level, "std_item_yn": True, "proc_cd": proc_cd, "item_seq": item_seq, "pur_unit_seq": pu,
         "base_qty": base, "spare_qty": spare}
    if make is not None:
        r["make_cnt"] = make
    if price is not None:
        r["unit_price"] = price
    if unit_seq:
        r["unit_seq"] = unit_seq
    r.update(over)
    return r


def nonstd_row(db, pjt_seq: int, level: str, no: str, name: str, *, proc: str = "전용자재", class_name: str = "구매품(전용)",
               asset_name: str = "원자재", base: str = "1", **over) -> dict:
    a, c = item_default(db, pjt_seq, class_name, asset_name)
    with db() as s:
        proc_cd = code("7010", proc, session=s)
        from erp.modules.pj.models import PjItemDefault

        d = s.scalars(select(PjItemDefault).where(PjItemDefault.asset_seq == a, PjItemDefault.class_s_seq == c)).first()
        pu = d.stock_unit_seq
    r = {"_state": "A", "bom_level": level, "std_item_yn": False, "proc_cd": proc_cd, "asset_seq": a, "class_s_seq": c, "item_no": no,
         "item_nm": name, "pur_unit_seq": pu, "base_qty": base}
    r.update(over)
    return r


def save_bom(c, db, pjt_seq: int, rows: list[dict], *, status: int = 200):
    r = c.post(f"{BOM}/save", json={"head": head_of(db, pjt_seq), "sheets": {"bom": rows}})
    return ok(r, status) if status == 200 else r


def open_bom(c, pjt_seq: int, **cond) -> dict:
    return ok(c.post(f"{BOM}/query", json={"cond": {"pjt_seq": pjt_seq, **cond}, "key": {"pjt_seq": pjt_seq}}))


def bom_rows_of(db, pjt_seq: int) -> list[PjBom]:
    with db() as s:
        rows = list(s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt_seq).order_by(PjBom.serl)))
        s.expunge_all()
        return rows


def serl_of(db, pjt_seq: int, level: str) -> int:
    return next(b.serl for b in bom_rows_of(db, pjt_seq) if b.bom_level == level)


def any_wh(db, biz_unit_seq: int | None = None) -> int:
    with db() as s:
        q = select(DaWh).where(DaWh.biz_unit_seq.is_not(None)).order_by(DaWh.wh_cd)
        if biz_unit_seq:
            q = q.where(DaWh.biz_unit_seq == biz_unit_seq)
        return s.scalars(q).first().wh_seq


def p1(db) -> int:
    with db() as s:
        return s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one().biz_unit_seq


_ = Decimal
