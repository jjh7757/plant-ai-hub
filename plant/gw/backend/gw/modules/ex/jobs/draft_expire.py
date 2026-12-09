"""예약 작업 `EX.DRAFT.EXPIRE` (간격 5분, 04 7.10절·4.9절). 작업명은 `sy/seed/s160_jobs.py`의 행과 같다.

유효 시각이 지난 `작성중` 작성 건을 `만료`로 바꾸고(토큰 지움), 그 작성 건으로 03 문서가 만들어졌으면 기안자에게 `EX-DRAFT-EXPIRED`를 보낸다.
ERP `SY.APPR.EXPIRE`(5분)가 같은 `compose_expires_at`으로 link를 만료시킨다. 실행 기록에 만료 건수를 남긴다.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..drafts import draft_expire_due


@job("EX.DRAFT.EXPIRE")
def ex_draft_expire(ctx: JobContext) -> JobResult:
    n = draft_expire_due(ctx.now, session=ctx.session)
    return JobResult(processed=n, detail=f"만료로 바꾼 작성 건 {n}건")
