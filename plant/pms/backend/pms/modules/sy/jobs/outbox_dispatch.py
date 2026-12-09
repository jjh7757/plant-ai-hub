"""`IF.OUTBOX.DISPATCH` 연동 대기열 송신 (간격 1분, 설계서 01 4.9절·7.9절). ERP `ifm/jobs/dispatch.py`가 견본이다.

공용 `dispatch_due`가 대기 건을 보내고, 이번 실행에서 최종 `실패`가 된 건마다 알림 `IF-FAILED`(시스템 관리자 그룹)를 낸다
(`sync_check.notify_if_failed`, 중복 키 `outbox:{번호}`라 두 번 나가지 않는다). 상대 결과가 `실패`이면 상대(ERP) 쪽 결과를 실패로 적는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JobContext, JobResult, job

from ..models import IfOutbox, SyJobRun
from .sync_check import notify_if_failed


@job("IF.OUTBOX.DISPATCH")
def dispatch(ctx: JobContext) -> JobResult:
    st = dispatch_due(job_run_seq=ctx.run_seq)
    s = ctx.session
    run = s.get(SyJobRun, ctx.run_seq)
    since = run.started_at if run is not None else ctx.now
    failed = list(s.scalars(select(IfOutbox).where(IfOutbox.state_cd == _failed(s), IfOutbox.last_try_at >= since)))
    for row in failed:
        notify_if_failed(s, row)
    agent = "실패" if st.failed else ("경고" if st.retry else "성공")
    return JobResult(processed=st.picked, errors=st.failed, warnings=st.retry, agent_result=agent,
                     agent_detail=f"성공 {st.success}, 재시도 {st.retry}, 실패 {st.failed}, 보류 {st.held}")


def _failed(s) -> str:
    from plant_common.codes import code

    return code("1203", "실패", session=s)
