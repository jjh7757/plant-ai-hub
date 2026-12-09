"""코드도움: 창고(`wh`) (ERP 01 5.0절, 창고는 5.55절 창고등록의 `da_wh`).

행의 칸 이름 약속은 `org.py`와 같다(`wh_seq`·`wh_cd`·`wh_nm`). 화면의 help 칸이 `in_wh_seq`면 `help_map`으로 바꾸고,
조회 응답에는 `fill_help(s, rows, "in_wh_seq", "wh")`로 `in_wh_cd`·`in_wh_nm`을 채운다.
사용 중지 창고는 내지 않는다(`ctx.include_unused`가 참이면 낸다 — 조회조건용).
`help_params`(ctx)로 좁힌다:
- `biz_unit_seq`: 그 사업단위 창고만.
- `wh_type`: 창고종류(1111). 코드값이나 이름(예 `현장창고`). 쉼표로 여럿을 줄 수 있다.
- `wh_kind`: 창고구분(1110). 코드값이나 이름.
- `cust_seq`: 그 거래처의 창고만(외주처창고).
- `avail_only`: 참이면 가용 창고(`is_avail`)만.
03의 `pu_wh`, 04의 `pd_wh`가 쓰던 조건(사업단위, 창고종류)을 모두 담는다. 그 둘은 쓰던 화면을 위해 남겨 둔다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import DaBizUnit, DaWh

register_lookup("wh", DaWh, "wh_seq", "wh_cd", "wh_name")


def _codes(value, major: str, session) -> list[str]:
    parts = value if isinstance(value, list) else str(value).split(",")
    out = []
    for p in (str(x).strip() for x in parts):
        if p:
            out.append(p if p.isdigit() else code(major, p, session=session))
    return out


@codehelp("wh", columns=[("wh_cd", "창고코드"), ("wh_nm", "창고명"), ("biz_unit_nm", "사업단위"), ("wh_type_nm", "창고종류")],
          value="wh_seq")
def wh_help(h: HelpRequest) -> list[dict]:
    q = select(DaWh, DaBizUnit).join(DaBizUnit, DaBizUnit.biz_unit_seq == DaWh.biz_unit_seq, isouter=True)
    if not h.ctx.get("include_unused"):
        q = q.where(DaWh.use_yn == True)  # noqa: E712
    if h.ctx.get("avail_only"):
        q = q.where(DaWh.is_avail == True)  # noqa: E712
    if h.ctx.get("biz_unit_seq"):
        q = q.where(DaWh.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.ctx.get("wh_type"):
        q = q.where(DaWh.wh_type.in_(_codes(h.ctx["wh_type"], "1111", h.session)))
    if h.ctx.get("wh_kind"):
        q = q.where(DaWh.wh_kind.in_(_codes(h.ctx["wh_kind"], "1110", h.session)))
    if h.ctx.get("cust_seq"):
        q = q.where(DaWh.cust_seq == int(h.ctx["cust_seq"]))
    if h.q:
        q = q.where(or_(DaWh.wh_cd.contains(h.q), DaWh.wh_name.contains(h.q)))
    q = q.order_by(DaWh.sort_order, DaWh.wh_cd).limit(h.limit)
    return [{"wh_seq": w.wh_seq, "wh_cd": w.wh_cd, "wh_nm": w.wh_name, "biz_unit_nm": b.biz_unit_name if b else None,
             "wh_type_nm": code_name(w.wh_type, session=h.session)} for w, b in h.session.execute(q)]
