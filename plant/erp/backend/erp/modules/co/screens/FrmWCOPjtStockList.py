"""프로젝트재고금액상세조회 (ERP 06 5.20절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

표준 재고금액상세조회(통합)의 열을 프로젝트 축으로 옮긴 조회다. 결산의 자재단가계산(프로젝트개별법) 결과(`co_pjt_stock_price`)와
04 수불 원장 누계를 나란히 보인다(열의 뜻과 계산은 `sum_report_services.pjt_stock_rows`). 계산하지 않는다 — 읽기만 한다.

- 조회조건: 회계단위*, 조회기간*(원가연월 시작~끝), 품목자산분류, 품목소분류, 품명, 품번, 프로젝트, ☐공용재고 포함, ☐품목자산별로보기.
  기간에 결산 실행이 없으면 빈 결과다. 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트의 행은 빠진다(공용 재고는 보인다).
- 시트: 품명, 품번, 규격, 단위, 프로젝트번호, 기초수량, 기초금액, 구매수량, 구매금액, 대체입고수량, 대체입고금액, 생산수량(수량관리), 출고수량, 출고금액,
  기타출고수량, 기타출고금액, 대체출고수량, 대체출고금액, 재고수량(A), 결산 후 재고수량(B), 차이수량(A−B), 재고금액(C), 결산 후 재고금액(D), 차이금액(C−D). 합계 행.
- 규칙: 단가계산 전에 조회하면 출고금액이 0원이다(제품의 주의 문구). 행을 두 번 누르면 04의 수불원장조회(`FrmWLGLedgerList`)로 Jump한다
  (조회기간의 첫날~끝달 말일, 그 품목·프로젝트). 품목자산별로 합친 행은 품목이 없어 Jump하지 않는다.
"""

from __future__ import annotations

from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from .. import sum_report_services as sr
from ..master_services import month_end

COLS = [
    F("item_name", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=120),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("begin_qty", "기초수량", "qty", readonly=True, width=100),
    F("begin_amt", "기초금액", "amount", amount=True, readonly=True, width=110),
    F("in_qty", "구매수량", "qty", readonly=True, width=100),
    F("in_amt", "구매금액", "amount", amount=True, readonly=True, width=110),
    F("trans_in_qty", "대체입고수량", "qty", readonly=True, width=100),
    F("trans_in_amt", "대체입고금액", "amount", amount=True, readonly=True, width=110),
    F("prod_in_qty", "생산수량(수량관리)", "qty", readonly=True, width=110),
    F("out_qty", "출고수량", "qty", readonly=True, width=100),
    F("out_amt", "출고금액", "amount", amount=True, readonly=True, width=110),
    F("other_out_qty", "기타출고수량", "qty", readonly=True, width=100),
    F("other_out_amt", "기타출고금액", "amount", amount=True, readonly=True, width=110),
    F("trans_out_qty", "대체출고수량", "qty", readonly=True, width=100),
    F("trans_out_amt", "대체출고금액", "amount", amount=True, readonly=True, width=110),
    F("stock_qty", "재고수량(A)", "qty", readonly=True, width=100),
    F("end_qty", "결산 후 재고수량(B)", "qty", readonly=True, width=120),
    F("diff_qty", "차이수량(A-B)", "qty", readonly=True, width=100),
    F("stock_amt", "재고금액(C)", "amount", amount=True, readonly=True, width=110),
    F("end_amt", "결산 후 재고금액(D)", "amount", amount=True, readonly=True, width=120),
    F("diff_amt", "차이금액(C-D)", "amount", amount=True, readonly=True, width=110),
    F("item_seq", "품목", "int", hidden=True),
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("is_qty_only", "수량관리", "check", hidden=True),
    F("yyyymm_from", "조회기간(부터)", "yyyymm", hidden=True),
    F("yyyymm_to", "조회기간(까지)", "yyyymm", hidden=True),
]


@screen("FrmWCOPjtStockList")
class PjtStockListScreen(Screen):
    name = "프로젝트재고금액상세조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm_from", "조회기간(부터)", "yyyymm", required=True),
        F("yyyymm_to", "조회기간(까지)", "yyyymm", required=True),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("class_s_seq", "품목소분류", "help", help="item_class_s"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"include_unused": True}),
        F("include_common", "공용재고 포함", "check"),
        F("by_asset", "품목자산별로보기", "check"),
    ]
    jumps = [Jump(id="to_ledger", label="수불원장조회", target="FrmWLGLedgerList", from_="list")]
    sheets = [Sheet(id="list", label="프로젝트 재고금액", key=["item_seq", "pjt_seq", "asset_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True, dblclick_jump="to_ledger")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        if cond["yyyymm_from"] > cond["yyyymm_to"]:
            raise Invalid("조회기간의 시작이 끝보다 늦습니다.")
        rows, total = sr.pjt_stock_rows(ctx.session, ctx.user, cond)
        for r in rows:  # Jump가 조회기간을 알도록 행마다 싣는다(Jump 요청은 조회조건을 보내지 않는다)
            r["yyyymm_from"], r["yyyymm_to"] = cond["yyyymm_from"], cond["yyyymm_to"]
        if rows:
            total = {**total, "item_name": f"{len(rows)}건"}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total or None}}}

    def jump_to_ledger(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else None
        if not r or not r.get("item_seq") or not r.get("item_name"):
            raise Invalid("품목 행을 고르십시오.")
        fr, to = r.get("yyyymm_from") or "", r.get("yyyymm_to") or ""
        cond = {"item_name": r["item_name"], "item_no": r.get("item_no")}
        if len(fr) == 6 and len(to) == 6:
            cond["io_date_from"] = f"{fr[:4]}-{fr[4:]}-01"
            cond["io_date_to"] = month_end(to).isoformat()
        if r.get("pjt_seq"):
            cond["pjt_seq"] = int(r["pjt_seq"])
        return {"program_id": "FrmWLGLedgerList", "cond": cond}
