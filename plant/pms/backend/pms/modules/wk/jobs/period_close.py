"""예약 작업 `WK.PERIOD.CLOSE` (PMS 03 7.13절): 매주 월요일 06:30, 지난 보고차수를 마감하고 IF-PMS-05 마감 통지를 보낸다.

홀드·종료 프로젝트와 PMS 자체 프로젝트는 보내지 않는다(7.13절). 마감한 차수는 다시 열지 않는다.
"""

from plant_common.jobs import JobContext, JobResult, job

from .. import report
from ..common import mgmt_name, project_of


@job("WK.PERIOD.CLOSE")
def run(ctx: JobContext) -> JobResult:
    s = ctx.session
    n = errors = 0
    for rep in report.open_reports_before(s, ctx.now.date()):
        try:
            with s.begin_nested():
                p = project_of(s, rep.pjt_seq)
                if mgmt_name(s, p) != "진행":
                    continue
                if report.close_period(s, rep.pjt_seq, rep.period_no)["closed"]:
                    n += 1
        except Exception:  # noqa: BLE001  한 프로젝트의 실패가 나머지를 막지 않는다
            errors += 1
    return JobResult(processed=n, errors=errors, detail=f"보고차수 마감 {n}건")
