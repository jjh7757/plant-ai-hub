"""수불원장조회 (ERP 04 5.6.2절, 6.6절) — 조회 화면.

- 조회조건: 기간*, 창고, 품명*, 품번, LotNo, 프로젝트, 호기, 입출고종류. 기간과 품명은 필수다(조회 요청의 필수 검사는 라우터가 하지 않아 여기서 한다).
  추가조회조건 `용해번호`는 시트에 용해번호 열이 있어 같이 둔 것이다.
- 시트 열은 5.6.2절 그대로다. 잔량은 같은 재고 축의 누적(`stock_services.ledger_rows`). 단가·금액은 금액 권한(`amount=True`)이 없으면 가려진다.
- 규칙: 원천문서번호를 두 번 누르면 원천 화면이 열린다(Jump). 원천 종류(`src_kind`)별 대상은 `stock_services.SRC_SCREENS`이고
  행의 원천 키로 있는 문서를 연다. 원천 화면이 아직 없는 것은 프로그램ID만 맞춰 두었다.
- 원장은 이 화면에서 고치지 않는다(6.6절).
"""

from __future__ import annotations

from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from .. import stock_services as ss

COLS = [
    F("io_date", "입출고일", "date", readonly=True, width=100),
    F("io_kind", "입출고종류", "code", major="6020", readonly=True, width=100),
    F("src_no", "원천문서번호", readonly=True, width=150),
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=130),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("out_qty", "출고수량", "qty", readonly=True, width=100),
    F("balance", "잔량", "qty", readonly=True, width=100),
    F("unit_price", "단가", "price", readonly=True, amount=True, width=100),
    F("amount", "금액", "amount", readonly=True, amount=True, width=110),
    F("is_valued", "평가대상", "check", readonly=True, width=60),
    F("wo_no", "작업지시번호", readonly=True, width=130),
    F("cust_seq", "거래처", "help", help="cust", readonly=True, width=130),
    F("dept_seq", "부서", "help", help="dept", readonly=True, width=110),
    F("ledger_seq", "원장", "int", hidden=True),
    F("src_kind", "원천종류", hidden=True),
    F("src_seq", "원천키", "int", hidden=True),
    F("src_serl", "원천행", "int", hidden=True),
    F("io_dir", "방향", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
]


@screen("FrmWLGLedgerList")
class LedgerListScreen(Screen):
    name = "수불원장조회"
    kind = "조회"
    cond = [
        F("io_date_from", "입출고일(부터)", "date", required=True, default="this_month"),
        F("io_date_to", "입출고일(까지)", "date", required=True, default="this_month"),
        F("wh_seq", "창고", "help", help="wh"),
        F("item_name", "품명", required=True),
        F("item_no", "품번"),
        F("lot_no", "LotNo"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("io_kind", "입출고종류", "code", major="6020"),
    ]
    cond_more = [F("heat_no", "용해번호")]
    sheets = [Sheet(id="list", label="수불원장", key=["ledger_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_source")]
    jumps = [Jump(id="to_source", label="원천문서", target="FrmWPJMatOut", from_="list")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        if cond["io_date_from"] > cond["io_date_to"]:
            raise Invalid("기간의 시작일이 끝일보다 늦습니다.")
        rows = ss.decorate_ledger(ctx.session, ss.ledger_rows(ctx.session, ctx.user, cond))
        total = {"src_no": f"{len(rows)}건", "in_qty": sum((r["in_qty"] or ss.ZERO for r in rows), ss.ZERO),
                 "out_qty": sum((r["out_qty"] or ss.ZERO for r in rows), ss.ZERO)}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}

    def jump_to_source(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """원천 종류별 화면을 연다. 응답의 `program_id`가 Jump 정의의 `target`보다 우선한다(규격 2.6절)."""
        r = rows[0] if rows else None
        if not r or not r.get("ledger_seq"):
            raise Invalid("수불 행을 고르십시오.")
        info = [{"src_kind": r.get("src_kind"), "src_seq": r.get("src_seq"), "src_serl": r.get("src_serl"), "io_dir": r.get("io_dir")}]
        ss.source_info(ctx.session, info)
        if not info[0]["src_program"]:
            raise Invalid("이 수불은 원천 화면이 없습니다.")
        return {"program_id": info[0]["src_program"], "key": info[0]["src_key"]}
