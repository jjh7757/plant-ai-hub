"""예약 작업 `OP.ALERT.NOTIFY` 1분마다(AI 02 4.5절): 심각도 상 경보를 IT-OPS에게 바로 알린다."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ...bf.services import SEND_FAIL, SEND_NONE
from .. import services as op


@job("OP.ALERT.NOTIFY")
def notify(ctx: JobContext) -> JobResult:
    r = op.notify_high(ctx.session)
    if r["result"] is None:
        return JobResult(processed=0, detail="알릴 상 경보 없음")
    detail = f"새 경보 {r['new']}건, 메일에 실은 경보 {r['mailed']}건({r['result']})" + (f", 기다림 {r['waiting']}건" if r["waiting"] else "")
    return JobResult(processed=r["mailed"], errors=int(r["result"] in (SEND_FAIL, SEND_NONE)), detail=detail)
