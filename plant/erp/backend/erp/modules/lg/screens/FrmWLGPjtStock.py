"""프로젝트재고조회 (ERP 04 5.6.9절) — 조회 화면.

- 조회조건: 프로젝트*, 호기, 품목자산분류, 품명. 프로젝트가 필수다(조회 요청의 필수 검사는 여기서 한다). 프로젝트 데이터 권한(02 8.3절)이 없으면 403.
- 시트: 프로젝트번호, 프로젝트명, 호기품명, 품명, 품번, 규격, 단위, 입고수량, 출고수량, 대체입고, 대체출고, 현재고. 금액 열은 두지 않는다
  (프로젝트 재고금액은 06의 `프로젝트 재고금액상세조회`가 맡는다, 규칙). 계산은 `stock_services.project_stock_rows`.
"""

from __future__ import annotations

from plant_common.errors import Errors, Forbidden
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from ...pj import services as pj
from .. import stock_services as ss

COLS = [
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("pjt_name", "프로젝트명", readonly=True, width=170),
    F("unit_name", "호기품명", readonly=True, width=130),
    F("item_name", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=120),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("out_qty", "출고수량", "qty", readonly=True, width=100),
    F("tr_in_qty", "대체입고", "qty", readonly=True, width=100),
    F("tr_out_qty", "대체출고", "qty", readonly=True, width=100),
    F("stock_qty", "현재고", "qty", readonly=True, width=100),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
]


@screen("FrmWLGPjtStock")
class PjtStockScreen(Screen):
    name = "프로젝트재고조회"
    kind = "조회"
    cond = [
        F("pjt_seq", "프로젝트", "help", help="pjt", required=True),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
    ]
    sheets = [Sheet(id="list", label="프로젝트재고", key=["pjt_seq", "unit_seq", "item_seq"], columns=COLS, editable=False,
                    row_add=False, row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        if not pj.has_project_access(ctx.session, int(cond["pjt_seq"]), ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        rows = ss.project_stock_rows(ctx.session, ctx.user, cond, by_wh=False)
        total = {"item_name": f"{len(rows)}건"}
        for f in ("in_qty", "out_qty", "tr_in_qty", "tr_out_qty", "stock_qty"):
            total[f] = sum((r[f] for r in rows), ss.ZERO)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}
