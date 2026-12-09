"""코드도움: 생산 화면용 창고(`pd_wh`) (ERP 04 5.1.5·5.1.7절).

01에는 창고 코드도움이 없어 04가 쓸 만큼만 따로 둔다(종류 이름을 `pd_wh`로 해 다른 모듈이 `wh`를 만들어도 겹치지 않는다).
행의 칸 이름 약속은 ERP 01과 같다(`{종류}_seq`, `{종류}_cd`, `{종류}_nm`). 사용 중지 창고는 새 입력에 내지 않는다(`ctx.include_unused`가 참이면 낸다).
`ctx.wh_type`(창고종류 이름, 예 `현장창고`)·`ctx.biz_unit_seq`로 거를 수 있다. 워크센터등록(`FrmWPDWorkcenter`)에서 부르면 창고종류를
기본으로 `현장창고`에 맞춘다(5.1.5절 "현장창고는 01 창고 중 창고종류가 현장창고인 것").
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...da.models import DaWh

register_lookup("pd_wh", DaWh, "wh_seq", "wh_cd", "wh_name")


@codehelp("pd_wh", columns=[("pd_wh_cd", "창고코드"), ("pd_wh_nm", "창고명"), ("wh_type_nm", "창고종류")], value="pd_wh_seq")
def pd_wh_help(h: HelpRequest) -> list[dict]:
    q = select(DaWh).order_by(DaWh.wh_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaWh.use_yn == True)  # noqa: E712
    kind = h.ctx.get("wh_type") or ("현장창고" if h.program_id == "FrmWPDWorkcenter" else None)
    if kind:
        q = q.where(DaWh.wh_type == (kind if str(kind).isdigit() else code("1111", kind, session=h.session)))
    if h.ctx.get("biz_unit_seq"):
        q = q.where(DaWh.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(or_(DaWh.wh_cd.contains(h.q), DaWh.wh_name.contains(h.q)))
    return [{"pd_wh_seq": w.wh_seq, "pd_wh_cd": w.wh_cd, "pd_wh_nm": w.wh_name,
             "wh_type_nm": code_name(w.wh_type, session=h.session)} for w in h.session.scalars(q.limit(h.limit))]
