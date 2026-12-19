"""조업 패턴 견본: 용접 1작업장 A반의 2교대 편성 (MES 01 3.6·7.16절, 개요 10.2절).

`WC150-A`는 기본이 1교대(주간)이고(패턴 행 없음, 7.9절), 2026-12-18 ~ 2027-01-31은 `2교대(주간·야간)`이다. 사유 "Catch-Up 용접 2교대 편성",
근거 `CU-001`, 등록 오세훈 2026-12-15. 오세훈의 계정이 있어야 하므로 사람 seed(310) 뒤에 돈다. 공장 달력(휴무일·특근일)은 문서가 시연 견본을 정하지
않아 비워 둔다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code
from plant_common.context import use

from ...sy.models import SyUser
from ..models import MdCrew, MdCrewShift

ORDER = 320

REGISTERED_AT = datetime(2026, 12, 15, 9, 0, 0)


def run(s):
    crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    sehun = s.scalars(select(SyUser).where(SyUser.user_id == "170031")).one()
    with use(user_seq=sehun.user_seq, actor_kind="user", actor_label="seed(7.16절 오세훈 등록)"):
        s.add(MdCrewShift(crew_seq=crew.crew_seq, from_date=date(2026, 12, 18), to_date=date(2027, 1, 31),
                          pattern=code("1507", "2교대(주간·야간)", session=s), reason="Catch-Up 용접 2교대 편성",
                          ref_text="CU-001", created_by=sehun.user_seq, created_at=REGISTERED_AT))
        s.flush()
