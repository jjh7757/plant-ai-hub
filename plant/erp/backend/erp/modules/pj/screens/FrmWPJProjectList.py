"""프로젝트조회 (ERP 02 5.2절 S17) — 조회 화면. 행을 두 번 누르면 프로젝트입력(S15)이 그 프로젝트를 연다.

- 조건: 사업단위, 계획기간(조회 기간과 겹치는 프로젝트), 작성일, 프로젝트유형, 프로젝트명, 프로젝트번호(`%` 와일드카드), 매출인식기준, 진행구분,
  거래처, 책임부서, 책임자, PM, 추가조건(내외구분, 관련프로젝트, 등급). 현재 차수만 나온다.
- 권한 있는 프로젝트만 나온다(8.3절). 작성 상태 프로젝트는 작성자·책임자·PM도 본다(`project_services.can_see`).
- 첫 행(합계)에 프로젝트금액 합계를 준다. 금액 권한이 없으면 가려진다.
"""

from __future__ import annotations

from decimal import Decimal

from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from .. import project_services as ps
from ..models import PjProject
from ..services import current_project  # noqa: F401
from .FrmWPJProject import SEC_OPTIONS

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("plan_from", "계획기간(시작)", "date"),
    F("plan_to", "계획기간(끝)", "date"),
    F("write_date_from", "작성일(시작)", "date"),
    F("write_date_to", "작성일(끝)", "date"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_name", "프로젝트명"),
    F("pjt_no", "프로젝트번호"),
    F("sales_basis_cd", "매출인식기준", "code", major="7001"),
    F("status_cd", "진행구분", "code", major="7003"),
    F("cust_seq", "거래처", "help", help="cust"),
    F("resp_dept_seq", "책임부서", "help", help="dept"),
    F("resp_emp_seq", "책임자", "help", help="emp"),
    F("pm_emp_seq", "PM", "help", help="emp"),
]
COND_MORE = [
    F("dom_exp_cd", "내외구분", "code", major="1103"),
    F("related_pjt_seq", "관련프로젝트", "help", help="pjt"),
    F("sec_grade", "등급", "select", options=SEC_OPTIONS),
]

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("rev", "차수", readonly=True, width=50),
    F("is_confirmed", "확정", "check", readonly=True),
    F("status_cd", "진행구분", "code", major="7003", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True, width=240),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("item_seq", "대표품명", "help", help="item", readonly=True),
    F("unit_count", "호기수", "int", readonly=True),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("contract_from", "계약시작일", "date", readonly=True),
    F("contract_to", "계약종료일", "date", readonly=True),
    F("contract_date", "계약일", "date", readonly=True),
    F("cust_seq", "매출처", "help", help="cust", readonly=True),
    F("pjt_amt", "프로젝트금액", "price", readonly=True, amount=True),
    F("resp_dept_seq", "책임부서", "help", help="dept", readonly=True),
    F("resp_emp_seq", "책임자", "help", help="emp", readonly=True),
    F("pm_emp_seq", "PM", "help", help="emp", readonly=True),
]

HELP_FIELDS = (("type_seq", "pj_type"), ("biz_unit_seq", "biz_unit"), ("cust_seq", "cust"), ("resp_dept_seq", "dept"),
               ("resp_emp_seq", "emp"), ("pm_emp_seq", "emp"), ("item_seq", "item"))
JUMPS = [
    Jump(id="to_org", label="프로젝트수행조직등록", target="FrmWPJOrg", **{"from": "sheet1"}),
    Jump(id="to_budget", label="프로젝트실행예산수립", target="FrmWPJBudget", **{"from": "sheet1"}),
    Jump(id="to_wbs", label="프로젝트WBS등록", target="FrmWPJWbs", **{"from": "sheet1"}),
    Jump(id="to_bom", label="프로젝트재료자원등록", target="FrmWPJBom", **{"from": "sheet1"}),
]


def fill_rows(s, rows: list[dict]) -> list[dict]:
    for field, kind in HELP_FIELDS:
        fill_help(s, rows, field, kind)
    return rows


def list_rows(s, projects: list[PjProject], cols) -> list[dict]:
    return fill_rows(s, [{f.name: getattr(p, f.name, None) for f in cols} for p in projects])


class ProjectJumps:
    """S17·S18이 같이 쓰는 Jump 처리. 대상 화면은 프로젝트(`pjt_seq`)를 조회조건으로 받는다."""

    def _cond(self, rows):
        return {"cond": {"pjt_seq": rows[0].get("pjt_seq")}} if rows and rows[0].get("pjt_seq") else {"cond": {}}

    def jump_to_org(self, ctx, rows):
        return self._cond(rows)

    def jump_to_budget(self, ctx, rows):
        return self._cond(rows)

    def jump_to_wbs(self, ctx, rows):
        return self._cond(rows)

    def jump_to_bom(self, ctx, rows):
        return self._cond(rows)


@screen("FrmWPJProjectList")
class ProjectListScreen(ProjectJumps, Screen):
    name = "프로젝트조회"
    kind = "조회"
    cond = COND
    cond_more = COND_MORE
    jumps = [Jump(id="to_project", label="프로젝트입력", target="FrmWPJProject", **{"from": "sheet1"})] + JUMPS
    sheets = [Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_project")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        projects = ps.filter_projects(s, ctx.user, cond)
        rows = list_rows(s, projects, COLS)
        total = sum((Decimal(p.pjt_amt or 0) for p in projects), Decimal(0))
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": {"pjt_name": "합계", "pjt_amt": total}}}}

    def jump_to_project(self, ctx, rows):
        r = rows[0] if rows else {}
        return {"key": {"pjt_seq": r.get("pjt_seq"), "rev": r.get("rev")}}
