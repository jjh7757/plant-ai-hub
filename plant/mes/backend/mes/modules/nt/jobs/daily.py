"""nt의 예약 작업 (MES 01 4.8절 표).

- `NT.DAILY`(매일 06:30, 선행 `SY.MD.CHECK` 외 아침 배치 전부): 일일 규칙의 대상을 추출해 알림을 넣고, 일일 알림 메일을 수신자마다
  한 통으로 묶어 보낸다(7.12절). 기준일은 실행기가 준 `ctx.base_date`다.
- `NT.MAIL.SEND`(간격 1분): 보낼 때가 된 대기 메일을 보낸다(SMTP가 꺼져 있으면 `기록만`, 실패하면 5·10·20분 뒤 다시).
"""

from __future__ import annotations

from ...sy.job_services import JobContext, JobResult, job
from .. import extractors  # noqa: F401  일일 추출 처리 등록
from ..services import deliver_mails, nt_daily


@job("NT.DAILY")
def daily(ctx: JobContext) -> JobResult:
    r = nt_daily(ctx.base_date, session=ctx.session)
    detail = f"규칙 {r.rules_run}개, 알림 {r.items}건, 메일 {r.mails}통, 발송 결과 {r.sent}"
    if r.details:
        detail += " / " + "; ".join(r.details)
    return JobResult(processed=r.items, warnings=r.warnings, errors=r.errors, detail=detail[:2000])


@job("NT.MAIL.SEND")
def mail_send(ctx: JobContext) -> JobResult:
    out = deliver_mails(now=ctx.now, session=ctx.session)
    return JobResult(processed=out["발송"] + out["기록만"], errors=out["실패"],
                     detail=f"발송 {out['발송']}, 기록만 {out['기록만']}, 실패 {out['실패']}, 다시 보냄 예약 {out['대기']}")
