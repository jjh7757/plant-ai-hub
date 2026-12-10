"""예약 작업 `NT.MAIL.SEND` (1분 간격, 01 4.7절·7.12절): 단독 메일 작성·발송(또는 기록만), 다시 보낼 때가 된 메일 재시도."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..mailing import send_pending


@job("NT.MAIL.SEND")
def mail_send(ctx: JobContext) -> JobResult:
    r = send_pending(ctx.session, run_seq=ctx.run_seq, now=ctx.now)
    return JobResult(processed=r["made"] + r["retried"], errors=r["failed"],
                     detail=f"메일 {r['made']}통 만듦, 다시 보냄 {r['retried']}, 보냄·기록만 {r['sent']}, 실패 {r['failed']}")
