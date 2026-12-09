"""`NT.DAILY` 일일 알림 배치 (설계서 01 4.7절 [일일·주간형] ①~④, 4.9절).

① 선행 배치가 오늘 끝났는지는 실행기(`runner.run_due_with_prereq`)가 기다린 뒤 이 처리를 부른다.
② 일일 규칙(그리고 `01.nt.weekly_day`면 주간 규칙)마다 대상 추출 처리를 불러 `nt_put`에 넣고,
③ 대기 알림을 수신자 × 메일 묶음으로 모아 개인별 메일을 만들고, ④ 보낸다. 재시도는 `NT.MAIL.SEND`가 한다.

기준일은 실행 기록의 `base_date`다. `다시 실행`(01-10)은 `params={"base_date": "YYYY-MM-DD"}`로 그날 기준으로 다시 돌린다:
대상 추출은 다시 하되 같은 알림은 중복 키로 걸러지고, 아직 `대기`인 알림만 묶는다.
"""

from __future__ import annotations

from datetime import date

from plant_common.jobs import JobContext, JobResult, job
from plant_common.screen import F

from ..models import SyJobRun
from ..nt_mail import run_daily
from ..runner import declare_job_params

declare_job_params("NT.DAILY", [F("base_date", "기준일", "date")])  # [지금 실행]·`다시 실행`이 기준일을 받는다


def _base_date(ctx: JobContext) -> date:
    run = ctx.session.get(SyJobRun, ctx.run_seq)
    raw = (ctx.params or {}).get("base_date")
    if raw:
        base = raw if isinstance(raw, date) else date.fromisoformat(str(raw)[:10])
        if run is not None:
            run.base_date = base
        return base
    return run.base_date if run is not None else ctx.now.date()


@job("NT.DAILY")
def nt_daily(ctx: JobContext) -> JobResult:
    stats = run_daily(ctx.session, _base_date(ctx), ctx.run_seq)
    return JobResult(processed=stats.put, errors=stats.failed, warnings=len(stats.warnings) + stats.retry,
                     detail=stats.detail())
