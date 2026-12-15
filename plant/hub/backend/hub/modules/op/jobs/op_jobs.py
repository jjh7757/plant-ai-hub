"""예약 작업.

- `OP.ALERT.NOTIFY` 1분마다(AI 02 4.5절): 심각도 상 경보를 IT-OPS에게 바로 알린다.
- `OP.ALERT.INVESTIGATE` 1분마다(9절): 상 경보의 조사 건을 열어 조사 에이전트를 부르고, 기한이 지난 건을 닫는다.
- `OP.CHECK.PURGE` 매일(4.6절): 보관 기간이 지난 점검 이력을 지운다.
- `OP.RECORD.PURGE` 매시간(AI 06 2절): 48시간 지난 수집 기록을 지운다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job
from plant_common.system import cfg

from ...bf.services import SEND_FAIL, SEND_NONE
from .. import investigate as inv
from .. import services as op
from ..models import RECORD_KEEP_HOURS, OpCheckLog, OpRecord
from ..monitor import keep_days


@job("OP.ALERT.NOTIFY")
def notify(ctx: JobContext) -> JobResult:
    r = op.notify_high(ctx.session)
    if r["result"] is None:
        return JobResult(processed=0, detail="알릴 상 경보 없음")
    detail = f"새 경보 {r['new']}건, 메일에 실은 경보 {r['mailed']}건({r['result']})" + (f", 기다림 {r['waiting']}건" if r["waiting"] else "")
    return JobResult(processed=r["mailed"], errors=int(r["result"] in (SEND_FAIL, SEND_NONE)), detail=detail)


@job("OP.ALERT.INVESTIGATE")
def investigate(ctx: JobContext) -> JobResult:
    r = inv.open_and_call(cfg().database)  # 조사 건을 먼저 커밋해야 하므로 작업의 세션을 쓰지 않는다
    if r["agent"] is None and not r["failed"]:
        return JobResult(processed=0, detail="설치된 조사 에이전트 없음")
    detail = f"조사 건 {r['opened']}건 열고 {r['called']}건 부름" + (f", 기다리는 경보 {r['waiting']}건" if r["waiting"] else "") + (
        f", 결과 없이 닫음 {r['failed']}건" if r["failed"] else "")
    return JobResult(processed=r["called"], errors=r["failed"], result="실패" if r["failed"] else None, detail=detail)


@job("OP.CHECK.PURGE")
def purge(ctx: JobContext) -> JobResult:
    days = keep_days(ctx.session)
    n = ctx.session.execute(delete(OpCheckLog).where(OpCheckLog.at < clock.now() - timedelta(days=days))).rowcount or 0
    return JobResult(processed=n, detail=f"{days}일 지난 점검 이력 {n}건 삭제")


@job("OP.RECORD.PURGE")
def purge_records(ctx: JobContext) -> JobResult:
    n = ctx.session.execute(delete(OpRecord).where(OpRecord.at < clock.now() - timedelta(hours=RECORD_KEEP_HOURS))).rowcount or 0
    return JobResult(processed=n, detail=f"{RECORD_KEEP_HOURS}시간 지난 수집 기록 {n}건 삭제")
