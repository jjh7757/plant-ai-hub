"""예약 작업 `AL.DAILY` (매일 05:10, 주말에도, 선행 `SY.ORG.CHECK`. 02 7.11절·4.6절). 작업명은 `sy/seed/s160_jobs.py`의 행과 같다."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job

from ...sy.models import SyJobRun
from .. import org_change  # noqa: F401  `@og_listener` 등록(불러오는 것만으로 등록된다)
from ..daily import run_daily


@job("AL.DAILY")
def al_daily(ctx: JobContext) -> JobResult:
    s = ctx.session
    prev = s.scalar(select(SyJobRun.started_at).where(SyJobRun.job_seq == ctx.job_seq, SyJobRun.run_seq != ctx.run_seq)
                    .order_by(SyJobRun.started_at.desc()))
    since = prev or (clock.now() - timedelta(days=1))  # 지난 실행 시각(없으면 하루 전)
    r = run_daily(s, since=since, today=clock.today())
    return JobResult(processed=r["absences"] + r["regs"], warnings=r["checks"],
                     detail=f"상태 바꾼 부재 {r['absences']}, 대체된 판 {r['regs']}, 새 점검 항목 {r['checks']}")
