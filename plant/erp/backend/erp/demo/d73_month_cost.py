"""시연 3가-2b. 2026년 3월 ~ 11월의 비용 현황 송신(IF-PMS-07) (06 설계서 7.9절·9절, PMS 06 7.5절 `ct_receive_cost`).

IF-PMS-07은 프로젝트 × 연월마다 **그 달의** 품의·원가를 싣고, 누계는 PMS가 달을 더해 만든다. 실제 운영에서는 매일 밤 `IF-PMS-07.DAILY`가
그 달의 잠정값을 보내 왔으므로 PMS에는 지난 달들이 이미 있다. 시연 seed는 사건을 뒤에서 한꺼번에 만들기 때문에, 달마다 마지막 날 밤에 그 작업을
한 번씩 돌려 같은 상태를 만든다(같은 키는 덮어쓰므로 매일 돌린 것과 끝 상태가 같다). 이것이 없으면 PMS가 받은 것은 2026-12와 2027-01뿐이라
직접재료비 품의 누계 1,650,000,000원과 검사비 품의 누계 150,000,000원이 PMS에 생기지 않는다.

| 일시 | 일 |
|---|---|
| 2026-03-31 ~ 2026-10-31 달마다 말일 23:30 | 예약 작업 `IF-PMS-07.DAILY` → 그 달 본문(P1. 예산 + 그 달 품의) |
| 2026-12-04 18:05 | 2026-11 확정 본문(P1. 기초 잔액을 넣은 11월 마감 `d72_opening.py` 뒤. 원가 710,000,000은 원가 재시작월 이전의 누계를 11월에 실은 것이다) |

2026-03 ~ 10은 원가 재시작월(`202611`) 이전이라 결산이 없다. 값이 더 바뀌지 않는 달이므로 일일 집계가 확정(`is_confirmed` 참)으로 보낸다(06 7.9절).
재시작월은 `d72_opening.py`가 정하므로 이 단계는 그 뒤에 돈다.
직접 넣은 것은 없다: 예약 작업 본문과 06의 송신 함수(`co/interfaces/pms_budget.py` `send`)를 그 시각에 부른다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock

from ..modules.co.interfaces import pms_budget
from ..modules.co.models import CoPjtBudgetActual
from ..modules.pj.models import PjProject
from . import pu_flow as gw
from . import util as u

ORDER = 73

P1 = "HRS-260302-001"
MONTH_ENDS = ["2026-03-31", "2026-04-30", "2026-05-31", "2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30", "2026-10-31"]
NOV, NOV_SENT_AT = "202611", "2026-12-04 18:05"


def run(s) -> None:
    for day in MONTH_ENDS:
        gw.run_job_here(s, "IF-PMS-07.DAILY", f"{day} 23:30")
        u.mark_outbox_sent(s, delay=timedelta(seconds=8), only=("IF-PMS-07",))
    pjt = s.scalars(select(PjProject).where(PjProject.pjt_no == P1, PjProject.is_current == True)).one()  # noqa: E712
    assert s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == NOV, CoPjtBudgetActual.pjt_seq == pjt.pjt_seq)).first() is not None
    with clock.freeze(u.dt(NOV_SENT_AT)):
        assert pms_budget.send(s, pjt.pjt_seq, NOV)
    u.mark_outbox_sent(s, delay=timedelta(seconds=8), only=("IF-PMS-07",))
    s.flush()
