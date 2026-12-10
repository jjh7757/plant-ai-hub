"""`SY.LOG.PURGE` 기록 보관 정리 (설계서 01 7.10절). 매월 1일 03:00.

`@purge`로 등록된 모든 기록 테이블(01의 것과 다른 문서의 것)에서 보관 기간이 지난 행을 지우고, 성공한 연동 대기열 건의
`payload`는 `01.keep.if_payload_days`가 지나면 비운다(행은 남긴다). 지운 건수는 실행 기록의 상세에 테이블별로 남는다.
기록 테이블을 지우는 곳은 이 작업뿐이다(화면 API에는 UPDATE·DELETE가 없다).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import update

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import JobContext, JobResult, job

from ..models import IfOutbox
from ..purge import purge_all
from ..services import config


@job("SY.LOG.PURGE")
def log_purge(ctx: JobContext) -> JobResult:
    s = ctx.session
    deleted = purge_all(s, ctx.now)
    days = int(config("01.keep.if_payload_days", 30, session=s) or 30)
    cutoff = ctx.now - timedelta(days=days)
    emptied = s.execute(
        update(IfOutbox).where(IfOutbox.state_cd == code("1203", "성공", session=s), IfOutbox.payload.is_not(None),
                               IfOutbox.done_at.is_not(None), IfOutbox.done_at < cutoff).values(payload=None)).rowcount or 0
    parts = [f"{t} {n}건" for t, n in deleted.items() if n] + ([f"if_outbox payload {emptied}건 비움"] if emptied else [])
    total = sum(deleted.values()) + emptied
    return JobResult(processed=total, detail=("지움: " + ", ".join(parts)) if parts else "지울 기록이 없습니다.")


_ = clock
