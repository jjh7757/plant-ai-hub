"""재무/원가계정별금액비교조회 (ERP 06 5.24절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

- 조회조건: 회계단위*, 원가연월*, 계정과목, 비용구분. (설계서는 회계단위에 별표가 없지만 전표를 회계단위로 모으므로 필수로 둔다.)
- 왼쪽 시트(`acct`): 계정과목, 비용구분, 재무회계금액, 원가금액, 차이금액(재무 − 원가). 원가계정범위(`co_cost_acct`)에 든 계정만 나온다.
  - 재무회계금액 = 그 달 승인 전표의 그 계정 행(원가 범위 계정)의 차변 − 대변.
  - 원가금액 = 그 달 결산 실행의 `co_cc_cost` 자체발생액(회계실적 집계를 해야 나온다. 집계가 없으면 0).
- 오른쪽 위(`cc`): 왼쪽 행을 고르면(`select_query`) 그 계정의 코스트센터별 같은 열. 코스트센터가 없는 전표 행은 `코스트센터 없음` 한 줄이다.
- 오른쪽 아래(`cost_acct`): 위 행을 고르면 그 계정·코스트센터의 원가계정과목별 금액.
- 결산 결과를 읽기만 한다. 계산은 `cost_report_services`.
"""

from __future__ import annotations

from plant_common.screen import F, Layout, Screen, ScreenContext, Sheet, screen

from .. import cost_report_services as crs

ACCT_COLS = [
    F("acct_seq", "계정", "int", hidden=True),
    F("acct_code", "계정코드", readonly=True, width=80),
    F("acct_name", "계정과목", readonly=True, width=180),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=70),
    F("fin_amt", "재무회계금액", "amount", amount=True, readonly=True, width=120),
    F("cost_amt", "원가금액", "amount", amount=True, readonly=True, width=120),
    F("diff_amt", "차이금액", "amount", amount=True, readonly=True, width=110),
]
CC_COLS = [
    F("acct_seq", "계정", "int", hidden=True),
    F("cost_type", "비용구분", "code", major="3001", hidden=True),
    F("cc_seq", "코스트센터", "int", hidden=True),
    F("cc_code", "코스트센터코드", readonly=True, width=110),
    F("cc_name", "코스트센터", readonly=True, width=170),
    F("fin_amt", "재무회계금액", "amount", amount=True, readonly=True, width=120),
    F("cost_amt", "원가금액", "amount", amount=True, readonly=True, width=120),
    F("diff_amt", "차이금액", "amount", amount=True, readonly=True, width=110),
]
COST_ACCT_COLS = [
    F("cost_acct_seq", "원가계정", "int", hidden=True),
    F("cost_acct_nm", "원가계정과목", readonly=True, width=200),
    F("amt", "금액", "amount", amount=True, readonly=True, width=120),
]


def _empty() -> dict:
    return {"rows": []}


@screen("FrmWCOFsCompareList")
class FsCompareListScreen(Screen):
    name = "재무/원가계정별금액비교조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
        F("acct_seq", "계정과목", "help", help="co_account"),
        F("cost_type", "비용구분", "code", major="3001"),
    ]
    layout = Layout(left=["acct"], left_width=560)
    sheets = [
        Sheet(id="acct", label="계정과목", key=["acct_seq", "cost_type"], columns=ACCT_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="cc", label="코스트센터별", key=["acct_seq", "cost_type", "cc_seq"], columns=CC_COLS, editable=False, row_add=False,
              row_delete=False, total_row=True, select_query=True),
        Sheet(id="cost_acct", label="원가계정과목", key=["cost_acct_seq"], columns=COST_ACCT_COLS, editable=False, row_add=False,
              row_delete=False, total_row=True),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc = int(cond["acc_unit_seq"])
        ym = crs.check_ym(cond.get("yyyymm"), "원가연월")
        if key and key.get("acct_seq") is not None:
            acct, ct = int(key["acct_seq"]), key.get("cost_type") or None
            if ctx.query_from == "cc" and key.get("cc_seq") is not None:  # 위 행을 고르면 원가계정과목별 금액만
                rows = crs.compare_cost_acct_rows(s, acc_unit_seq=acc, yyyymm=ym, acct_seq=acct, cost_type=ct, cc_seq=int(key["cc_seq"]))
                return {"head": None, "sheets": {"cost_acct": {"rows": rows, "total": crs.sum_total(rows, ["amt"], cost_acct_nm="합계")}}}
            rows = crs.compare_cc_rows(s, acc_unit_seq=acc, yyyymm=ym, acct_seq=acct, cost_type=ct)  # 왼쪽 행을 고르면 코스트센터별
            return {"head": None, "sheets": {"cc": {"rows": rows, "total": crs.sum_total(rows, ["fin_amt", "cost_amt", "diff_amt"], cc_name="합계")},
                                             "cost_acct": _empty()}}
        rows = crs.compare_account_rows(s, acc_unit_seq=acc, yyyymm=ym, acct_seq=cond.get("acct_seq"), cost_type=cond.get("cost_type"))
        total = crs.sum_total(rows, ["fin_amt", "cost_amt", "diff_amt"], acct_name="합계")
        return {"head": None, "sheets": {"acct": {"rows": rows, "total": total}, "cc": _empty(), "cost_acct": _empty()}}
