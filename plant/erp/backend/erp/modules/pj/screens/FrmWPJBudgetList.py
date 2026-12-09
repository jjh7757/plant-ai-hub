"""프로젝트실행예산조회 (ERP 02 5.4절 S28) — 조회 화면. 행을 두 번 누르면 프로젝트실행예산수립(S27)이 그 차수를 연다.

- 조건: 사업단위, 프로젝트유형, 작성부서, 프로젝트, 프로젝트번호(`%` 와일드카드), 완료프로젝트 포함, 중단프로젝트 포함, 차수조회(켜면 모든 차수를 행으로. 끄면 최종 차수만).
  완료·중단 프로젝트는 켜지 않으면 빠진다. 권한 있는 프로젝트만 나온다(8.3절).
- 시트는 2단 머리(1레벨 예산분류 아래 2레벨 예산과목 열들)라서 화면 틀에는 같은 순서의 열로 늘어놓았다 [자체]: 열 제목은 `예산분류 예산과목`이고, 응답의
  `columns`가 예산과목 열을 더한다(열은 예산구조의 2레벨 과목 순서. 미사용 과목은 값이 있을 때만).
- 첫 행(합계)에 열마다 합계를 준다. 금액 권한이 없으면 금액이 가려진다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from .. import budget_services as bs
from .. import project_services as ps
from ..models import PjBudget, PjBudgetRow, PjProject

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("write_dept_seq", "작성부서", "help", help="dept"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
    F("include_done", "완료프로젝트 포함", "check"),
    F("include_stop", "중단프로젝트 포함", "check"),
    F("all_rev", "차수조회", "check"),
]
STATIC_COLS = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=200),
    F("pjt_no", "프로젝트번호", readonly=True, width=140, hidden=True),
    F("rev", "차수", "int", readonly=True, width=50),
    F("is_confirmed", "확정여부", "check", readonly=True, width=70),
    F("appr_status", "결재상태", "code", major="1008", readonly=True, width=80),
    F("total_amt", "합계금액", "amount", readonly=True, amount=True, width=120),
]


def _acct_col(a, up: str | None) -> F:
    return F(f"acct_{a.budget_acct_seq}", f"{up + ' ' if up else ''}{a.acct_name}", "amount", readonly=True, amount=True, width=110)


@screen("FrmWPJBudgetList")
class BudgetListScreen(Screen):
    name = "프로젝트실행예산조회"
    kind = "조회"
    cond = COND
    jumps = [Jump(id="to_budget", label="프로젝트실행예산수립", target="FrmWPJBudget", **{"from": "sheet1"})]
    sheets = [Sheet(id="sheet1", label="실행예산", key=["budget_seq"], columns=STATIC_COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True, dblclick_jump="to_budget")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PjBudget, PjProject).join(PjProject, (PjProject.pjt_seq == PjBudget.pjt_seq) & (PjProject.is_current == True))  # noqa: E712
             .order_by(PjProject.pjt_no, PjBudget.rev))
        skip = [code("7003", n, session=s) for n, on in (("완료", cond.get("include_done")), ("중단", cond.get("include_stop"))) if not on]
        if skip:
            q = q.where(PjProject.status_cd.not_in(skip))
        if not cond.get("all_rev"):
            q = q.where(PjBudget.is_current == True)  # noqa: E712
        for field, col in (("biz_unit_seq", PjProject.biz_unit_seq), ("type_seq", PjProject.type_seq), ("pjt_seq", PjProject.pjt_seq),
                           ("write_dept_seq", PjBudget.write_dept_seq)):
            if cond.get(field):
                q = q.where(col == int(cond[field]))
        if cond.get("pjt_no"):
            q = q.where(PjProject.pjt_no.like(cond["pjt_no"].strip().replace("%", "") + "%"))
        vis = ps.visible_filter(s, ctx.user)
        if vis is not None:
            q = q.where(vis)
        pairs = list(s.execute(q))
        amounts = {b.budget_seq: {r.budget_acct_seq: int(r.req_amt or 0) for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq))}
                   for b, _ in pairs}
        names = bs.acct_names(s)
        used = {a for m in amounts.values() for a in m}
        accts = [a for a in bs.level2_accts(s, include_unused=True) if not a.is_unused or a.budget_acct_seq in used]
        rows, sums = [], {}
        for b, p in pairs:
            r = {c.name: getattr(b, c.name, None) for c in STATIC_COLS}
            r["pjt_no"] = p.pjt_no
            for a in accts:
                v = amounts[b.budget_seq].get(a.budget_acct_seq)
                r[f"acct_{a.budget_acct_seq}"] = v
                sums[a.budget_acct_seq] = sums.get(a.budget_acct_seq, 0) + (v or 0)
            rows.append(r)
        fill_help(s, rows, "pjt_seq", "pjt")
        total = {"pjt_seq_nm": "합계", "total_amt": sum(int(b.total_amt or 0) for b, _ in pairs),
                 **{f"acct_{a.budget_acct_seq}": sums.get(a.budget_acct_seq, 0) for a in accts}}
        cols = STATIC_COLS + [_acct_col(a, names[a.budget_acct_seq][0]) for a in accts]
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total, "columns": cols}}}

    def jump_to_budget(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"key": {"budget_seq": r.get("budget_seq")}}

