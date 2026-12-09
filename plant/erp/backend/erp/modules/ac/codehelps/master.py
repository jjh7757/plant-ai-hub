"""회계 기본정보 화면이 쓰는 코드도움 (ERP 05 5.8·5.9절).

| 종류 | 대상 | ctx |
|---|---|---|
| `ac_mgmt_item` | 관리항목(`ac_mgmt_item`). 계정과목등록의 관리항목1~4 | `include_unused`: 사용 중지 포함 |
| `ac_mgmt_item_value` | 같은 관리항목의 값(상위값). 관리항목등록의 오른쪽 시트 | `mgmt_item_seq` |
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from erp.lookups import register_lookup

from ..models import AcMgmtItem, AcMgmtItemValue

register_lookup("ac_mgmt_item", AcMgmtItem, "mgmt_item_seq", "mgmt_name", "mgmt_name")


@codehelp("ac_mgmt_item", columns=[("ac_mgmt_item_nm", "관리항목")], value="ac_mgmt_item_seq")
def mgmt_item_help(h: HelpRequest) -> list[dict]:
    q = select(AcMgmtItem).order_by(AcMgmtItem.mgmt_item_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(AcMgmtItem.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(AcMgmtItem.mgmt_name.contains(h.q))
    return [{"ac_mgmt_item_seq": i.mgmt_item_seq, "ac_mgmt_item_cd": i.mgmt_name, "ac_mgmt_item_nm": i.mgmt_name}
            for i in h.session.scalars(q.limit(h.limit))]


@codehelp("ac_mgmt_item_value", columns=[("ac_mgmt_item_value_cd", "관리항목값코드"), ("ac_mgmt_item_value_nm", "관리항목값")],
          value="ac_mgmt_item_value_seq")
def mgmt_item_value_help(h: HelpRequest) -> list[dict]:
    if not h.ctx.get("mgmt_item_seq"):
        return []
    q = (select(AcMgmtItemValue).where(AcMgmtItemValue.mgmt_item_seq == int(h.ctx["mgmt_item_seq"]))
         .order_by(AcMgmtItemValue.sort_no, AcMgmtItemValue.value_seq))
    if h.q:
        q = q.where(or_(AcMgmtItemValue.value_code.contains(h.q), AcMgmtItemValue.value_name.contains(h.q)))
    return [{"ac_mgmt_item_value_seq": v.value_seq, "ac_mgmt_item_value_cd": v.value_code, "ac_mgmt_item_value_nm": v.value_name}
            for v in h.session.scalars(q.limit(h.limit))]
