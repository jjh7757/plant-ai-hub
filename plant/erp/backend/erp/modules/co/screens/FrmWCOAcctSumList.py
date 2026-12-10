"""회계실적집계조회 (ERP 06 5.18절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

결산의 [회계실적 집계] 결과(`co_cc_cost` 자체발생 행)를 코스트센터마다 보이고, 그 코스트센터의 회계 전표(05 `ac_slip_row`)와 원가계정별 금액을 아래에 보인다.
계산하지 않는다 — 읽기만 한다(`sum_report_services`에 열의 뜻이 있다).

- 조회조건: 회계단위*, 원가연월*, 부서분류(코스트센터분류), ☐제조비용과 판관비용 함께 입력된 데이터 조회. 그 달 결산 실행이 없으면 빈 결과다.
- 위 시트: 코스트센터분류, 코스트센터, 제조비용, 판관비용, 프로젝트제조비용, 프로젝트판관비용, 총금액, 원가항목비용, 회계발생금액, 차이금액. TOTAL 행.
  행을 고르면(더블클릭) 아래 두 시트가 그 코스트센터의 내역을 보인다. 차이금액 = 회계발생금액 − 총금액(전표를 고친 뒤 재집계하지 않으면 생긴다).
- 아래 왼쪽: 계정과목, 비용구분, 차변금액, 대변금액, 잔액, 전표행번호. 행을 두 번 누르면 전표입력(`FrmWACSlip`)이 열린다(Jump).
- 아래 오른쪽: 원가계정과목, 제조/판관구분, 원가계정종류, 금액, 원가항목비용.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import sum_report_services as sr

TOP_COLS = [
    F("cc_class", "코스트센터분류", "code", major="8001", readonly=True, width=110),
    F("cc_seq", "코스트센터", "help", help="co_cc", readonly=True, width=190),
    F("mfg_amt", "제조비용", "amount", amount=True, readonly=True, width=110),
    F("sga_amt", "판관비용", "amount", amount=True, readonly=True, width=110),
    F("pjt_mfg_amt", "프로젝트제조비용", "amount", amount=True, readonly=True, width=120),
    F("pjt_sga_amt", "프로젝트판관비용", "amount", amount=True, readonly=True, width=120),
    F("total_amt", "총금액", "amount", amount=True, readonly=True, width=110),
    F("item_amt", "원가항목비용", "amount", amount=True, readonly=True, width=110),
    F("ledger_amt", "회계발생금액", "amount", amount=True, readonly=True, width=120),
    F("diff_amt", "차이금액", "amount", amount=True, readonly=True, width=110),
]
SLIP_COLS = [
    F("slip_seq", "전표", "int", hidden=True),
    F("serl", "행", "int", hidden=True),
    F("acct_seq", "계정과목", "help", help="co_account", readonly=True, width=170),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=80),
    F("dr_amt", "차변금액", "amount", amount=True, readonly=True, width=110),
    F("cr_amt", "대변금액", "amount", amount=True, readonly=True, width=110),
    F("bal_amt", "잔액", "amount", amount=True, readonly=True, width=110),
    F("slip_row_no", "전표행번호", readonly=True, width=150),
]
COST_COLS = [
    F("cost_acct_seq", "원가계정과목", "help", help="co_cost_acct", readonly=True, width=200),
    F("cost_type", "제조/판관구분", "code", major="3001", readonly=True, width=100),
    F("cost_elem", "원가계정종류", "code", major="8003", readonly=True, width=100),
    F("amt", "금액", "amount", amount=True, readonly=True, width=110),
    F("item_amt", "원가항목비용", "amount", amount=True, readonly=True, width=110),
]


@screen("FrmWCOAcctSumList")
class AcctSumListScreen(Screen):
    name = "회계실적집계조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True),
        F("cc_class", "부서분류", "code", major="8001"),
        F("both_only", "제조비용과 판관비용 함께 입력된 데이터 조회", "check"),
    ]
    jumps = [Jump(id="to_slip", label="전표입력", target="FrmWACSlip", from_="slips")]
    sheets = [
        Sheet(id="top", label="코스트센터별 집계", key=["cc_seq"], columns=TOP_COLS, editable=False, row_add=False, row_delete=False, total_row=True,
              select_query=True),
        Sheet(id="slips", label="회계 전표 내역", key=["slip_seq", "serl"], columns=SLIP_COLS, editable=False, row_add=False, row_delete=False,
              dblclick_jump="to_slip"),
        Sheet(id="costs", label="원가계정별 금액", key=["cost_acct_seq"], columns=COST_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc, ym = int(cond["acc_unit_seq"]), cond["yyyymm"]
        if key and key.get("cc_seq") and ctx.query_from == "top":
            cc = int(key["cc_seq"])
            slips = sr.acct_sum_slip_rows(s, acc, ym, cc)
            fill_help(s, slips, "acct_seq", "co_account")
            costs = sr.acct_sum_cost_rows(s, acc, ym, cc)
            fill_help(s, costs, "cost_acct_seq", "co_cost_acct")
            return {"head": None, "sheets": {"slips": {"rows": slips}, "costs": {"rows": costs}}}
        rows, total = sr.acct_sum_rows(s, acc, ym, cc_class=cond.get("cc_class"), both_only=bool(cond.get("both_only")))
        fill_help(s, rows, "cc_seq", "co_cc")
        if rows:
            total = {**total, "cc_nm": "TOTAL"}
        return {"head": None, "sheets": {"top": {"rows": rows, "total": total or None}, "slips": {"rows": []}, "costs": {"rows": []}}}

    def jump_to_slip(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("slip_seq"):
            raise Invalid("전표 행을 고르십시오.")
        return {"program_id": "FrmWACSlip", "key": {"slip_seq": int(rows[0]["slip_seq"])}}
