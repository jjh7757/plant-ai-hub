"""예약 작업 `SY.ATTACH.FETCH` (간격 1분, 01 4.7절·7.11절): `attach_import_erp`로 등록된 ERP 사본을 ERP에서 받아 크기·해시를 대조한다."""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..attach_services import attach_fetch_due


@job("SY.ATTACH.FETCH")
def fetch(ctx: JobContext) -> JobResult:
    st = attach_fetch_due(job_run_seq=ctx.run_seq)
    # 5.20절: Agent = ERP 쪽 결과(파일 조회), GW = 대조·저장
    agent = "실패" if (st.failed or st.config_error) else ("경고" if st.retry else "성공")
    detail = f"완료 {st.done}, 재시도 {st.retry}, 실패 {st.failed}, 재시도 간격 대기 {st.waiting}"
    if st.config_error:
        detail += f". 연동 설정 오류로 받지 못했습니다: {st.config_error}"
    return JobResult(processed=st.picked, errors=st.failed + (1 if st.config_error else 0), warnings=st.retry,
                     agent_result=agent, agent_detail=detail, detail=detail)
