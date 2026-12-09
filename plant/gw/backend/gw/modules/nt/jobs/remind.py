"""예약 작업 `NT.REMIND` (매일 08:00, 주말 건너뜀, 01 4.7절·7.12절): 리마인더. 확인은 `@nt_remind_check`로 등록된 담당 문서 처리가 한다."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..services import run_remind
from ._common import guard


@job("NT.REMIND")
def remind(ctx: JobContext) -> JobResult:
    skipped, note = guard(ctx)
    if skipped is not None:
        return skipped
    r = run_remind(ctx.session, ctx.now.date(), src="NT.REMIND")
    detail = (f"확인 {r['checked']}, 다시 알림 {r['reminded']}, 닫힘 {r['closed']}, 최대 횟수 소진 {r['limited']}"
              + (f"; {note}" if note else "") + ("; " + " / ".join(r["errors"][:3]) if r["errors"] else ""))
    return JobResult(processed=r["reminded"] + r["limited"], errors=len(r["errors"]), warnings=1 if note else 0, detail=detail)
