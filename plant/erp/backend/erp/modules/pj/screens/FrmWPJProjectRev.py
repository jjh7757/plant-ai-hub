"""프로젝트차수조회 (ERP 02 5.2절 S16, 4.3절) — S15의 [차수조회]가 여는 팝업.

- 위 시트: 그 프로젝트의 차수(차수, 차수생성일·생성자·사유, 프로젝트금액, 계획기간, 계약기간). 행을 고르면(`select_query`) 그 차수의
  계약품목·청구조건·납품품목을 아래 탭에 준다(응답에 있는 시트만 바뀐다).
- [차수비교]: 두 차수를 골라 누르면 달라진 항목을 돌려준다(`result.diff`). 색 표시는 화면 틀이 `result`로 그린다.
- 메뉴 항목은 없다. 프로젝트입력의 Jump `차수조회`가 `{cond: {pjt_no}}`로 연다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, Tab, screen

from .. import project_services as ps
from ..models import PjBillCond, PjContractItem, PjDelivItem, PjProject
from .FrmWPJProject import BILL_COLS, CONTRACT_COLS, DELIV_COLS, HEAD, bill_rows, contract_rows, deliv_rows

REV_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("rev", "차수", readonly=True, width=60),
    F("rev_date", "차수생성일", "date", readonly=True),
    F("rev_by_nm", "차수생성자", readonly=True),
    F("rev_reason", "차수생성사유", readonly=True, width=240),
    F("pjt_amt", "프로젝트금액", "price", readonly=True, amount=True),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("contract_from", "계약시작일", "date", readonly=True),
    F("contract_to", "계약종료일", "date", readonly=True),
]
# 비교할 머리 항목(읽는 값만)
COMPARE_HEAD = [f for f in HEAD if f.name in (
    "pjt_name", "plan_from", "plan_to", "contract_from", "contract_to", "contract_date", "resp_emp_seq", "resp_dept_seq",
    "pm_emp_seq", "pjt_amt", "stock_amt", "nonstock_amt", "unit_count", "note")]


def _readonly(cols):
    return [c.model_copy(update={"readonly": True, "required": False}) for c in cols]


@screen("FrmWPJProjectRev")
class ProjectRevScreen(Screen):
    name = "프로젝트차수조회"
    kind = "조회"
    cond = [F("pjt_no", "프로젝트번호", required=True)]
    tabs = [Tab(id="contract", label="계약품목", blocks=["contract"]), Tab(id="bill", label="청구조건", blocks=["bill"]),
            Tab(id="deliv", label="납품품목", blocks=["deliv"])]
    sheets = [
        Sheet(id="rev", label="차수", key=["pjt_seq", "rev"], columns=REV_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="contract", label="계약품목", key=["serl"], columns=_readonly(CONTRACT_COLS), editable=False, row_add=False,
              row_delete=False),
        Sheet(id="bill", label="청구조건", key=["serl"], columns=_readonly(BILL_COLS), editable=False, row_add=False, row_delete=False),
        Sheet(id="deliv", label="납품품목", key=["serl"], columns=_readonly(DELIV_COLS), editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [Action(id="compare", label="차수비교", need="read", scope="rows")]

    def _project(self, ctx: ScreenContext, pjt_no: str) -> PjProject:
        s = ctx.session
        p = s.scalars(select(PjProject).where(PjProject.pjt_no == pjt_no.strip(), PjProject.is_current == True)).first()  # noqa: E712
        if p is None:
            raise NotFound(f"프로젝트번호 {pjt_no}가 없습니다.")
        if not ps.can_see(s, p, ctx.user):
            raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
        return p

    def _rev_row(self, s, r: PjProject) -> dict:
        from ...hr.models import HrEmp
        from ...sy.models import SyUser

        u = s.get(SyUser, r.created_by) if r.created_by else None
        e = s.get(HrEmp, u.emp_seq) if u is not None and u.emp_seq else None
        return {"pjt_seq": r.pjt_seq, "rev": r.rev, "rev_date": r.created_at.date() if r.created_at else None,
                "rev_by_nm": (e.emp_name if e else (u.user_id if u else None)), "rev_reason": r.rev_reason, "pjt_amt": r.pjt_amt,
                "plan_from": r.plan_from, "plan_to": r.plan_to, "contract_from": r.contract_from, "contract_to": r.contract_to}

    def _revs(self, s, pjt_seq: int) -> list[PjProject]:
        return list(s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq).order_by(PjProject.rev)))

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("pjt_seq") and key.get("rev"):  # 위 시트에서 차수를 골랐다: 아래 탭만 준다
            p = s.get(PjProject, (int(key["pjt_seq"]), key["rev"]))
            if p is None:
                raise NotFound("차수가 없습니다. 다시 조회하십시오.")
            if not ps.can_see(s, p, ctx.user):
                raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
            return {"head": None, "sheets": self._lower(s, p)}
        cur = self._project(ctx, cond["pjt_no"])
        sheets = {"rev": {"rows": [self._rev_row(s, r) for r in self._revs(s, cur.pjt_seq)]}}
        sheets.update(self._lower(s, cur))
        return {"head": None, "sheets": sheets}

    def _lower(self, s, p: PjProject) -> dict:
        return {"contract": {"rows": contract_rows(s, p)}, "bill": {"rows": bill_rows(s, p)}, "deliv": {"rows": deliv_rows(s, p)}}

    def action_compare(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        if len(rows) != 2:
            raise Invalid("비교할 차수를 두 개 고르십시오.")
        a, b = (s.get(PjProject, (int(r["pjt_seq"]), r["rev"])) for r in rows)
        if a is None or b is None or a.pjt_seq != b.pjt_seq:
            raise NotFound("차수를 찾을 수 없습니다. 같은 프로젝트의 두 차수를 고르십시오.")
        if not ps.can_see(s, a, ctx.user):
            raise Forbidden(f"프로젝트 {a.pjt_no}에 대한 권한이 없습니다.")
        a, b = sorted((a, b), key=lambda x: x.rev)
        diff: list[dict] = []
        for f in COMPARE_HEAD:
            if getattr(a, f.name) != getattr(b, f.name):
                diff.append({"area": "head", "field": f.name, "label": f.label, "before": getattr(a, f.name), "after": getattr(b, f.name)})
        for area, model, cols in (("contract", PjContractItem, CONTRACT_COLS), ("bill", PjBillCond, BILL_COLS),
                                  ("deliv", PjDelivItem, DELIV_COLS)):
            ra = {r.serl: r for r in ps.rev_rows(s, model, a)}
            rb = {r.serl: r for r in ps.rev_rows(s, model, b)}
            for serl in sorted(set(ra) | set(rb)):
                if serl not in ra or serl not in rb:
                    diff.append({"area": area, "serl": serl, "field": None, "label": "행",
                                 "before": None if serl not in ra else "있음", "after": None if serl not in rb else "있음"})
                    continue
                for c in cols:
                    if c.name in ("pjt_seq", "rev", "serl") or c.readonly and c.name not in ("amt", "bill_amt", "total_amt", "bill_total"):
                        continue
                    if getattr(ra[serl], c.name, None) != getattr(rb[serl], c.name, None):
                        diff.append({"area": area, "serl": serl, "field": c.name, "label": c.label,
                                     "before": getattr(ra[serl], c.name, None), "after": getattr(rb[serl], c.name, None)})
        return {"message": f"차수 {a.rev}와 {b.rev}: 바뀐 항목 {len(diff)}개", "result": {"rev_a": a.rev, "rev_b": b.rev, "diff": diff}}
