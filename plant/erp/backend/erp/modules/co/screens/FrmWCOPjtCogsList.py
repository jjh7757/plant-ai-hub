"""프로젝트매출원가조회 (ERP 06 5.23절, 7.7절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

- 조회조건: 회계단위*, 원가연월*~(기간), 프로젝트유형, 프로젝트.
- 시트: 원가연월, 프로젝트번호, 호기품명, 매출원가계상시점, 납품일, 매출액(05 매출 전표), 매출원가(합과 재료비·노무비·경비), 매출총이익, 이익률(%),
  매출원가 전표번호. 매출원가가 0이 아닌 호기(매출원가계상률 1인 호기 — 납품한 호기, 또는 매월 계상 유형)만 나온다. 결산 결과 `co_unit_cost`·`co_cogs_slip`을 읽는다.
- Jump: 전표번호가 있는 행 → 전표입력(05). 프로젝트 → 프로젝트입력(02).
- 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트는 나오지 않는다.
"""

from __future__ import annotations

from decimal import Decimal

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from .. import cost_report_services as crs

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("slip_seq", "전표", "int", hidden=True),
    F("yyyymm", "원가연월", "yyyymm", readonly=True, width=80),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=170),
    F("cogs_point_nm", "매출원가계상시점", readonly=True, width=120),
    F("deliv_date", "납품일", "date", readonly=True, width=100),
    F("sales_amt", "매출액", "amount", amount=True, readonly=True, width=120),
    F("cogs_amt", "매출원가", "amount", amount=True, readonly=True, width=120),
    F("mat_amt", "매출원가 재료비", "amount", amount=True, readonly=True, width=110),
    F("labor_amt", "매출원가 노무비", "amount", amount=True, readonly=True, width=110),
    F("exp_amt", "매출원가 경비", "amount", amount=True, readonly=True, width=110),
    F("gross_amt", "매출총이익", "amount", amount=True, readonly=True, width=120),
    F("profit_rate", "이익률", "rate", amount=True, readonly=True, width=70),
    F("slip_no", "매출원가 전표번호", readonly=True, width=130),
]


@screen("FrmWCOPjtCogsList")
class PjtCogsListScreen(Screen):
    name = "프로젝트매출원가조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("ym_from", "원가연월(시작)", "yyyymm", required=True, default="this_month"),
        F("ym_to", "원가연월(끝)", "yyyymm", required=True, default="this_month"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"allow_done": True}),
    ]
    jumps = [Jump(id="to_slip", label="전표입력", target="FrmWACSlip", from_="sheet1"),
             Jump(id="to_project", label="프로젝트입력", target="FrmWPJProject", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="프로젝트 매출원가", key=["yyyymm", "pjt_seq", "unit_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True, dblclick_jump="to_slip")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        ym_from, ym_to = crs.check_period(cond.get("ym_from"), cond.get("ym_to"))
        acc = int(cond["acc_unit_seq"])
        scope = crs.project_scope(s, ctx.user, acc_unit_seq=acc, type_seq=cond.get("type_seq"), pjt_seq=cond.get("pjt_seq"), include_done=True)
        rows = crs.pjt_cogs_rows(s, scope, acc_unit_seq=acc, ym_from=ym_from, ym_to=ym_to)
        total = crs.sum_total(rows, ["sales_amt", "cogs_amt", "mat_amt", "labor_amt", "exp_amt", "gross_amt"], pjt_no="합계")
        total["profit_rate"] = (Decimal(total["gross_amt"]) * 100 / Decimal(total["sales_amt"])).quantize(Decimal("0.01")) if total["sales_amt"] else None
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}}}

    def jump_to_slip(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("slip_seq"):
            raise Invalid("매출원가 전표가 있는 행을 고르십시오.")
        return {"program_id": "FrmWACSlip", "key": {"slip_seq": int(r["slip_seq"])}}

    def jump_to_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return crs.project_jump(ctx.session, ctx.user, rows)
