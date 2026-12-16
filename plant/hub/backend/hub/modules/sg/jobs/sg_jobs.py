"""예약 작업.

- `SG.GRAPH.PURGE` 매일(AI 10 5.3절): `[sg] keep_days_past`(기본 90)일 지난 `지난` 판을 지운다. 대기·적용 판은 지우지 않는다.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from .. import config as sgconfig
from .. import graph as sg


@job("SG.GRAPH.PURGE")
def purge(ctx: JobContext) -> JobResult:
    days = sgconfig.current().keep_days_past
    n = sg.purge_past(ctx.session, days)
    return JobResult(processed=n, detail=f"{days}일 지난 시스템 그래프 판 {n}건 삭제")
