"""예약 작업 `PJ.STATUS` (PMS 02 3.2절·7.10절): 프로젝트마다 `judge_project_status`(03 지연 판정 → `PJ.FORECAST` 뒤)."""

from plant_common.jobs import JobContext, JobResult, job

from .. import status


@job("PJ.STATUS")
def run(ctx: JobContext) -> JobResult:
    res = status.judge_project_status(ctx.session, pjt_seq=None, reason="판정 배치", base_date=ctx.now.date())
    return JobResult(processed=len(res["results"]), detail=f"상태가 바뀐 프로젝트 {res['changed_count']}건")
