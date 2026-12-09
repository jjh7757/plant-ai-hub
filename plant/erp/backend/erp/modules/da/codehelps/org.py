"""코드도움: 사업단위(`biz_unit`), 부서(`dept`), 거래처(`cust`) (ERP 01 5.0절).

행의 칸 이름 약속: `{종류}_seq`(내부 키), `{종류}_cd`(보이는 코드), `{종류}_nm`(이름). 화면의 help 항목이
`charge_dept_seq`면 `help_map`으로 `{"dept_seq": "charge_dept_seq", "dept_cd": "charge_dept_cd", "dept_nm": "charge_dept_nm"}`.
사용 중지·거래중지·종료 부서는 내지 않는다. `ctx.include_unused`가 참이면(조회조건용) 낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ..models import DaBizUnit, DaCust, DaCustKind, DaDept


def _like(col, q):
    return col.contains(q)


@codehelp("biz_unit", columns=[("biz_unit_cd", "사업단위코드"), ("biz_unit_nm", "사업단위명")], value="biz_unit_seq",
          code_auth_kind="사업단위")
def biz_unit_help(h: HelpRequest) -> list[dict]:
    q = select(DaBizUnit).order_by(DaBizUnit.sort_order, DaBizUnit.biz_unit_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaBizUnit.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(_like(DaBizUnit.biz_unit_cd, h.q), _like(DaBizUnit.biz_unit_name, h.q)))
    return [{"biz_unit_seq": b.biz_unit_seq, "biz_unit_cd": b.biz_unit_cd, "biz_unit_nm": b.biz_unit_name}
            for b in h.session.scalars(q.limit(h.limit))]


@codehelp("dept", columns=[("dept_cd", "부서코드"), ("dept_nm", "부서명"), ("biz_unit_nm", "사업단위")], value="dept_seq",
          code_auth_kind="부서")
def dept_help(h: HelpRequest) -> list[dict]:
    q = select(DaDept, DaBizUnit).join(DaBizUnit, DaBizUnit.biz_unit_seq == DaDept.biz_unit_seq, isouter=True)
    if not h.ctx.get("include_unused"):
        today = clock.today()
        q = q.where(DaDept.use_yn == True).where(or_(DaDept.end_date.is_(None), DaDept.end_date >= today))  # noqa: E712
    if h.ctx.get("biz_unit_seq"):
        q = q.where(DaDept.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(or_(_like(DaDept.dept_cd, h.q), _like(DaDept.dept_name, h.q)))
    q = q.order_by(DaDept.sort_order, DaDept.dept_cd).limit(h.limit)
    return [{"dept_seq": d.dept_seq, "dept_cd": d.dept_cd, "dept_nm": d.dept_name,
             "biz_unit_nm": b.biz_unit_name if b else None} for d, b in h.session.execute(q)]


@codehelp("cust", columns=[("cust_cd", "거래처코드"), ("cust_nm", "거래처명"), ("biz_reg_no", "사업자번호"),
                           ("cust_kinds", "거래처종류")], value="cust_seq", code_auth_kind="거래처")
def cust_help(h: HelpRequest) -> list[dict]:
    """`ctx.cust_kind`(1101 코드 또는 이름)를 주면 그 종류를 가진 거래처만 낸다(예: 외주처 창고의 외주거래처)."""
    q = select(DaCust).order_by(DaCust.cust_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaCust.trade_status == code("1104", "거래중"))
    kind = h.ctx.get("cust_kind")
    if kind:
        kcd = kind if str(kind).isdigit() else code("1101", kind)
        q = q.where(DaCust.cust_seq.in_(select(DaCustKind.cust_seq).where(DaCustKind.cust_kind == kcd)))
    if h.q:
        q = q.where(or_(_like(DaCust.cust_cd, h.q), _like(DaCust.cust_name, h.q), _like(DaCust.biz_reg_no, h.q)))
    rows = list(h.session.scalars(q.limit(h.limit)))
    kinds: dict[int, list[str]] = {}
    if rows:
        for k in h.session.scalars(select(DaCustKind).where(DaCustKind.cust_seq.in_([c.cust_seq for c in rows]))):
            kinds.setdefault(k.cust_seq, []).append(code_name(k.cust_kind) or k.cust_kind)
    return [{"cust_seq": c.cust_seq, "cust_cd": c.cust_cd, "cust_nm": c.cust_name, "biz_reg_no": c.biz_reg_no,
             "cust_kinds": ", ".join(kinds.get(c.cust_seq, []))} for c in rows]
