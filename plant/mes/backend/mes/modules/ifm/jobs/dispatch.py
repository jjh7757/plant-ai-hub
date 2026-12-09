"""연동 대기열 송신 — 예약 작업 `IF.OUTBOX.DISPATCH`(간격 1분, MES 01 4.8절, 7.13절).

보낼 건 송신(IF-MES-03 → 04 → 06 → 05 → 07 순서)과 보류가 풀린 받은 건의 재처리. 실행 기록의 Agent = 상대 쪽 결과,
MES = 대기열 처리 결과(5.31절).
"""

from __future__ import annotations

from ...sy.job_services import JobContext, JobResult, job
from ..services import dispatch_due


@job("IF.OUTBOX.DISPATCH")
def dispatch(ctx: JobContext) -> JobResult:
    st = dispatch_due(run_seq=ctx.run_seq)
    agent = "실패" if st.failed else ("경고" if (st.retry or st.warned) else "성공")
    return JobResult(processed=st.picked, errors=st.failed, warnings=st.retry + st.warned, agent_result=agent,
                     agent_detail=st.detail(), detail=st.detail() if st.picked else None)
