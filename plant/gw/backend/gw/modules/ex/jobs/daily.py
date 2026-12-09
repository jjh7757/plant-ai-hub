"""예약 작업 `EX.DAILY` (매일 07:20, 주말 건너뜀, 선행 `SY.ORG.CHECK`. 04 7.10절·4.9절). 작업명은 `sy/seed/s160_jobs.py`의 행과 같다.

선행·주말은 `NT.DAILY`·`AP.DAILY`와 같은 방식으로 처리 앞에서 확인한다(`nt/jobs/_common.guard`). 한 실행이 `sy_job_run` 한 줄이고 단계마다 건수를 남긴다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.jobs import JobContext, JobResult, job

from gw.modules.nt.jobs._common import guard
from gw.modules.sy.models import SyJobRun

from ..daily import run_daily


@job("EX.DAILY")
def ex_daily(ctx: JobContext) -> JobResult:
    skipped, note = guard(ctx)
    if skipped is not None:
        return skipped
    s = ctx.session
    prev = s.scalar(select(SyJobRun.started_at).where(SyJobRun.job_seq == ctx.job_seq, SyJobRun.run_seq != ctx.run_seq)
                    .order_by(SyJobRun.started_at.desc()))
    since = prev or (ctx.now - timedelta(days=1))  # 지난 실행 시각(없으면 하루 전)
    r = run_daily(s, ctx.now.date(), since=since, at=ctx.now)
    detail = (f"1 통지 미해결 {r['notify']}건 / 2 확정실패 미해결 {r['fail']}건 / 3 ERP 거절 {r['reject']}건 / 4 짝 불일치 {r['mismatch']}건 / "
              f"5 끝난 작성 건 정리 {r['purged']}건 / 6 EX-DAILY-CHECK {r['sent']}건" + (f"; {note}" if note else ""))
    return JobResult(processed=r["purged"] + r["sent"], warnings=1 if note else 0, detail=detail)
