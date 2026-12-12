"""승인 예약 작업(AI 01 9절): `AP.EXPIRE` 5분마다, `AP.NOTIFY` 1분마다. 허브 작업자(`hub worker`)가 돈다(실행 키 없음)."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from .. import services as ap


@job("AP.EXPIRE")
def expire(ctx: JobContext) -> JobResult:
    expired, reminded = ap.expire_and_remind(ctx.session)
    return JobResult(processed=len(expired) + len(reminded),
                     detail=f"만료 {len(expired)}건, 다시 알림 {len(reminded)}건"
                            + (f" ({', '.join(expired + reminded)[:1500]})" if expired or reminded else ""))


@job("AP.NOTIFY")
def notify(ctx: JobContext) -> JobResult:
    n = ap.notify_pending(ctx.session)
    return JobResult(processed=n, detail=f"결과 알림 {n}건")
