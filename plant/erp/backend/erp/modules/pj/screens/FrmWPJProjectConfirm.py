"""프로젝트확정처리 (ERP 02 5.2절 S18, 4.2절, 7.3절, 8.2·8.3절) — 처리 화면. [일괄확정처리]·[일괄확정취소].

- 확정은 01의 확정권한(`check_confirm("프로젝트")`)이 있는 사람만 한다. 확정 전에 7.3절 점검을 하고 하나라도 걸리면 그 프로젝트는
  확정하지 않는다(사유는 `확정점검결과` 열과 처리 결과에 나온다). 확정되면 책임자·PM을 프로젝트권한에 넣고 IF-PMS-02를 대기열에 쌓는다.
- 확정취소는 프로젝트를 원천으로 한 문서(재료자원·실행예산·구매요청·출고·거래명세서 …)가 하나라도 있으면 막는다(4.2절).
- 고른 프로젝트마다 따로 처리한다. 걸린 프로젝트가 있어도 나머지는 처리하고, 모두 못 하면 409로 사유를 돌려준다.
- 진행구분은 작성·확정만 나온다(완료·중단은 S19).
"""

from __future__ import annotations

from decimal import Decimal

from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help  # noqa: F401

from ...sy.services import check_confirm
from .. import project_services as ps
from .FrmWPJProjectList import COND, COND_MORE, ProjectJumps, JUMPS, fill_rows  # noqa: F401

CONFIRM_COND = COND  # 진행구분은 작성·확정만 나온다(조회 처리가 거른다)
COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("rev", "차수", readonly=True, hidden=True),
    F("is_confirmed", "확정", "check", readonly=True),
    F("status_cd", "진행구분", "code", major="7003", readonly=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True, width=240),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("contract_from", "계약시작일", "date", readonly=True),
    F("contract_to", "계약종료일", "date", readonly=True),
    F("contract_date", "계약일", "date", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("cust_seq", "거래처", "help", help="cust", readonly=True),
    F("sales_basis_cd", "매출인식기준", "code", major="7001", readonly=True),
    F("pjt_amt", "프로젝트금액", "price", readonly=True, amount=True),
    F("bill_state", "계약청구조건 작성여부", readonly=True),
    F("unit_count", "호기수", "int", readonly=True),
    F("check_result", "확정점검결과", readonly=True, width=320),
]


@screen("FrmWPJProjectConfirm")
class ProjectConfirmScreen(ProjectJumps, Screen):
    name = "프로젝트확정처리"
    kind = "처리"
    cond = CONFIRM_COND
    jumps = JUMPS
    actions = [
        Action(id="confirm", label="일괄확정처리", need="rw", scope="rows", ask="고른 프로젝트를 확정하시겠습니까?"),
        Action(id="unconfirm", label="일괄확정취소", need="rw", scope="rows", ask="고른 프로젝트의 확정을 취소하시겠습니까?"),
    ]
    sheets = [Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        projects = ps.filter_projects(s, ctx.user, cond, statuses=("작성", "확정"))
        rows = []
        for p in projects:
            r = {f.name: getattr(p, f.name, None) for f in COLS}
            r["bill_state"] = ps.bill_condition_state(s, p)
            if ps.status_of(p) == "작성":
                why = ps.confirm_check(s, p)
                r["check_result"] = " ".join(why) if why else "점검 통과"
            else:
                r["check_result"] = None
            rows.append(r)
        return {"head": None, "sheets": {"sheet1": {"rows": fill_rows(s, rows)}}}

    def _targets(self, ctx: ScreenContext, rows: list[dict]):
        if not rows:
            raise Invalid("처리할 프로젝트를 고르십시오.")
        return [ps.get_current(ctx.session, int(r["pjt_seq"]), ctx.user) for r in rows]

    def action_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        check_confirm("프로젝트", ctx.user, session=s)
        done, failed = [], []
        for p in self._targets(ctx, rows):
            if ps.status_of(p) != "작성":
                failed.append({"pjt_no": p.pjt_no, "reasons": [f"작성 상태가 아닙니다(지금 {code_name(p.status_cd)})."]})
                continue
            why = ps.confirm_project(s, p, ctx.user)
            (failed if why else done).append({"pjt_no": p.pjt_no, "reasons": why} if why else {"pjt_no": p.pjt_no})
        return _result("확정", done, failed)

    def action_unconfirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        check_confirm("프로젝트", ctx.user, cancel=True, session=s)
        done, failed = [], []
        for p in self._targets(ctx, rows):
            if ps.status_of(p) != "확정":
                failed.append({"pjt_no": p.pjt_no, "reasons": [f"확정 상태가 아닙니다(지금 {code_name(p.status_cd)})."]})
                continue
            why = ps.unconfirm_project(s, p)
            (failed if why else done).append({"pjt_no": p.pjt_no, "reasons": [why]} if why else {"pjt_no": p.pjt_no})
        return _result("확정취소", done, failed)


def _result(what: str, done: list[dict], failed: list[dict]) -> dict:
    text = " / ".join(f"{f['pjt_no']}: {' '.join(f['reasons'])}" for f in failed)
    if failed and not done:
        raise Conflict(f"{what}하지 못했습니다. {text}")
    msg = f"{len(done)}건을 {what}했습니다."
    if failed:
        msg += f" {len(failed)}건은 {what}하지 못했습니다. {text}"
    return {"message": msg, "result": {"done": done, "failed": failed}}


_ = Decimal
