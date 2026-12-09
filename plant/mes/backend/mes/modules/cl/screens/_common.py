"""05 계측기 화면(05-13~05-15)이 함께 쓰는 도우미와 코드도움 `cl_gauge`.

- 공장 칸·데이터 권한(공장)은 01 기준정보 화면의 것을 그대로 쓴다(`md/screens/_common.py`, 8.3절).
- 기능 권한(8.2절)은 화면의 읽고쓰기와 따로라 저장 처리에서 `require_func`로 건다(버튼은 `Action(action_cd=…)`).
- 코드도움 `cl_gauge`: 사용 중인(폐기 아닌) 계측기. 행 칸은 `gauge_seq`·`gauge_cd`(계측기번호)·`gauge_nm`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdPlant
from ...md.screens._common import audit_cols, fill_audit, need_read_plant, need_write_plant, plant_cond, read_plants, truth, write_plants
from ...md.screens._doc_common import user_labels
from ...sy.services import code, has_func
from ..models import ClGauge

__all__ = ["F", "audit_cols", "fill_audit", "need_read_plant", "need_write_plant", "plant_cond", "read_plants", "write_plants", "truth",
           "user_labels", "require_func", "plant_value", "gauge_cond", "SELF_PARTNER"]

SELF_PARTNER = [{"value": "own", "label": "자사"}, {"value": "partner", "label": "협력사"}]

if "cl_gauge" not in lookups.LOOKUPS:
    lookups.register_lookup("cl_gauge", ClGauge, "gauge_seq", "gauge_no", "gauge_name", code_suffix="_cd")


def require_func(ctx: ScreenContext, func_cd: str, what: str) -> None:
    """기능 권한(8.2절)이 없으면 403."""
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def plant_value(ctx: ScreenContext, plant_seq: int) -> dict:
    """Jump로 다른 화면의 조회조건 `공장`을 채울 때의 값(코드도움 칸은 `_cd`·`_nm`도 함께)."""
    p = ctx.session.get(MdPlant, plant_seq)
    return {"plant_seq": plant_seq, "plant_cd": p.biz_unit_cd if p else None, "plant_nm": p.plant_name if p else None}


def gauge_cond(ctx: ScreenContext, g: ClGauge) -> dict:
    return {**plant_value(ctx, g.plant_seq), "gauge_no": g.gauge_no}


@codehelp("cl_gauge", columns=[("gauge_cd", "계측기번호"), ("gauge_nm", "이름")], value="gauge_seq")
def gauge_help(h: HelpRequest) -> list[dict]:
    from ...sy.services import data_scope

    s = h.session
    plants = data_scope(h.user, "공장", session=s)["read"]
    q = select(ClGauge).where(ClGauge.status != code("5526", "폐기", session=s), ClGauge.plant_seq.in_(plants or [-1]))
    plant = (h.ctx or {}).get("plant_seq")
    if plant:
        q = q.where(ClGauge.plant_seq == int(plant))
    if h.q:
        q = q.where(ClGauge.gauge_no.contains(h.q) | ClGauge.gauge_name.contains(h.q))
    return [{"gauge_seq": g.gauge_seq, "gauge_cd": g.gauge_no, "gauge_nm": g.gauge_name} for g in s.scalars(q.order_by(ClGauge.gauge_no).limit(h.limit))]
