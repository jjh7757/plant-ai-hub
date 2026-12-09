"""예약 작업 `IF.OUTBOX.DISPATCH` (간격 1분, 01 4.7절·7.13절): 보낼 건 송신, 받은 보류 건의 재처리."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..outbound import dispatch_due


@job("IF.OUTBOX.DISPATCH")
def dispatch(ctx: JobContext) -> JobResult:
    st = dispatch_due(job_run_seq=ctx.run_seq)
    # 5.20절: Agent = 송신 성공 여부·ERP 결과, GW = 대기열 처리
    agent = "실패" if st.failed else ("경고" if st.retry else "성공")
    detail = f"성공 {st.success}, 재시도 {st.retry}, 실패 {st.failed}, 보류 {st.held}, 앞 순번 대기 {st.blocked}"
    if st.listener_errors:  # 결과 리스너의 오류는 송신 결과를 바꾸지 않고 실행 기록에만 남는다(7.13절)
        detail += f". 결과 리스너 오류 {len(st.listener_errors)}건: " + " | ".join(st.listener_errors)[:1200]
    return JobResult(processed=st.picked, errors=st.failed + len(st.listener_errors), warnings=st.retry,
                     agent_result=agent, agent_detail=detail, detail=detail)
