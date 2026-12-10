"""코드도움 `biz_unit`(사업부). 칸 이름 규칙은 모듈 구현 안내 2절: `biz_unit_seq`, `biz_unit_cd`, `biz_unit_nm`.

사용 중인 사업부만 새 입력에 낸다(5.0절). 조회조건처럼 끝난 것도 찾을 때는 `ctx.include_unused`를 참으로 보낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ..models import SyBizUnit


@codehelp("biz_unit", columns=[("biz_unit_cd", "사업부코드"), ("biz_unit_nm", "사업부명")], value="biz_unit_seq")
def biz_unit_help(h: HelpRequest) -> list[dict]:
    q = select(SyBizUnit).order_by(SyBizUnit.sort_no, SyBizUnit.biz_unit_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(SyBizUnit.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(SyBizUnit.biz_unit_cd.contains(h.q), SyBizUnit.biz_unit_name.contains(h.q)))
    return [{"biz_unit_seq": b.biz_unit_seq, "biz_unit_cd": b.biz_unit_cd, "biz_unit_nm": b.biz_unit_name}
            for b in h.session.scalars(q.limit(h.limit))]
