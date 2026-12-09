"""프로젝트 기준정보 화면 전용 코드도움 (ERP 02 5.1절 S01·S10·S11·S12).

| 종류 | 쓰는 화면 | 내는 것 |
|---|---|---|
| `pj_type_class` | S01 품목소분류 | 품목생성기본값에 자산분류 `프로젝트제품`으로 있는(미사용 제외) 품목소분류. 사업단위가 달라도 한 번만 |
| `pj_budget_class` | S10 상위항목 | 1레벨 예산분류(미사용 제외) |
| `pj_budget_subject` | S11 [트리에 넣기] | 2레벨 예산과목(미사용 제외). 원가계정은 2레벨 아래에만 둔다 |
| `pj_auth_emp` | S12 권한 사원 | 인적자원(`pj_resource`)에 연결된 사원. 수행조직에 없어도 고를 수 있다(S12) |

행의 칸 이름은 `{종류}_seq`·`{종류}_cd`·`{종류}_nm`이다. `pj_auth_emp`는 사원 칸 규칙(`emp_seq`·`emp_no`·`emp_nm`)으로 낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from erp.modules.da.models import DaDept, DaItemAsset, DaItemClass
from erp.modules.hr.models import HrEmp

from ..models import PjBudgetAcct, PjItemDefault, PjResource


@codehelp("pj_type_class", columns=[("pj_type_class_cd", "분류코드"), ("pj_type_class_nm", "품목소분류")], value="pj_type_class_seq")
def type_class_help(h: HelpRequest) -> list[dict]:
    s = h.session
    asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "프로젝트제품")).first()
    if asset is None:
        return []
    ids = select(PjItemDefault.class_s_seq).where(PjItemDefault.asset_seq == asset.asset_seq,
                                                   PjItemDefault.is_unused == False)  # noqa: E712
    q = select(DaItemClass).where(DaItemClass.class_seq.in_(ids)).order_by(DaItemClass.sort_order, DaItemClass.class_cd)
    if h.q:
        q = q.where(or_(DaItemClass.class_cd.contains(h.q), DaItemClass.class_name.contains(h.q)))
    return [{"pj_type_class_seq": c.class_seq, "pj_type_class_cd": c.class_cd, "pj_type_class_nm": c.class_name}
            for c in s.scalars(q.limit(h.limit))]


def _budget_level(h: HelpRequest, level: int, kind: str) -> list[dict]:
    q = select(PjBudgetAcct).where(PjBudgetAcct.acct_level == level).order_by(PjBudgetAcct.sort_no, PjBudgetAcct.budget_acct_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(PjBudgetAcct.is_unused == False)  # noqa: E712
    if h.q:
        q = q.where(PjBudgetAcct.acct_name.contains(h.q))
    return [{f"{kind}_seq": a.budget_acct_seq, f"{kind}_cd": a.acct_name, f"{kind}_nm": a.acct_name}
            for a in h.session.scalars(q.limit(h.limit))]


@codehelp("pj_budget_class", columns=[("pj_budget_class_nm", "예산분류")], value="pj_budget_class_seq")
def budget_class_help(h: HelpRequest) -> list[dict]:
    return _budget_level(h, 1, "pj_budget_class")


@codehelp("pj_budget_subject", columns=[("pj_budget_subject_nm", "예산과목")], value="pj_budget_subject_seq")
def budget_subject_help(h: HelpRequest) -> list[dict]:
    return _budget_level(h, 2, "pj_budget_subject")


@codehelp("pj_auth_emp", columns=[("emp_no", "사원번호"), ("emp_nm", "성명"), ("dept_nm", "부서"), ("res_nm", "인적자원")],
          value="emp_seq")
def auth_emp_help(h: HelpRequest) -> list[dict]:
    q = (select(HrEmp, DaDept, PjResource.res_name)
         .join(PjResource, PjResource.emp_seq == HrEmp.emp_seq)
         .join(DaDept, DaDept.dept_seq == HrEmp.dept_seq, isouter=True)
         .where(PjResource.is_stopped == False)  # noqa: E712
         .where(or_(HrEmp.work_status.is_(None), HrEmp.work_status != code("2003", "퇴직", session=h.session)))
         .order_by(HrEmp.emp_no))
    if h.q:
        q = q.where(or_(HrEmp.emp_no.contains(h.q), HrEmp.emp_name.contains(h.q)))
    seen: set[int] = set()
    out = []
    for e, d, res in h.session.execute(q.limit(h.limit)):
        if e.emp_seq in seen:
            continue
        seen.add(e.emp_seq)
        out.append({"emp_seq": e.emp_seq, "emp_no": e.emp_no, "emp_nm": e.emp_name, "dept_nm": d.dept_name if d else None,
                    "res_nm": res})
    return out
