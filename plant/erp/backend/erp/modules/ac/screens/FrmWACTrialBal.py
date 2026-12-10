"""시산표조회 (ERP 05 5.21절) — 프로세스 메뉴 `ACC-001` [결산] 회계결산.

- 조회조건: 회계단위*, 기간*(시작~끝 연월, `ym_from`·`ym_to`), 승인구분(승인만·전체, 기본 승인만).
  승인만이면 승인된 전표만, 전체면 미승인 전표도 센다.
- 시트: 계정코드, 계정과목, 기초잔액(차·대), 당기 차변·대변, 기말잔액(차·대). 첫 행이 아니라 `total` 행(합계)이다. 합계에서 기초·당기·기말의
  차변 합과 대변 합이 다르면 `balanced`가 거짓이라 화면이 빨간색으로 보인다. 행 두 번 누름 → 계정별원장조회(기간의 첫날~끝날, 그 계정).
- 계산은 `report_services.trial_balance`.
"""

from __future__ import annotations

from datetime import date

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from .. import report_services as rs

COLS = [
    F("acct_seq", "계정", "int", hidden=True),
    F("acct_code", "계정코드", readonly=True, width=90),
    F("acct_name", "계정과목", readonly=True, width=200),
    F("open_dr", "기초잔액(차)", "amount", amount=True, readonly=True),
    F("open_cr", "기초잔액(대)", "amount", amount=True, readonly=True),
    F("dr_amt", "당기 차변", "amount", amount=True, readonly=True),
    F("cr_amt", "당기 대변", "amount", amount=True, readonly=True),
    F("end_dr", "기말잔액(차)", "amount", amount=True, readonly=True),
    F("end_cr", "기말잔액(대)", "amount", amount=True, readonly=True),
    F("balanced", "차대일치", "check", hidden=True, readonly=True),
    # 행 두 번 누름 Jump는 행의 값만 받으므로 원장을 열 조건을 숨은 열로 싣는다
    F("acc_unit_seq", "회계단위", "int", hidden=True),
    F("date_from", "원장 시작일", "date", hidden=True),
    F("date_to", "원장 끝일", "date", hidden=True),
    F("approved", "승인구분", hidden=True),
]


@screen("FrmWACTrialBal")
class TrialBalScreen(Screen):
    name = "시산표조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("ym_from", "기간(시작)", "yyyymm", required=True, default="this_month"),
        F("ym_to", "기간(끝)", "yyyymm", required=True, default="this_month"),
        F("approved", "승인구분", "select", default="Y", options=[Option(value="Y", label="승인만"), Option(value="ALL", label="전체")]),
    ]
    jumps = [Jump(id="to_ledger", label="계정별원장조회", target="FrmWACLedger", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="시산표", key=["acct_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_ledger")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, total = rs.trial_balance(ctx.session, acc_unit_seq=int(cond["acc_unit_seq"]), ym_from=cond["ym_from"], ym_to=cond["ym_to"],
                                       approved_only=cond.get("approved") != "ALL")
        d_from, d_to = rs.ym_start(cond["ym_from"]), date.fromordinal(rs.ym_next_start(cond["ym_to"]).toordinal() - 1)
        for r in rows:
            r.update(balanced=True, acc_unit_seq=int(cond["acc_unit_seq"]), date_from=d_from, date_to=d_to, approved=cond.get("approved") or "Y")
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}}}

    def jump_to_ledger(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("acct_seq"):
            raise Invalid("계정과목 행을 고르십시오.")
        return {"program_id": "FrmWACLedger",
                "cond": {"acc_unit_seq": r.get("acc_unit_seq"), "acct_date_from": r.get("date_from"), "acct_date_to": r.get("date_to"),
                         "acct_seq": int(r["acct_seq"]), "approved": r.get("approved") or "Y"}}
