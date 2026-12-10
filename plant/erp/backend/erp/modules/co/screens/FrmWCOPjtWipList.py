"""프로젝트재공현황 (ERP 06 5.22절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

- 조회조건: 회계단위*, 기준연월*, 프로젝트유형, 프로젝트.
- 시트: 프로젝트번호, 호기품명, 납품예정일, 납품일, 기말재공금액, 그중 재료비·노무비·경비, 재공 경과월수. 기말재공이 0인 호기는 나오지 않는다.
  결산 결과 `co_unit_cost.end_wip`를 읽기만 한다.
- 마지막 합계 행이 재공품 계정 잔액(05 승인 전표, 그 달 끝까지)과 같아야 한다. 다르면 `balanced`가 거짓이고 화면이 빨간색으로 보인다. 합계 행에 `gl_wip_amt`(재공품 계정 잔액)를
  함께 준다(전체 프로젝트 권한이 있는 사람에게만). 프로젝트유형·프로젝트로 좁히거나 프로젝트 데이터 권한이 일부 프로젝트에만 있으면 전체 잔액과 견줄 수 없어 `balanced`는 비운다.
- 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트는 나오지 않는다.
"""

from __future__ import annotations

from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...pj import services as pj
from .. import cost_report_services as crs

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=170),
    F("deliv_plan_date", "납품예정일", "date", readonly=True, width=100),
    F("deliv_date", "납품일", "date", readonly=True, width=100),
    F("end_wip", "기말재공금액", "amount", amount=True, readonly=True, width=120),
    F("mat_amt", "그중 재료비", "amount", amount=True, readonly=True, width=110),
    F("labor_amt", "그중 노무비", "amount", amount=True, readonly=True, width=110),
    F("exp_amt", "그중 경비", "amount", amount=True, readonly=True, width=110),
    F("wip_months", "재공 경과월수", "int", readonly=True, width=90),
    F("gl_wip_amt", "재공품 계정 잔액", "amount", amount=True, readonly=True, width=120),
    F("balanced", "재공품 계정 일치", "check", hidden=True, readonly=True),
]


@screen("FrmWCOPjtWipList")
class PjtWipListScreen(Screen):
    name = "프로젝트재공현황"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "기준연월", "yyyymm", required=True, default="this_month"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"allow_done": True}),
    ]
    jumps = [Jump(id="to_project", label="프로젝트입력", target="FrmWPJProject", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="프로젝트 재공", key=["pjt_seq", "unit_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        ym = crs.check_ym(cond.get("yyyymm"), "기준연월")
        acc = int(cond["acc_unit_seq"])
        scope = crs.project_scope(s, ctx.user, acc_unit_seq=acc, type_seq=cond.get("type_seq"), pjt_seq=cond.get("pjt_seq"), include_done=True)
        rows = crs.pjt_wip_rows(s, scope, yyyymm=ym)
        total = crs.sum_total(rows, ["end_wip", "mat_amt", "labor_amt", "exp_amt"], pjt_no="합계", balanced=None, gl_wip_amt=None)
        wip = crs.wip_account_seq(s)
        if wip:
            all_projects = pj.accessible_pjt_seqs(s, ctx.user) is None  # 계정 잔액은 회계단위 전체 값이라 전체 프로젝트 권한이 있는 사람에게만 낸다
            if all_projects:
                gl = crs.gl_balance(s, acc, wip, ym)
                total["gl_wip_amt"] = gl
                if not cond.get("type_seq") and not cond.get("pjt_seq"):
                    total["balanced"] = gl == total["end_wip"]
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}}}

    def jump_to_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return crs.project_jump(ctx.session, ctx.user, rows)
