"""프로젝트별원가조회 (ERP 06 5.21절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

- 조회조건: 회계단위*, 원가연월*~(기간), 프로젝트유형, 프로젝트, 책임부서, 책임자, PM, ☐호기별로보기, ☐완료 프로젝트 포함(끄면 완료·중단 프로젝트는 빠진다).
- 위 시트: 프로젝트번호, 프로젝트명, (호기별로보기면) 호기품명, 전월재공금액, 당월투입금액(재료비·노무비·경비·그중 외주가공비), 그중 호기직접,
  그중 공통배부, 매출원가, 기말재공금액, 누계투입금액. 검증식(전월재공 + 당월투입 − 매출원가 = 기말재공)이 틀린 행은 `balanced`가 거짓이다.
  결산 결과 `co_unit_cost`를 읽기만 한다(계산은 결산 처리가 한다).
- 아래 시트: 위 행을 고르면(`select_query`) 그 프로젝트(호기별로보기면 그 호기)의 예산과목 × 원가계정 × 원가요소 × 원천별 당월금액·누계금액(`co_pjt_cost`).
- 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트는 나오지 않는다. 계산은 `cost_report_services`.
"""

from __future__ import annotations

from plant_common.errors import Forbidden
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...pj import services as pj
from .. import cost_report_services as crs

AMOUNTS = ["begin_wip", "input_amt", "mat_amt", "labor_amt", "exp_amt", "outsrc_amt", "direct_amt", "alloc_amt", "cogs_amt", "end_wip", "cum_amt"]

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("pjt_name", "프로젝트명", readonly=True, width=200),
    F("unit_name", "호기품명", readonly=True, width=170),
    F("begin_wip", "전월재공금액", "amount", amount=True, readonly=True, width=120),
    F("input_amt", "당월투입금액", "amount", amount=True, readonly=True, width=120),
    F("mat_amt", "당월투입 재료비", "amount", amount=True, readonly=True, width=110),
    F("labor_amt", "당월투입 노무비", "amount", amount=True, readonly=True, width=110),
    F("exp_amt", "당월투입 경비", "amount", amount=True, readonly=True, width=110),
    F("outsrc_amt", "당월투입 그중 외주가공비", "amount", amount=True, readonly=True, width=130),
    F("direct_amt", "그중 호기직접", "amount", amount=True, readonly=True, width=110),
    F("alloc_amt", "그중 공통배부", "amount", amount=True, readonly=True, width=110),
    F("cogs_amt", "매출원가", "amount", amount=True, readonly=True, width=110),
    F("end_wip", "기말재공금액", "amount", amount=True, readonly=True, width=120),
    F("cum_amt", "누계투입금액", "amount", amount=True, readonly=True, width=120),
    F("balanced", "검증식 일치", "check", hidden=True, readonly=True),
]
DETAIL_COLS = [
    F("serl", "순번", "int", hidden=True),
    F("budget_acct_nm", "예산과목", readonly=True, width=130),
    F("cost_acct_nm", "원가계정과목", readonly=True, width=180),
    F("cost_elem_nm", "원가요소", readonly=True, width=80),
    F("src_kind_nm", "원천", readonly=True, width=110),
    F("cur_amt", "당월금액", "amount", amount=True, readonly=True, width=120),
    F("cum_amt", "누계금액", "amount", amount=True, readonly=True, width=120),
]


def scope_of(ctx: ScreenContext, cond: dict):
    return crs.project_scope(ctx.session, ctx.user, acc_unit_seq=int(cond["acc_unit_seq"]), type_seq=cond.get("type_seq"),
                             pjt_seq=cond.get("pjt_seq"), resp_dept_seq=cond.get("resp_dept_seq"), resp_emp_seq=cond.get("resp_emp_seq"),
                             pm_emp_seq=cond.get("pm_emp_seq"), include_done=bool(cond.get("include_done")))


@screen("FrmWCOPjtCostList")
class PjtCostListScreen(Screen):
    name = "프로젝트별원가조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("ym_from", "원가연월(시작)", "yyyymm", required=True, default="this_month"),
        F("ym_to", "원가연월(끝)", "yyyymm", required=True, default="this_month"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"allow_done": True}),
        F("resp_dept_seq", "책임부서", "help", help="dept"),
        F("resp_emp_seq", "책임자", "help", help="emp"),
        F("pm_emp_seq", "PM", "help", help="emp"),
        F("by_unit", "호기별로보기", "check"),
        F("include_done", "완료 프로젝트 포함", "check"),
    ]
    jumps = [Jump(id="to_project", label="프로젝트입력", target="FrmWPJProject", from_="sheet1")]
    sheets = [
        Sheet(id="sheet1", label="프로젝트별 원가", key=["pjt_seq", "unit_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="detail", label="원가 내역", key=["serl"], columns=DETAIL_COLS, editable=False, row_add=False, row_delete=False, total_row=True),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        ym_from, ym_to = crs.check_period(cond.get("ym_from"), cond.get("ym_to"))
        if key and key.get("pjt_seq") is not None:  # 위 행을 고르면 아래 시트만
            pjt = int(key["pjt_seq"])
            if not pj.has_project_access(s, pjt, ctx.user):
                raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
            unit = int(key["unit_seq"]) if key.get("unit_seq") is not None else crs.ALL_UNITS
            rows = crs.pjt_cost_detail(s, pjt, unit, ym_from=ym_from, ym_to=ym_to)
            return {"head": None, "sheets": {"detail": {"rows": rows, "total": crs.sum_total(rows, ["cur_amt", "cum_amt"], budget_acct_nm="합계")}}}
        scope = scope_of(ctx, cond)
        rows = crs.pjt_cost_rows(s, scope, ym_from=ym_from, ym_to=ym_to, by_unit=bool(cond.get("by_unit")))
        total = crs.sum_total(rows, AMOUNTS, pjt_no="합계", balanced=all(r["balanced"] for r in rows))
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}, "detail": {"rows": []}}}

    def jump_to_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return crs.project_jump(ctx.session, ctx.user, rows)
