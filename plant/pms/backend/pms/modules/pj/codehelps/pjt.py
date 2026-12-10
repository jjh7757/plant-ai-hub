"""코드도움 `pjt`(프로젝트) — 프로젝트 안 화면의 필수 조회조건 `프로젝트`와 프로젝트를 고르는 모든 칸이 쓴다.

칸: `pjt_seq`, `pjt_no`(ERP 프로젝트번호), `pjt_nm`(프로젝트명), `status_nm`(판정 상태). 번호·이름 일부로 찾는다.
**부른 사람이 볼 수 있는 프로젝트만 낸다**(01 7.2절 `visible_projects`. 협력업체는 참여한 프로젝트만). 한 줄씩 판정하지 않고 한 줄 조건으로 거른다.
`register_lookup("pjt", …)`는 이 파일이 부른다(`pms/lookups.py`를 고치지 않는다): 칸 이름 `pjt_seq` → `pjt_no`·`pjt_nm`을 `fill_help`가 채운다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code_name
from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...sy.access import visible_projects
from ..models import PjProject

lookups.register_lookup("pjt", PjProject, "pjt_seq", "erp_pjt_no", "pjt_name", code_suffix="_no")


@codehelp("pjt", columns=[("pjt_no", "프로젝트번호"), ("pjt_nm", "프로젝트명"), ("status_nm", "상태")], value="pjt_seq")
def pjt_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = select(PjProject).where(PjProject.pjt_seq.in_(visible_projects(s, h.user.user_seq))).order_by(PjProject.erp_pjt_no)
    if h.q:
        q = q.where(or_(PjProject.erp_pjt_no.contains(h.q), PjProject.pjt_name.contains(h.q)))
    return [{"pjt_seq": p.pjt_seq, "pjt_no": p.erp_pjt_no, "pjt_nm": p.pjt_name, "status_nm": code_name(p.status_cd, session=s)}
            for p in s.scalars(q.limit(h.limit))]
