"""`NT.MAIL.SEND` 즉시 알림 메일 발송 (간격 1분, 설계서 01 4.7·4.9절).

메일 묶음이 `단독`인 대기 알림을 한 통씩 보내고(같은 `merge_key`의 앞 알림이 이미 나갔으면 합침 건너뜀),
실패한 메일의 재시도(5·10분·20분)와 `재발송`으로 `대기`가 된 메일을 보낸다. 끝내 실패하면 `SY-MAIL-FAIL`을 낸다.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..nt_mail import run_mail_send


@job("NT.MAIL.SEND")
def nt_mail_send(ctx: JobContext) -> JobResult:
    stats = run_mail_send(ctx.session, ctx.run_seq)
    return JobResult(processed=stats.sent, errors=stats.failed, warnings=stats.retry, detail=stats.detail())
