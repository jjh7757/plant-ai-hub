"""거래처별채권채무잔액조회 (ERP 05 5.22절, 7.6절) — 프로세스 메뉴 `ACR-001` [회계] 채권채무결제.

- 조회조건: 회계단위, **기준일(`as_of`)***, 채권채무구분(`bal_kind`: 채권·채무·전체), 계정과목, 거래처(`cust_seq`), 프로젝트, 잔액 있는 것만.
  02 프로젝트거래명세서 [여신조회]가 `{"cond": {"cust_seq": …}}`만 보내므로 회계단위는 필수로 두지 않는다(비우면 모든 회계단위). [자체]
  기준일 기본값은 오늘이다.
- 위 시트: 거래처, 계정과목, 기초잔액, 증가, 감소, 잔액, 미반제 건수, 최장 경과일수. 합계 행. 행을 고르면 아래 시트가 그 거래처·계정의 발생
  전표별 반제·잔액·경과일수(`ac_slip_row.clear_slip_seq`·`clear_serl` 기준)를 보인다. 반제 대상 없이 들어온 반대 행은 "미지정 반제" 한 줄.
- **승인 전표만 센다.** 잔액은 `ac.services.get_cust_balance`와 같은 셈이다(계산은 `report_services`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import report_services as rs
from .. import slip_services as ss
from ..models import AcSlipType

TOP_COLS = [
    F("cust_seq", "거래처", "help", help="cust", readonly=True),
    F("acct_seq", "계정과목", "help", help="account", readonly=True),
    F("open_amt", "기초잔액", "amount", amount=True, readonly=True),
    F("inc_amt", "증가", "amount", amount=True, readonly=True),
    F("dec_amt", "감소", "amount", amount=True, readonly=True),
    F("bal_amt", "잔액", "amount", amount=True, readonly=True),
    F("open_cnt", "미반제 건수", "int", readonly=True, width=80),
    F("max_days", "최장 경과일수", "int", readonly=True, width=90),
]
DETAIL_COLS = [
    F("slip_seq", "전표", "int", hidden=True),
    F("serl", "행번호", "int", hidden=True),
    F("slip_no", "발생 전표번호", readonly=True, width=120),
    F("acct_date", "발생일", "date", readonly=True),
    F("origin_program", "원천화면", readonly=True),
    F("origin_no", "원천번호", readonly=True),
    F("pjt_seq", "프로젝트번호", "help", help="pjt", readonly=True),
    F("gen_amt", "발생금액", "amount", amount=True, readonly=True),
    F("clear_amt", "반제금액", "amount", amount=True, readonly=True),
    F("rem_amt", "잔액", "amount", amount=True, readonly=True),
    F("elapsed_days", "경과일수", "int", readonly=True, width=80),
    F("note", "비고", readonly=True),
]


@screen("FrmWACCustBal")
class CustBalScreen(Screen):
    name = "거래처별채권채무잔액조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit"),
        F("as_of", "기준일", "date", required=True, default="today"),
        F("bal_kind", "채권채무구분", "select", default="", options=[Option(value="", label="전체"), Option(value="AR", label="채권"),
                                                                Option(value="AP", label="채무")]),
        F("cust_seq", "거래처", "help", help="cust"),
        F("acct_seq", "계정과목", "help", help="account"),
        F("only_open", "잔액 있는 것만", "check"),
    ]
    cond_more = [F("pjt_seq", "프로젝트", "help", help="pjt")]
    jumps = [Jump(id="to_slip", label="전표입력", target="FrmWACSlip", from_="detail")]
    sheets = [
        Sheet(id="sheet1", label="거래처별 잔액", key=["cust_seq", "acct_seq"], columns=TOP_COLS, editable=False, row_add=False,
              row_delete=False, total_row=True, select_query=True),
        Sheet(id="detail", label="발생 내역", key=["slip_seq", "serl"], columns=DETAIL_COLS, editable=False, row_add=False, row_delete=False,
              dblclick_jump="to_slip"),
    ]

    @staticmethod
    def _args(cond: dict) -> dict:
        return {"as_of": cond["as_of"], "acc_unit_seq": cond.get("acc_unit_seq"), "pjt_seq": cond.get("pjt_seq")}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("cust_seq") and key.get("acct_seq") and ctx.query_from == "sheet1":
            rows = rs.cust_balance_detail(s, cust_seq=int(key["cust_seq"]), acct_seq=int(key["acct_seq"]), **self._args(cond))
            types = {t.slip_type_seq: t for t in s.scalars(select(AcSlipType))}
            for r in rows:
                t = types.get(r["slip_type_seq"])
                r["origin_program"] = t.origin_program if t else None
                r["origin_no"] = ss.origin_no(s, r["origin_kind"], r["origin_seq"])
                r["note"] = "미지정 반제" if r["unspecified"] else None
            fill_help(s, rows, "pjt_seq", "pjt")
            return {"head": None, "sheets": {"detail": {"rows": rows}}}
        rows, total = rs.cust_balances(s, bal_kind=cond.get("bal_kind") or None, acct_seq=cond.get("acct_seq"), cust_seq=cond.get("cust_seq"),
                                       only_open=bool(cond.get("only_open")), **self._args(cond))
        fill_help(s, rows, "cust_seq", "cust")
        fill_help(s, rows, "acct_seq", "account")
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}, "detail": {"rows": []}}}

    def jump_to_slip(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("slip_seq"):
            raise Invalid("발생 전표 행을 고르십시오.")
        return {"program_id": "FrmWACSlip", "key": {"slip_seq": int(rows[0]["slip_seq"])}}
