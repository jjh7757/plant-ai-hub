"""RT 선판독 예약 작업 (AI 09 2절). 기존 작업 틀의 가장 짧은 간격은 1분이다.

- `RT.PREREAD` 1분마다: 대기 중인 영상을 오래된 순으로 최대 `BATCH`장 판독하고(IF-AI-28 → 판독 서버), 판독이 끝난 요청의 결과를
  IF-AI-27로 MES에 보낸다. 짧은 세션을 따로 열어 쓰므로 작업의 세션은 쓰지 않는다(HTTP 호출 동안 DB 쓰기를 쥐지 않는다).
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job
from plant_common.system import cfg

from .. import services as rt


@job("RT.PREREAD", lock_min=20)
def preread(ctx: JobContext) -> JobResult:
    db = cfg().database
    a = rt.process_pending(db)
    b = rt.send_results(db)
    if not (a.done or a.retried or a.failed_out or b.sent or b.send_retry or b.send_failed):
        return JobResult(processed=0, detail="처리할 영상 없음")
    errors = a.failed_out + b.send_failed
    detail = (f"판독 {a.done}장(다시 시도 {a.retried}, 실패로 끝냄 {a.failed_out}), "
              f"결과 보냄 {b.sent}장(다시 시도 {b.send_retry}, 보냄실패 {b.send_failed})")
    return JobResult(processed=a.done + b.sent, errors=errors, detail=detail)
