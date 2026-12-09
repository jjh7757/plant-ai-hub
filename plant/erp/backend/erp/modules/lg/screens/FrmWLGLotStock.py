"""Lot재고조회 (ERP 04 5.6.3절) — 조회 화면.

- 조회조건: 창고, 품명, LotNo, 용해번호, 프로젝트, ☐보류 Lot 포함. 현재고가 있는 Lot만 나오고(`lg_stock`) 보류 Lot은 ☐보류 Lot 포함을 켜야 나온다.
- 시트 열은 5.6.3절 그대로. 프로젝트 데이터 권한이 없는 프로젝트의 재고는 뺀다(02 8.3절).
"""

from __future__ import annotations

from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from .. import stock_services as ss

COLS = [
    F("item_name", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=120),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("mill_cert_no", "자재성적서번호", readonly=True, width=130),
    F("maker_name", "제조사", readonly=True, width=110),
    F("cust_seq", "공급처", "help", help="cust", readonly=True, width=130),
    F("first_in_date", "입고일", "date", readonly=True, width=100),
    F("valid_date", "유효일", "date", readonly=True, width=100),
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=120),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=130),
    F("stock_qty", "현재고", "qty", readonly=True, width=100),
    F("is_hold", "보류", "check", readonly=True, width=50),
    F("item_seq", "품목", "int", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
]


@screen("FrmWLGLotStock")
class LotStockScreen(Screen):
    name = "Lot재고조회"
    kind = "조회"
    cond = [
        F("wh_seq", "창고", "help", help="wh"),
        F("item_name", "품명"),
        F("lot_no", "LotNo"),
        F("heat_no", "용해번호"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("incl_hold", "보류 Lot 포함", "check"),
    ]
    sheets = [Sheet(id="list", label="Lot재고", key=["lot_seq", "wh_seq", "pjt_seq", "unit_seq"], columns=COLS, editable=False,
                    row_add=False, row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = ss.lot_stock_rows(ctx.session, ctx.user, cond)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": {
            "item_name": f"{len(rows)}건", "stock_qty": sum((r["stock_qty"] for r in rows), ss.ZERO)}}}}
