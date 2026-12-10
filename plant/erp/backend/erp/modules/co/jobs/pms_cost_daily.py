"""예약 작업 `IF-PMS-07.DAILY` 프로젝트 비용 현황 송신(PMS) — ERP 06 7.9절 "매일 밤 예약", 3.1절 자체 3.

`sy_job` 행은 `seed/s630_co_base.py`가 넣었다(매일 23:30). 환경설정(원가) `DAILY_PROVISIONAL`(일일 잠정 원가 집계 사용)이 꺼져 있으면 아무것도 하지 않는다.
본문은 `budget_actual_services.daily`: 그 달 잠정 원가(`co_pjt_cost` 잠정 행) → 예산 대비 실적의 그 달 행(잠정) → IF-PMS-07(확정 N) 대기열.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..budget_actual_services import daily
from ..master_services import get_env

TASK = "IF-PMS-07.DAILY"


@job(TASK)
def send_daily_costs(ctx: JobContext) -> JobResult:
    s = ctx.session
    row = get_env(s, 1, "DAILY_PROVISIONAL")
    if row is None or row.env_value != "1":
        return JobResult(processed=0, detail="환경설정(원가) 일일 잠정 원가 집계 사용이 꺼져 있습니다.")
    sent, rows, warns = daily(s, ctx.now.date())
    return JobResult(processed=sent, warnings=len(warns), detail=f"잠정 원가 {rows}행, 송신 {sent}건" + (f". 경고: {'; '.join(warns[:5])}" if warns else ""))
