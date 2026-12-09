"""05 검사 기준 화면(05-01·05-16·05-18)이 함께 쓰는 도우미와 코드도움 `qi_insp_item`.

- 공장 칸·데이터 권한(공장)은 01 기준정보 화면의 것을 그대로 쓴다(`md/screens/_common.py`, 8.3절).
- 기능 권한(8.2절)은 화면의 읽고쓰기와 따로라 저장·처리에서 `require_func`로 건다.
- 코드도움 `qi_insp_item`: 사용 중인 01 검사항목. 행 칸은 `insp_item_seq`·`insp_item_cd`·`insp_item_nm`(칸 `insp_item_seq`의 기본 채움과 맞다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdInspItem, MdPlant
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, read_plants, truth
from ...md.screens._doc_common import user_labels
from ...sy.services import has_func

__all__ = ["F", "need_read_plant", "need_write_plant", "plant_cond", "read_plants", "truth", "user_labels", "require_func", "plant_value"]

if "qi_insp_item" not in lookups.LOOKUPS:
    lookups.register_lookup("qi_insp_item", MdInspItem, "insp_item_seq", "insp_item_cd", "insp_item_name")


def require_func(ctx: ScreenContext, func_cd: str, what: str) -> None:
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def plant_value(ctx: ScreenContext, plant_seq: int) -> dict:
    p = ctx.session.get(MdPlant, plant_seq)
    return {"plant_seq": plant_seq, "plant_cd": p.biz_unit_cd if p else None, "plant_nm": p.plant_name if p else None}


@codehelp("qi_insp_item", columns=[("insp_item_cd", "검사항목코드"), ("insp_item_nm", "검사항목")], value="insp_item_seq")
def insp_item_help(h: HelpRequest) -> list[dict]:
    q = select(MdInspItem).where(MdInspItem.use_yn == True, MdInspItem.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdInspItem.insp_item_cd.contains(h.q) | MdInspItem.insp_item_name.contains(h.q))
    return [{"insp_item_seq": i.insp_item_seq, "insp_item_cd": i.insp_item_cd, "insp_item_nm": i.insp_item_name}
            for i in h.session.scalars(q.order_by(MdInspItem.insp_item_cd).limit(h.limit))]
