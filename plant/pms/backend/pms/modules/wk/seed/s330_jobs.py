"""03이 갖는 예약 작업 (PMS 01 4.9절 마지막 문단, 03 7.13절).

`WK.DELAY.JUDGE`(06:00)의 `sy_job` 행은 01 seed(`s140_jobs.py`)가 이미 넣었으므로 여기서 다시 넣지 않는다.
`WK.PERIOD.CLOSE`는 아침 배치 순서에 들지 않는 작업이라 03이 넣는다: 매주 월요일 06:30, 지난 보고차수를 마감해 IF-PMS-05로 보낸다.
처리(`@job`)는 다음 묶음에서 등록한다.
"""

from __future__ import annotations

from datetime import time

from ...sy.seed.s140_jobs import add_job

ORDER = 330


def run(s):
    add_job(s, "보고차수 마감", "WK.PERIOD.CLOSE", "매주", time(6, 30), run_weekday=1, owner_doc="03",
            remark="지난 보고차수를 마감하고 IF-PMS-05 마감 통지(7.13절)")
