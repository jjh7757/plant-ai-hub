"""예약 작업 `NT.DAILY` (매일 08:10, 주말 건너뜀, 01 4.7절·7.12절): 일일 규칙의 대상 추출(`@nt_extractor`)과 개인별 일일 알림 메일."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..mailing import send_daily
from ..services import run_extractors
from ._common import guard


@job("NT.DAILY")
def daily(ctx: JobContext) -> JobResult:
    skipped, note = guard(ctx)
    if skipped is not None:
        return skipped
    day = ctx.now.date()
    ex = run_extractors(ctx.session, day, src="NT.DAILY")
    ml = send_daily(ctx.session, day, run_seq=ctx.run_seq)
    detail = (f"추출 규칙 {ex['rules']}개에서 알림 {ex['put']}건, 일일 메일 {ml['mails']}통(알림 {ml['items']}건), 실패 {ml['failed']}"
              + (f"; {note}" if note else "") + ("; " + " / ".join(ex["errors"][:3]) if ex["errors"] else ""))
    return JobResult(processed=ex["put"] + ml["mails"], errors=len(ex["errors"]) + ml["failed"], warnings=1 if note else 0,
                     detail=detail)
