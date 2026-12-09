"""창고별프로젝트재고조회 (ERP 04 5.6.9절) — 조회 화면.

- 조회조건: 창고*, 프로젝트. 창고가 필수다(조회 요청의 필수 검사는 여기서 한다). 프로젝트를 비우면 그 창고의 모든 프로젝트 재고가 나온다
  (프로젝트 데이터 권한이 없는 프로젝트는 뺀다, 02 8.3절). 프로젝트를 지정하면 그 프로젝트의 권한을 본다(없으면 403).
- 시트: 프로젝트재고조회의 열에 창고, LotNo를 더했다. 금액 열은 두지 않는다. 계산은 `stock_services.project_stock_rows(by_wh=True)`.
"""

from __future__ import annotations

from plant_common.errors import Errors, Forbidden
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from ...pj import services as pj
from .. import stock_services as ss
from .FrmWLGPjtStock import COLS as PJT_COLS

COLS = PJT_COLS[:-3] + [
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=110),
] + PJT_COLS[-3:] + [F("lot_seq", "Lot", "int", hidden=True)]


@screen("FrmWLGWhPjtStock")
class WhPjtStockScreen(Screen):
    name = "창고별프로젝트재고조회"
    kind = "조회"
    cond = [
        F("wh_seq", "창고", "help", help="wh", required=True),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
    ]
    sheets = [Sheet(id="list", label="창고별프로젝트재고", key=["wh_seq", "pjt_seq", "unit_seq", "item_seq", "lot_seq"], columns=COLS,
                    editable=False, row_add=False, row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        if cond.get("pjt_seq") and not pj.has_project_access(ctx.session, int(cond["pjt_seq"]), ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        rows = ss.project_stock_rows(ctx.session, ctx.user, cond, by_wh=True)
        total = {"item_name": f"{len(rows)}건"}
        for f in ("in_qty", "out_qty", "tr_in_qty", "tr_out_qty", "stock_qty"):
            total[f] = sum((r[f] for r in rows), ss.ZERO)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}
