"""06이 갖는 예약 작업 (PMS 06 3.5절 표).

`rp_daily_snapshot`(06:30)의 `sy_job` 행은 01 seed(`s140_jobs.py`)가 이미 넣었으므로 여기서 다시 넣지 않는다.
2차 작업 둘(`rp_load_calc`, `rp_weekly_remind`)은 행만 넣고 `use_yn`을 0으로 둔다. 처리(`@job`)는 다음 묶음에서 등록한다.
"""

from __future__ import annotations

from datetime import time

from ...sy.seed.s140_jobs import add_job

ORDER = 630


def run(s):
    add_job(s, "부하율·가동률 집계", "rp_load_calc", "매일", time(6, 30), prereq=["rp_daily_snapshot"], owner_doc="06", use_yn=False,
            remark="2차. rp_user_load·rp_dept_month·rp_signal_daily·rp_unit_daily 쓰기(3.5절). 일별 집계가 끝난 뒤 시작")
    add_job(s, "주간보고 작성 안내", "rp_weekly_remind", "매주", time(8, 0), run_weekday=5, owner_doc="06", use_yn=False,
            remark="2차. 매주 금요일 08:00, 그 주 내 주간보고가 제출 전인 사람에게 RP_WEEKLY(3.5절)")
