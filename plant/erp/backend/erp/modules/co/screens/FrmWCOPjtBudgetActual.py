"""프로젝트예산대비실적현황 (ERP 06 5.26절, 7.9절) — 프로세스 메뉴 `PJT-004` [PJT] 실행예산/ISSUE(02의 메뉴에 06이 붙인 화면), 조회 화면.

- 조회조건: 사업단위, 계획기간(조회 기간과 겹치는 프로젝트), 프로젝트유형, 프로젝트, 프로젝트번호(`%` 와일드카드), 프로젝트책임부서, ☐완료프로젝트(끄면 완료·중단 프로젝트는 빠진다),
  기준연월*, 집행단계(둘 다·품의·원가), ☐호기별로보기(아래 시트).
- 위 시트: 프로젝트유형, 프로젝트, 프로젝트번호, 계획시작일·종료일, 프로젝트책임자·책임부서, 잠정여부, 재료비·경비·기타금액·합계의 (예산금액, 실적금액).
  2단 머리는 같은 순서의 열로 늘어놓았다 [자체]. **예산금액**은 지금 확정된 최종 차수의 실행예산(02 `confirmed_budget_amounts`, 확정이 없으면 0)이고
  **실적금액**은 원가 단계 누계(`co_pjt_budget_actual.cost_cum`, 기준연월 행)다. 결산 전 달(행이 없거나 `is_final`이 아닌 행)은 `잠정`으로 표시한다.
  예산분류 `재료비`·`경비`가 각 열이고 그 밖의 분류(노무비·외주비)와 예산구조에 없는 원가계정(과목 0)은 기타금액이다 [자체].
- 아래 시트(`detail`, [실적상세조회] = 위 행을 고르면 `select_query`): 예산분류, 예산과목, 예산금액, 품의 단계 집행 누계·집행률, 원가 단계 집행 누계·집행률, 잔여예산(예산 − 둘 중 큰 집행).
  집행단계가 `품의`면 원가 열을, `원가`면 품의 열을 응답의 `columns`로 뺀다. 호기별로보기를 켜면 원가 단계 누계를 호기별 열(`unit_{호기}`, 공통은 `unit_0`)로 나눈다(`co_pjt_cost`).
- 데이터는 결산(과 매일 밤 잠정 집계)이 채우는 `co_pjt_budget_actual`을 읽기만 한다. 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트는 나오지 않는다.
"""

from __future__ import annotations

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...pj import services as pj
from .. import cost_report_services as crs

STAGE_OPTIONS = [Option(value="both", label="둘 다"), Option(value="appro", label="품의"), Option(value="cost", label="원가")]
TOTAL_FIELDS = ["mat_budget", "mat_actual", "exp_budget", "exp_actual", "etc_budget", "etc_actual", "tot_budget", "tot_actual"]


def _amt(name: str, label: str, width: int = 120) -> F:
    return F(name, label, "amount", amount=True, readonly=True, width=width)


COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("type_name", "프로젝트유형", readonly=True, width=130),
    F("pjt_name", "프로젝트", readonly=True, width=200),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("plan_from", "계획시작일", "date", readonly=True, width=100),
    F("plan_to", "계획종료일", "date", readonly=True, width=100),
    F("resp_emp_seq", "프로젝트책임자", "help", help="emp", readonly=True, width=110),
    F("resp_dept_seq", "프로젝트책임부서", "help", help="dept", readonly=True, width=130),
    F("provisional_nm", "잠정여부", readonly=True, width=70),
    _amt("mat_budget", "재료비 예산금액"), _amt("mat_actual", "재료비 실적금액"),
    _amt("exp_budget", "경비 예산금액"), _amt("exp_actual", "경비 실적금액"),
    _amt("etc_budget", "기타금액 예산금액"), _amt("etc_actual", "기타금액 실적금액"),
    _amt("tot_budget", "합계 예산금액"), _amt("tot_actual", "합계 실적금액"),
]
BASE = [
    F("budget_acct_seq", "예산과목", "int", hidden=True),
    F("class_nm", "예산분류", readonly=True, width=90),
    F("budget_acct_nm", "예산과목", readonly=True, width=140),
    _amt("budget_amt", "예산금액"),
]
APPRO = [_amt("appro_cum", "품의 단계 집행 누계"), F("appro_rate", "품의 집행률", "rate", amount=True, readonly=True, width=80)]
COST = [_amt("cost_cum", "원가 단계 집행 누계"), F("cost_rate", "원가 집행률", "rate", amount=True, readonly=True, width=80)]
REMAIN = [_amt("remain_amt", "잔여예산")]
DETAIL_COLS = BASE + APPRO + COST + REMAIN


