"""시연 표준 자재 (ERP 01 5.48·5.49절, 3.4·5.45절).

프로젝트 품목·호기 품목·재료자원 품목은 02의 프로젝트 seed가 `create_item`으로 만든다. 여기는 표준 자재 몇 개만 넣는다.
`create_item`을 그대로 불러 다른 모듈이 만드는 품목과 같은 규칙(중복·필수·평가대상)을 지난다. IF-MES-01 대기열에는
쌓지 않는다(초기 데이터는 [전체재전송]). 단위·분류는 기준정보 seed(200대)의 것을 이름으로 찾는다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from ..models import DaItem, DaItemAsset, DaItemClass, DaItemUnit, DaUnit
from ..services import create_item, update_item

ORDER = 530

# (품번, 품명, 규격, 자산분류, 소분류, 기준단위, 재질, Lot관리, (구매단위, 환산분자, 환산분모)|None)
ITEMS = [
    ("TB-SA210A1-508", "보일러 튜브", "SA-210 Gr.A1 Ø50.8×4.0t", "원자재", "강관", "M", "SA-210 Gr.A1", False, None),
    ("PL-SA516G70-25", "보일러용 강판", "SA-516 Gr.70 25t", "원자재", "강판", "KG", "SA-516 Gr.70", False, ("TON", 1000, 1)),
    ("WR-ER70S2-24", "TIG 용접봉", "ER70S-2 Ø2.4×1000", "부자재", "용접재료", "KG", "ER70S-2", True, None),
    ("CS-GRIND-125", "연마 디스크", "Ø125×6t", "부자재", "소모품", "EA", None, False, None),
]


def run(s) -> None:
    for no, name, spec, asset, cls, unit, material, lot, purchase in ITEMS:
        if s.scalars(select(DaItem).where(DaItem.item_no == no)).first() is not None:
            continue
        a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == asset)).one()
        c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == cls)).one()
        u = s.scalars(select(DaUnit).where(DaUnit.unit_cd == unit)).one()
        seq = create_item(s, asset_seq=a.asset_seq, class_s_seq=c.class_seq, item_name=name, item_no=no, spec=spec,
                          proc_type="구매", base_unit_seq=u.unit_seq, item_status="사용", dom_imp="내자",
                          vat_kind="일반과세율", vat_type="과세", is_lot=lot, material=material, notify_mes=False)
        if purchase:
            pu = s.scalars(select(DaUnit).where(DaUnit.unit_cd == purchase[0])).one()
            s.add(DaItemUnit(item_seq=seq, unit_seq=pu.unit_seq, conv_num=Decimal(purchase[1]),
                             conv_den=Decimal(purchase[2]), use_purchase=True, use_sales=False))
            s.flush()
            update_item(s, seq, {"purchase_unit_seq": pu.unit_seq}, notify_mes=False)
    s.flush()
