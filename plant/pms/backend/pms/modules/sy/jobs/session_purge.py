"""`SY.SESSION.PURGE` 세션 정리 (설계서 01 6.5절·7.5절). 10분 간격.

끝난(`ended_at`이 있는) 세션과 만료된(`expires_at`이 지난) 세션 행을 지운다. 로그인 기록은 따로 남아 있으므로 세션 행은 지워도 된다.
"""

from __future__ import annotations

from sqlalchemy import delete, or_

from plant_common.jobs import JobContext, JobResult, job

from ..models import SySession


@job("SY.SESSION.PURGE")
def session_purge(ctx: JobContext) -> JobResult:
    n = ctx.session.execute(delete(SySession).where(or_(SySession.ended_at.is_not(None), SySession.expires_at < ctx.now))).rowcount or 0
    return JobResult(processed=n, detail=f"세션 {n}건 정리")
