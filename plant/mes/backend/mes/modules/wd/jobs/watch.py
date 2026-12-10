"""`WD.WATCH` 용접 현장 감시 (간격 10분, MES 04 4.7·7.16절).

① 노출 한도가 지난 `사용중` 불출 → `한도초과` + `WD-CONS-OVER`(본문은 `cons_services.cons_watch(now)`).
② `진행` 패스 중 그 실적이 이미 종료됐는데 남은 것(패널 `on_close`가 실패한 경우) → 실적 종료 시각으로 `미완`(`weld_services.stale_passes_close`).
단계마다 저장점(`begin_nested`)을 두어 한쪽 오류가 다른 쪽을 막지 않는다. 실행 기록(01 `sy_job_run`)에 단계별 수와 오류를 남긴다.
"""

from __future__ import annotations

import logging

from ...sy.job_services import JobContext, JobResult, job
from .. import cons_services as cs
from .. import weld_services as ws

log = logging.getLogger("mes.wd")


@job("WD.WATCH")
def wd_watch(ctx: JobContext) -> JobResult:
    s = ctx.session
    errors, errs = 0, []
    over = closed = 0
    checked = 0
    try:
        with s.begin_nested():
            r = cs.cons_watch(ctx.now, session=s)
            checked, over = r["checked"], len(r["over"])
    except Exception as e:  # noqa: BLE001
        errors += 1
        errs.append(f"노출 한도 점검: {type(e).__name__}: {e}")
        log.warning("WD.WATCH 노출 한도 점검 실패", exc_info=True)
    try:
        with s.begin_nested():
            closed = len(ws.stale_passes_close(session=s))
    except Exception as e:  # noqa: BLE001
        errors += 1
        errs.append(f"오래된 패스 점검: {type(e).__name__}: {e}")
        log.warning("WD.WATCH 오래된 패스 점검 실패", exc_info=True)
    detail = f"한도초과 {over}건(점검 {checked}건), 미완으로 닫은 패스 {closed}건, 오류 {errors}건"
    if errs:
        detail += " / " + "; ".join(errs)
    return JobResult(processed=checked + closed, warnings=over + closed, errors=errors, detail=detail[:2000])
