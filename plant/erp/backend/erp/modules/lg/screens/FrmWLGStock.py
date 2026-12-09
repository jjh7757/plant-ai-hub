"""재고현황 (ERP 04 5.6.1절) — 조회 화면.

- 조회조건: 기준일, 창고, 품목자산분류, 품명, 품번, ☐재고 있는 것만, ☐프로젝트 재고 포함. 추가조회조건 `품목`·`프로젝트`는 02의 [현재고] Jump
  (프로자재출고요청·프로젝트자재출고)가 `{"cond": {"item_seq", "pjt_seq", "wh_seq"}}`로 열 때 받는 조건이다. 프로젝트를 지정하면 그 프로젝트의 재고만 나온다.
- 규칙(5.6.1): 기준일이 오늘이면 `lg_stock`을, 과거면 원장을 합산한다. 계산은 `stock_services.stock_status`.
- 첫 행 합계는 화면 틀의 합계 행(`total`)이다. 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트의 재고는 세지 않는다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from .. import stock_services as ss

COLS = [
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=130),
    F("item_name", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=130),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("open_qty", "기초수량", "qty", readonly=True, width=100),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("out_qty", "출고수량", "qty", readonly=True, width=100),
    F("stock_qty", "현재고", "qty", readonly=True, width=100),
    F("pjt_qty", "프로젝트재고", "qty", readonly=True, width=100),
    F("common_qty", "공용재고", "qty", readonly=True, width=100),
    F("item_seq", "품목", "int", hidden=True),
]


@screen("FrmWLGStock")
class StockScreen(Screen):
    name = "재고현황"
    kind = "조회"
    cond = [
        F("base_date", "기준일", "date", default="today"),
        F("wh_seq", "창고", "help", help="wh"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("only_stock", "재고 있는 것만", "check"),
        F("incl_pjt", "프로젝트 재고 포함", "check"),
    ]
    cond_more = [
        F("item_seq", "품목", "help", help="item"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
    ]
    sheets = [Sheet(id="list", label="재고현황", key=["wh_seq", "item_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = ss.stock_status(ctx.session, ctx.user, cond, clock.today())
        total = {"item_name": f"합계 {len(rows)}건"}
        for f in ("open_qty", "in_qty", "out_qty", "stock_qty", "pjt_qty", "common_qty"):
            total[f] = sum((r[f] for r in rows), ss.ZERO)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}
