"""`SY.POP.IDLE`(1분 간격, 4.8절): 마지막 화면 입력 뒤 `pop.idle_logout_min`(5분)이 지난 POP 세션을 `자동(무입력)`으로 끝낸다(7.5절).

단말 화면이 타이머로 먼저 P01-02로 돌아가지만, 화면이 멈춰도 세션이 남지 않게 서버도 같은 기준으로 끝낸다.
"""

from __future__ import annotations

from ..job_services import JobContext, JobResult, job
from ..pop_services import pop_idle_sweep


@job("SY.POP.IDLE")
def pop_idle(ctx: JobContext) -> JobResult:
    n = pop_idle_sweep(ctx.now, session=ctx.session)
    return JobResult(processed=n, detail=f"무입력 로그아웃 {n}건" if n else "끝낼 세션 없음")
