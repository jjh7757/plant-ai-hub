"""02-01 양식관리 [본문 틀] 탭의 코드도움: 같은 양식종류의 사용 중인 본문 틀(지금 판) (02 5.1절).

종류 이름 `fm_tpl`. 행의 키는 `fm_tpl_seq`·`fm_tpl_cd`·`fm_tpl_nm`이고 화면의 칸 `tpl_seq`가 화면 틀의 기본 채움 규칙(규격 2.5절)으로 `tpl_cd`·`tpl_nm`을 채운다.
`help_ctx`로 받은 `form_kind`(양식종류 코드 또는 이름)가 있으면 그 종류의 틀만 낸다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen.codehelp import HelpRequest, codehelp

from ..models import FmBodyTpl


@codehelp("fm_tpl", columns=[("fm_tpl_cd", "틀 코드"), ("fm_tpl_nm", "틀 이름")], value="fm_tpl_seq")
def tpl_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = select(FmBodyTpl).where(FmBodyTpl.current_yn == True, FmBodyTpl.use_yn == True).order_by(FmBodyTpl.tpl_cd)  # noqa: E712
    kind = h.ctx.get("form_kind")
    if kind:
        kind_cd = kind if (isinstance(kind, str) and len(kind) == 7 and kind.isdigit()) else code("2501", str(kind), session=s)
        q = q.where(FmBodyTpl.tpl_kind == kind_cd)
    if h.q:
        q = q.where(FmBodyTpl.tpl_name.contains(h.q) | FmBodyTpl.tpl_cd.contains(h.q))
    return [{"fm_tpl_seq": t.tpl_seq, "fm_tpl_cd": t.tpl_cd, "fm_tpl_nm": t.tpl_name} for t in s.scalars(q.limit(h.limit))]
