"""예약 작업 `rp_daily_snapshot` (PMS 06 3.5절, 7.1절): 매일 06:30, 선행 `gr.daily`·`MF.DAILY`·`PJ.STATUS` 뒤. 본문은 `snapshot.run`.

기준일은 실행 기록의 날짜(`ctx.now`)다. 01 `지금 실행`(수동)이면 구분 `수동`과 실행자가 `rp_batch_run`에 남는다.
"""

from __future__ import annotations

from plant_common import context as ctxmod
from plant_common.jobs import JobContext, JobResult, job

from .. import services as rp


@job("rp_daily_snapshot")
def run(ctx: JobContext) -> JobResult:
    manual = ctx.run_kind == "수동"
    r = rp.rp_daily_snapshot(ctx.session, base_date=ctx.now.date(), run_kind="수동" if manual else "정기",
                             run_by=ctxmod.current().user_seq if manual else None)
    warns = r.get("warnings") or []
    failed = r.get("status") == "실패"
    return JobResult(processed=r.get("pjt_cnt", 0), errors=1 if failed else 0, warnings=len(warns),
                     detail=(f"프로젝트 {r.get('pjt_cnt', 0)}건, 새 경보 {r.get('ew_new_cnt', 0)}·해소 {r.get('ew_resolved_cnt', 0)}"
                             + (f"; {r['err_msg']}" if r.get("err_msg") else ""))[:500])
