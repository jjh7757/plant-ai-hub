"""계정별원장조회 (ERP 05 5.23절) — 프로세스 메뉴 `ACR-001` [회계] 채권채무결제.

- 조회조건: 회계단위*, 기간*(`acct_date_from`·`acct_date_to`), 계정과목*, 거래처, 프로젝트, 호기, 코스트센터, 승인구분(승인만·전체, 기본 승인만).
- 시트: 회계일, 전표번호, 행번호, 적요, 거래처, 프로젝트번호, 호기품명, 코스트센터, 차변, 대변, 잔액(누계). 첫 행은 이월(기간 앞 잔액).
  잔액은 계정의 잔액방향이 +다. 합계 행은 기간의 차변·대변 합. 행 두 번 누름 → 전표입력(이월 행은 거절).
- 계산은 `report_services.ledger`.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import report_services as rs

COLS = [
    F("slip_seq", "전표", "int", hidden=True),
    F("acct_date", "회계일", "date", readonly=True, width=90),
    F("slip_no", "전표번호", readonly=True, width=110),
    F("serl", "행번호", "int", readonly=True, width=60),
    F("summary", "적요", readonly=True, width=220),
    F("cust_seq", "거래처", "help", help="cust", readonly=True),
    F("pjt_seq", "프로젝트번호", "help", help="pjt", readonly=True),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True),
    F("cc_seq", "코스트센터", "help", help="ac_cc", readonly=True),
    F("dr_amt", "차변", "amount", amount=True, readonly=True),
    F("cr_amt", "대변", "amount", amount=True, readonly=True),
    F("balance", "잔액", "amount", amount=True, readonly=True),
]


@screen("FrmWACLedger")
class LedgerScreen(Screen):
    name = "계정별원장조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("acct_date_from", "기간(시작)", "date", required=True, default="this_month"),
        F("acct_date_to", "기간(끝)", "date", required=True, default="today"),
        F("acct_seq", "계정과목", "help", help="account", required=True),
        F("approved", "승인구분", "select", default="Y", options=[Option(value="Y", label="승인만"), Option(value="ALL", label="전체")]),
    ]
    cond_more = [
        F("cust_seq", "거래처", "help", help="cust"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("cc_seq", "코스트센터", "help", help="ac_cc"),
    ]
    jumps = [Jump(id="to_slip", label="전표입력", target="FrmWACSlip", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="원장", key=["slip_seq", "serl"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_slip")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows, total = rs.ledger(s, acc_unit_seq=int(cond["acc_unit_seq"]), date_from=cond["acct_date_from"], date_to=cond["acct_date_to"],
                                acct_seq=int(cond["acct_seq"]), cust_seq=cond.get("cust_seq"), pjt_seq=cond.get("pjt_seq"),
                                unit_seq=cond.get("unit_seq"), cc_seq=cond.get("cc_seq"), approved_only=cond.get("approved") != "ALL")
        for f, kind in (("cust_seq", "cust"), ("pjt_seq", "pjt"), ("unit_seq", "pj_unit"), ("cc_seq", "ac_cc")):
            fill_help(s, rows, f, kind)
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}}}

    def jump_to_slip(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("slip_seq"):
            raise Invalid("전표 행을 고르십시오(이월 행에는 전표가 없습니다).")
        return {"program_id": "FrmWACSlip", "key": {"slip_seq": int(rows[0]["slip_seq"])}}
