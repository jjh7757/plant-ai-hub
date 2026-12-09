"""연동 대기열 송신 (예약 작업 `IF.OUTBOX.DISPATCH`, 간격 1분, ERP 01 4.7·7.10절)."""

from __future__ import annotations

from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JobContext, JobResult, job


@job("IF.OUTBOX.DISPATCH")
def dispatch(ctx: JobContext) -> JobResult:
    st = dispatch_due(job_run_seq=ctx.run_seq)
    agent = "실패" if st.failed else ("경고" if st.retry else "성공")
    return JobResult(processed=st.picked, errors=st.failed, warnings=st.retry, agent_result=agent,
                     agent_detail=f"성공 {st.success}, 재시도 {st.retry}, 실패 {st.failed}, 보류 {st.held}")
