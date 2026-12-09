"""배부 설정 화면(프로젝트제조배부방법등록·프로젝트별호기배부기준등록)이 쓰는 코드도움 (ERP 06 5.9·5.12절).

| 종류 | 내용 | ctx |
|---|---|---|
| `co_cost_acct` | 원가계정(`co_cost_acct`). 이름은 `(제)급여(제조)` 꼴 | `cost_elem`(원가요소 이름) |
| `co_alloc_basis` | 배부방법의 배부기준. `co_basis`가 수기 기준(5.8절)만 내는 것과 달리 프로젝트배부사용 기준이면 자동계산·수기 모두 낸다 | — |
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from erp.lookups import register_lookup

from ..models import CoAllocBasis, CoCostAcct

register_lookup("co_cost_acct", CoCostAcct, "cost_acct_seq", "cost_acct_name", "cost_acct_name")


@codehelp("co_cost_acct", columns=[("co_cost_acct_nm", "원가계정과목"), ("cost_elem_nm", "원가요소"), ("cost_type_nm", "비용구분")],
          value="co_cost_acct_seq")
def cost_acct_help(h: HelpRequest) -> list[dict]:
    q = select(CoCostAcct).order_by(CoCostAcct.cost_acct_name)
    if h.ctx.get("cost_elem"):
        q = q.where(CoCostAcct.cost_elem == code("8003", h.ctx["cost_elem"], session=h.session))
    if h.q:
        q = q.where(CoCostAcct.cost_acct_name.contains(h.q))
    return [{"co_cost_acct_seq": a.cost_acct_seq, "co_cost_acct_cd": a.cost_acct_name, "co_cost_acct_nm": a.cost_acct_name,
             "cost_elem_nm": code_name(a.cost_elem), "cost_type_nm": code_name(a.cost_type)}
            for a in h.session.scalars(q.limit(h.limit))]


@codehelp("co_alloc_basis", columns=[("co_alloc_basis_nm", "배부기준"), ("is_auto_nm", "자동계산"), ("basis_desc", "배부기준설명")],
          value="co_alloc_basis_seq")
def alloc_basis_help(h: HelpRequest) -> list[dict]:
    q = select(CoAllocBasis).where(CoAllocBasis.use_pjt == True).order_by(CoAllocBasis.sort_no, CoAllocBasis.basis_seq)  # noqa: E712
    if h.q:
        q = q.where(or_(CoAllocBasis.basis_name.contains(h.q), CoAllocBasis.basis_desc.contains(h.q)))
    return [{"co_alloc_basis_seq": b.basis_seq, "co_alloc_basis_cd": b.basis_name, "co_alloc_basis_nm": b.basis_name,
             "is_auto_nm": "자동" if b.is_auto else "수기", "basis_desc": b.basis_desc}
            for b in h.session.scalars(q.limit(h.limit))]
