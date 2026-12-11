"""시연 1-나(이어서). P1의 모듈 품목(사내제작 반제품)과 품목별 공정흐름·워크센터.

모듈 품목은 프로젝트가 있어야 만들 수 있어(프로젝트에 종속된 `재료자원품목`) 프로젝트 단계(d20) 뒤에 둔다.

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-04-06 09:30 | 오세훈 | 모듈 품목 16개: `HRS-260302-001-0N-{HPSH|HPEV|HPHD|HPDR}` (N = 1~4). 이름·단위·분류는 MES seed(`s210_items`)와 같다 |
| 2026-04-06 10:30 | 오세훈 | 품목별공정흐름유형등록: HPSH·HPEV → `CWELD`(01차), HPHD → `HWELD`(01차). 기본 |
| 2026-04-06 11:00 | 오세훈 | 제품별공정별워크센터등록: CWELD 10(P50) WC150, 20(P70) WC170 / HWELD 10(P50) WC150 |

`HPDR`(증기 드럼)은 설계서·대조 문서가 공정흐름을 정하지 않아 품목만 만들고 공정흐름은 붙이지 않았다.
도면번호는 `D-HRS260302-{HPSH|HPEV|HPHD}-001`(대조 문서 3.4절)이다. MES seed는 모듈 품목에 호기순번(`unit_order`)을 넣었지만 ERP 품목 규칙은
호기순번을 호기 품목(`HRS-260302-001-0N`)만 갖게 하므로 모듈 품목에는 넣지 않았다(호기는 품번 가운데 마디로 안다).
"""

from __future__ import annotations

from sqlalchemy import select

from ..modules.da.models import DaItemAsset, DaItemClass, DaUnit
from ..modules.da.services import create_item
from ..modules.pd.models import PdRoutingType, PdWorkcenter
from ..modules.pj.models import PjProject
from . import util as u
from .d10_master import _require_rw

ORDER = 25

PJT_NO = "HRS-260302-001"
KINDS = [("HPSH", "고압 과열기 코일"), ("HPEV", "고압 증발기 코일"), ("HPHD", "고압 헤더 조립체"), ("HPDR", "고압 증기 드럼")]
DRAWINGS = {"HPSH": "D-HRS260302-HPSH-001", "HPEV": "D-HRS260302-HPEV-001", "HPHD": "D-HRS260302-HPHD-001"}
ROUTING_OF = {"HPSH": "CWELD", "HPEV": "CWELD", "HPHD": "HWELD"}
# 흐름별 (순서, 워크센터)
WC_OF = {"CWELD": [(10, "WC150"), (20, "WC170")], "HWELD": [(10, "WC150")]}


def module_no(unit: int, tail: str) -> str:
    return f"{PJT_NO}-{unit:02d}-{tail}"


def run(s) -> None:
    pjt = s.scalars(select(PjProject).where(PjProject.pjt_no == PJT_NO, PjProject.is_current == True)).one()  # noqa: E712
    asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "반제품")).one()
    klass = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == "사내제작 모듈")).one()
    ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one()

    with u.as_user(s, "170031", "2026-04-06 09:30") as p:
        _require_rw(s, p, "FrmWDAItem")
        for unit in range(1, 5):
            for tail, name in KINDS:
                create_item(s, asset_seq=asset.asset_seq, class_s_seq=klass.class_seq, item_name=f"[{unit}호기] {name}",
                            item_no=module_no(unit, tail), spec=None, proc_type="사내제작", base_unit_seq=ea.unit_seq,
                            item_status="사용", dom_imp="내자", vat_kind="일반과세율", vat_type="과세", is_lot=True,
                            pjt_seq=pjt.pjt_seq, pjt_item_kind="재료자원품목", drawing_no=DRAWINGS.get(tail),
                            sec_grade=pjt.sec_grade, data_origin=pjt.data_origin)

    routings = {r.routing_cd: r for r in s.scalars(select(PdRoutingType).where(PdRoutingType.routing_rev == "01"))}
    wcs = {w.wc_cd: w for w in s.scalars(select(PdWorkcenter))}
    attach_rows = []
    for unit in range(1, 5):
        for tail, _ in KINDS:
            if tail in ROUTING_OF:
                attach_rows.append((u.item_by_no(s, module_no(unit, tail)), routings[ROUTING_OF[tail]]))
    with u.as_user(s, "170031", "2026-04-06 10:30") as p:
        u.screen_save(s, p, "FrmWPDItemRouting", sheets={"sheet1": [
            {"_state": "A", "item_seq": it.item_seq, "routing_seq": r.routing_seq, "is_default": True} for it, r in attach_rows]})
    with u.as_user(s, "170031", "2026-04-06 11:00") as p:
        for it, r in attach_rows:
            u.screen_save(s, p, "FrmWPDItemProcWc", head={"item_seq": it.item_seq, "routing_seq": r.routing_seq}, sheets={"sheet1": [
                {"_state": "A", "step_no": step, "wc_seq": wcs[wc].wc_seq, "is_default": True, "proc_item_name": it.item_name,
                 "proc_item_no": it.item_no} for step, wc in WC_OF[r.routing_cd]]})
