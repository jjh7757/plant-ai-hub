"""코드도움 `pu_wh`(창고) — 구매 문서의 창고 칸이 쓴다 (ERP 03 5.3·5.5절).

01에는 창고 코드도움이 없어(`da_wh`는 화면이 직접 읽는다) 03이 자기 종류 이름으로 둔다. 04가 `wh`를 따로 등록해도 겹치지 않는다.
행 키는 `pu_wh_seq`·`pu_wh_cd`·`pu_wh_nm`. 사용 중지 창고는 새 입력에 내지 않는다(`ctx.include_unused`가 참이면 모두).
`ctx.biz_unit_seq`를 주면 그 사업단위 창고만.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...da.models import DaWh

register_lookup("pu_wh", DaWh, "wh_seq", "wh_cd", "wh_name")


@codehelp("pu_wh", columns=[("pu_wh_cd", "창고코드"), ("pu_wh_nm", "창고명")], value="pu_wh_seq")
def pu_wh_help(h: HelpRequest) -> list[dict]:
    q = select(DaWh).order_by(DaWh.sort_order, DaWh.wh_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaWh.use_yn == True)  # noqa: E712
    if h.ctx.get("biz_unit_seq"):
        q = q.where(DaWh.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(or_(DaWh.wh_cd.contains(h.q), DaWh.wh_name.contains(h.q)))
    return [{"pu_wh_seq": w.wh_seq, "pu_wh_cd": w.wh_cd, "pu_wh_nm": w.wh_name} for w in h.session.scalars(q.limit(h.limit))]
