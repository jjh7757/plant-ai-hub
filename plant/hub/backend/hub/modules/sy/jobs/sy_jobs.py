"""기본 예약 작업(AI 01 9절): `SY.EMP.SYNC` 매일 05:30."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..emp_sync import SyncFailed, sync_employees


@job("SY.EMP.SYNC", lock_min=30)
def emp_sync(ctx: JobContext) -> JobResult:
    try:
        r = sync_employees(ctx.session, full=bool((ctx.params or {}).get("full")))
    except SyncFailed as e:
        return JobResult(errors=1, result="실패", agent_result="실패", agent_detail=str(e)[:500], detail=str(e)[:500])
    return JobResult(processed=r.received, warnings=len(r.warnings), agent_result="성공",
                     detail=(r.text() + ("; " + "; ".join(r.warnings[:10]) if r.warnings else ""))[:2000])
