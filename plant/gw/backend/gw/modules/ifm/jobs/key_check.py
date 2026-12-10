"""예약 작업 `IF.KEY.CHECK` (매일 05:05, 01 4.7절·7.14절): 겹침이 끝난 옛 키 지우기, 유효기간이 지난 키 만료, 만료 예고."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..keys import check_keys


@job("IF.KEY.CHECK")
def key_check(ctx: JobContext) -> JobResult:
    r = check_keys(ctx.session)
    return JobResult(processed=r["overlap_cleared"] + r["expired"], warnings=r["warned"],
                     detail=f"옛 키 무효 {r['overlap_cleared']}, 만료 {r['expired']}, 만료 예고 {r['warned']}")
