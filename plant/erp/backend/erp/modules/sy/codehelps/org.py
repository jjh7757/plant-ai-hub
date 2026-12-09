"""코드도움: 회계단위(`acc_unit`), 사업자(`biz_reg`) (ERP 01 5.3·5.4·5.5절의 코드도움 칸).

행의 칸 이름 약속은 `da/codehelps/org.py`와 같다. 사업자는 코드 칸이 사업자번호라 `{종류}_no`다.
사용여부가 꺼진 것은 새 입력에 내지 않는다(5.0절). `ctx.include_unused`가 참이면(조회조건용) 낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...da.models import DaAccUnit, DaBizReg

register_lookup("acc_unit", DaAccUnit, "acc_unit_seq", "acc_unit_cd", "acc_unit_name")
register_lookup("biz_reg", DaBizReg, "biz_reg_seq", "biz_reg_no", "biz_reg_name", code_suffix="_no")


@codehelp("acc_unit", columns=[("acc_unit_cd", "회계단위코드"), ("acc_unit_nm", "회계단위명")], value="acc_unit_seq",
          code_auth_kind="회계단위")
def acc_unit_help(h: HelpRequest) -> list[dict]:
    q = select(DaAccUnit).order_by(DaAccUnit.sort_order, DaAccUnit.acc_unit_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaAccUnit.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(DaAccUnit.acc_unit_cd.contains(h.q), DaAccUnit.acc_unit_name.contains(h.q)))
    return [{"acc_unit_seq": a.acc_unit_seq, "acc_unit_cd": a.acc_unit_cd, "acc_unit_nm": a.acc_unit_name}
            for a in h.session.scalars(q.limit(h.limit))]


@codehelp("biz_reg", columns=[("biz_reg_no", "사업자번호"), ("biz_reg_nm", "사업자명")], value="biz_reg_seq")
def biz_reg_help(h: HelpRequest) -> list[dict]:
    q = select(DaBizReg).order_by(DaBizReg.biz_reg_no, DaBizReg.sub_biz_no)
    if not h.ctx.get("include_unused"):
        q = q.where(DaBizReg.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(DaBizReg.biz_reg_no.contains(h.q.replace("-", "")), DaBizReg.biz_reg_name.contains(h.q)))
    return [{"biz_reg_seq": b.biz_reg_seq, "biz_reg_no": b.biz_reg_no, "biz_reg_nm": b.biz_reg_name}
            for b in h.session.scalars(q.limit(h.limit))]
