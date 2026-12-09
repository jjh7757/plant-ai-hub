"""코드도움 `unit`(호기). 칸: `unit_seq`, `unit_cd`(호기번호), `unit_nm`(호기품명). `ctx.pjt_seq`로 한 프로젝트로 좁힌다. 보이는 프로젝트의 호기만."""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...sy.access import visible_projects
from ..models import MfUnit

lookups.register_lookup("unit", MfUnit, "unit_seq", "erp_unit_no", "unit_name")


@codehelp("unit", columns=[("unit_cd", "호기번호"), ("unit_nm", "호기품명")], value="unit_seq")
def unit_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = select(MfUnit).where(MfUnit.pjt_seq.in_(visible_projects(s, h.user.user_seq))).order_by(MfUnit.pjt_seq, MfUnit.unit_order)
    if h.ctx.get("pjt_seq"):
        q = q.where(MfUnit.pjt_seq == int(h.ctx["pjt_seq"]))
    if h.q:
        q = q.where(or_(MfUnit.erp_unit_no.contains(h.q), MfUnit.unit_name.contains(h.q)))
    return [{"unit_seq": u.unit_seq, "unit_cd": u.erp_unit_no, "unit_nm": u.unit_name} for u in s.scalars(q.limit(h.limit))]
