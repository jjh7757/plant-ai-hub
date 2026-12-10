"""코드도움: Lot(`lot`) (ERP 04 6.6절)와 등록형 확장점 중 물류 몫(모듈 구현 안내 6절 표).

- 행: `lot_seq`, `lot_cd`(= LotNo), `lot_nm`(= 용해번호), 품명 등. `ctx.item_seq`로 품목을 좁히고 보류 Lot은 `ctx.include_hold`가
  참일 때만 낸다(보류 Lot은 출고·이동·대체할 수 없다, 7.11절).
- 아래의 등록은 `codehelps/` 폴더 파일을 `autodiscover`가 불러오는 것만으로 이루어진다. 등록한 검사는 수불·재고가 없으면
  `None`을 돌려주므로 ERP 01 화면(품목·창고)을 막지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...da.models import DaItem
from ...da.services import register_in_use_check, register_item_ledger_check, register_item_stock_check
from ..models import LgLot
from ..services import item_in_use_reason, item_ledger_reason, item_stock_reason, wh_in_use_reason

register_lookup("lot", LgLot, "lot_seq", "lot_no", "heat_no")

register_item_ledger_check(item_ledger_reason)
register_item_stock_check(item_stock_reason)
register_in_use_check("da_wh", wh_in_use_reason)
register_in_use_check("da_item", item_in_use_reason)


@codehelp("lot", columns=[("lot_cd", "LotNo"), ("lot_nm", "용해번호"), ("item_nm", "품명"), ("mill_cert_no", "자재성적서번호")],
          value="lot_seq")
def lot_help(h: HelpRequest) -> list[dict]:
    q = select(LgLot, DaItem).join(DaItem, DaItem.item_seq == LgLot.item_seq).order_by(LgLot.lot_no)
    if h.ctx.get("item_seq"):
        q = q.where(LgLot.item_seq == int(h.ctx["item_seq"]))
    if not h.ctx.get("include_hold"):
        q = q.where(LgLot.is_hold == False)  # noqa: E712
    if h.q:
        q = q.where(or_(LgLot.lot_no.contains(h.q), LgLot.heat_no.contains(h.q), LgLot.mill_cert_no.contains(h.q)))
    return [{"lot_seq": lot.lot_seq, "lot_cd": lot.lot_no, "lot_nm": lot.heat_no, "item_nm": it.item_name,
             "mill_cert_no": lot.mill_cert_no} for lot, it in h.session.execute(q.limit(h.limit))]
