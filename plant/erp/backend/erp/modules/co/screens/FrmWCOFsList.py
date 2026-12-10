"""재무제표조회 (ERP 06 5.25절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

- 조회조건: 회계단위*, 기간*(시작~끝 연월), 재무제표종류*(제조원가명세서·손익계산서), 승인구분(승인만·전체, 기본 승인만).
- 시트: 재무제표항목(들여쓰기 트리), 당기 금액, 전기 금액. 양식은 `co_profit_struct`의 그 종류 기본양식이고 금액은 05 승인 전표(시산표 `ac.report_services.trial_balance`와 같은 계산)에서 나온다.
  당기 = 조건의 기간, 전기 = 그 기간을 1년 앞으로 옮긴 같은 기간 [자체]. 양식 항목 아래 매단 계정은 금액이 있는 것만 보인다.
- Jump: 계정 행 → 계정별원장조회(05, 조건의 기간·그 계정).
- 계산은 `cost_report_services.fs_rows`.
"""

from __future__ import annotations

from datetime import date

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ...ac import report_services as rs
from .. import cost_report_services as crs

FS_KINDS = ["제조원가명세서", "손익계산서"]
INDENT = "　"  # 전각 공백: 들여쓰기 한 단계

COLS = [
    F("row_seq", "항목", "int", hidden=True),
    F("level", "단계", "int", hidden=True),
    F("item_kind", "항목구분", hidden=True),
    F("acct_seq", "계정", "int", hidden=True),
    F("item_name", "재무제표항목", readonly=True, width=300),
    F("cur_amt", "당기 금액", "amount", amount=True, readonly=True, width=140),
    F("prev_amt", "전기 금액", "amount", amount=True, readonly=True, width=140),
    # 행 두 번 누름 Jump는 행의 값만 받으므로 원장을 열 조건을 숨은 열로 싣는다
    F("acc_unit_seq", "회계단위", "int", hidden=True),
    F("date_from", "원장 시작일", "date", hidden=True),
    F("date_to", "원장 끝일", "date", hidden=True),
    F("approved", "승인구분", hidden=True),
]


@screen("FrmWCOFsList")
class FsListScreen(Screen):
    name = "재무제표조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("ym_from", "기간(시작)", "yyyymm", required=True, default="this_month"),
        F("ym_to", "기간(끝)", "yyyymm", required=True, default="this_month"),
        F("fs_kind", "재무제표종류", "select", required=True, default=FS_KINDS[0], options=[Option(value=k, label=k) for k in FS_KINDS]),
        F("approved", "승인구분", "select", default="Y", options=[Option(value="Y", label="승인만"), Option(value="ALL", label="전체")]),
    ]
    jumps = [Jump(id="to_ledger", label="계정별원장조회", target="FrmWACLedger", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="재무제표", key=["row_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=False, dblclick_jump="to_ledger")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc = int(cond["acc_unit_seq"])
        if cond["fs_kind"] not in FS_KINDS:
            raise Invalid(f"재무제표종류는 {'·'.join(FS_KINDS)} 중 하나여야 합니다.")
        ym_from, ym_to = crs.check_period(cond.get("ym_from"), cond.get("ym_to"))
        approved = cond.get("approved") or "Y"
        rows = crs.fs_rows(ctx.session, acc_unit_seq=acc, ym_from=ym_from, ym_to=ym_to, fs_kind=cond["fs_kind"], approved_only=approved != "ALL")
        d_from, d_to = rs.ym_start(ym_from), date.fromordinal(rs.ym_next_start(ym_to).toordinal() - 1)
        for r in rows:
            r.update(item_name=INDENT * r["level"] + r["item_name"], acc_unit_seq=acc, date_from=d_from, date_to=d_to, approved=approved)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def jump_to_ledger(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("acct_seq"):
            raise Invalid("계정과목 행을 고르십시오.")
        return {"program_id": "FrmWACLedger",
                "cond": {"acc_unit_seq": r.get("acc_unit_seq"), "acct_date_from": r.get("date_from"), "acct_date_to": r.get("date_to"),
                         "acct_seq": int(r["acct_seq"]), "approved": r.get("approved") or "Y"}}
