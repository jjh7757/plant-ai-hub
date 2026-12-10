"""예약 작업 `AP.DAILY` (매일 07:30, 주말 건너뜀, 선행 `SY.ORG.CHECK`·`AL.DAILY`·`EX.DAILY`. 03 7.11절·4.7절). 작업명은 `sy/seed/s160_jobs.py`의 행과 같다.

선행·주말은 `NT.DAILY`와 같은 방식으로 처리 앞에서 확인한다(`nt/jobs/_common.guard`). 한 실행이 `sy_job_run` 한 줄이고 단계마다 건수를 남긴다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.jobs import JobContext, JobResult, job

from gw.modules.nt.jobs._common import guard
from gw.modules.sy.models import SyJobRun

from ..daily import run_daily


@job("AP.DAILY")
def ap_daily(ctx: JobContext) -> JobResult:
    skipped, note = guard(ctx)
    if skipped is not None:
        return skipped
    s = ctx.session
    prev = s.scalar(select(SyJobRun.started_at).where(SyJobRun.job_seq == ctx.job_seq, SyJobRun.run_seq != ctx.run_seq)
                    .order_by(SyJobRun.started_at.desc()))
    since = prev or (ctx.now - timedelta(days=1))  # 지난 실행 시각(없으면 하루 전)
    r = run_daily(s, ctx.now.date(), since=since, at=ctx.now)
    detail = (f"1 오래된 보류 알림 {r['hold']}건 / 2 ERP 회신 없음 {r['erp']}건 / 3 놓친 퇴직·휴직 반영 {r['org']}칸 / "
              f"4 멈춘 문서 {r['stuck']}건(표시 바꿈 {r['stuck_changed']}) / 5 만료된 연동 임시저장 지움 {r['drafts']}건 / "
              f"6 보존 기한 지난 문서 {r['overdue']}건" + (f"; {note}" if note else ""))
    return JobResult(processed=r["hold"] + r["erp"] + r["org"] + r["stuck_changed"] + r["drafts"], warnings=1 if note else 0, detail=detail)