@screen("FrmWCOPjtBudgetActual")
class PjtBudgetActualScreen(Screen):
    name = "프로젝트예산대비실적현황"
    kind = "조회"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("plan_from", "계획기간(시작)", "date"),
        F("plan_to", "계획기간(끝)", "date"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", help_params={"allow_done": True}),
        F("pjt_no", "프로젝트번호"),
        F("resp_dept_seq", "프로젝트책임부서", "help", help="dept"),
        F("include_done", "완료프로젝트", "check"),
        F("yyyymm", "기준연월", "yyyymm", required=True, default="this_month"),
        F("stage", "집행단계", "select", default="both", options=STAGE_OPTIONS),
        F("by_unit", "호기별로보기", "check"),
    ]
    jumps = [Jump(id="to_project", label="프로젝트입력", target="FrmWPJProject", from_="sheet1"),
             Jump(id="to_budget", label="프로젝트실행예산수립", target="FrmWPJBudget", from_="sheet1")]
    sheets = [
        Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False, total_row=True,
              select_query=True),
        Sheet(id="detail", label="실적상세", key=["budget_acct_seq"], columns=DETAIL_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        ym = crs.check_ym(cond.get("yyyymm"), "기준연월")
        stage = cond.get("stage") or "both"
        if stage not in crs.STAGES:
            raise Invalid("집행단계는 둘 다·품의·원가 중 하나여야 합니다.")
        if key and key.get("pjt_seq") is not None:  # [실적상세조회]: 위 행을 고르면 아래 시트만
            pjt = int(key["pjt_seq"])
            if not pj.has_project_access(s, pjt, ctx.user):
                raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
            by_unit = bool(cond.get("by_unit")) and stage != "appro"
            rows, unit_cols = crs.budget_actual_detail(s, pjt, yyyymm=ym, by_unit=by_unit)
            cols = BASE + (APPRO if stage != "cost" else []) + (COST if stage != "appro" else []) \
                + [_amt(c["name"], f"원가 {c['label']}") for c in unit_cols] + REMAIN
            total = crs.sum_total(rows, ["budget_amt", "appro_cum", "cost_cum", "remain_amt"] + [c["name"] for c in unit_cols], budget_acct_nm="합계")
            return {"head": None, "sheets": {"detail": {"rows": rows, "columns": cols, "total": total}}}
        scope = crs.project_scope(s, ctx.user, biz_unit_seq=cond.get("biz_unit_seq"), type_seq=cond.get("type_seq"), pjt_seq=cond.get("pjt_seq"),
                                  pjt_no=cond.get("pjt_no"), resp_dept_seq=cond.get("resp_dept_seq"), plan_from=cond.get("plan_from"),
                                  plan_to=cond.get("plan_to"), include_done=bool(cond.get("include_done")), only_confirmed=True)
        rows = crs.budget_actual_rows(s, scope, yyyymm=ym)
        for r in rows:
            r["provisional_nm"] = "잠정" if r["provisional"] else "확정"
        fill_help(s, rows, "resp_emp_seq", "emp")
        fill_help(s, rows, "resp_dept_seq", "dept")
        total = crs.sum_total(rows, TOTAL_FIELDS, pjt_name="합계")
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}, "detail": {"rows": []}}}

    def jump_to_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return crs.project_jump(ctx.session, ctx.user, rows)

    def jump_to_budget(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("pjt_seq"):
            raise Invalid("프로젝트 행을 고르십시오.")
        if not pj.has_project_access(ctx.session, int(r["pjt_seq"]), ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        return {"program_id": "FrmWPJBudget", "key": {"pjt_seq": int(r["pjt_seq"])}}
