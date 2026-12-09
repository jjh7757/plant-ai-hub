"""알림 작업이 같이 쓰는 것: 주말 건너뜀과 선행 작업 확인 (01 4.7절, 7.15절).

공용 `plant_common.jobs` 실행기는 시각이 되면 처리를 부를 뿐 `skip_weekend`와 선행 작업을 보지 않는다. 그 두 가지를 처리 앞에서 확인한다.
선행 작업이 끝나길 기다리지는 않는다(실행기가 처리를 한 번 부르는 방식이라 1분마다 다시 보는 자리가 없다). 선행이 끝나지 않았으면
`timeout_action`이 `건너뜀`이면 건너뛰고, `실행`(seed의 값)이면 그대로 돌리되 실행 기록에 경고 "선행 미완료"를 남긴다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.jobs import JobContext, JobResult

from ...sy.models import SyJob, SyJobRun


def guard(ctx: JobContext) -> tuple[JobResult | None, str | None]:
    """`(건너뛸 때의 결과, 경고 문구)`. 결과가 있으면 처리하지 말고 그것을 돌려준다."""
    s = ctx.session
    job = s.get(SyJob, ctx.job_seq)
    if job is not None and job.skip_weekend and ctx.now.weekday() >= 5:
        return JobResult(detail="주말이라 건너뜀(공휴일 달력은 2차)"), None
    pending = unfinished_prereqs(ctx, job)
    if not pending:
        return None, None
    note = f"선행 미완료: {', '.join(pending)}"
    if job is not None and job.timeout_action == "건너뜀":
        return JobResult(warnings=1, detail=note + " (건너뜀)"), None
    return None, note


def unfinished_prereqs(ctx: JobContext, job: SyJob | None) -> list[str]:
    """오늘 아직 끝나지 않은(실행 기록이 없거나 끝 시각이 없는) 선행 작업 이름. 주말 건너뜀 작업은 주말에 세지 않는다."""
    if job is None or not job.prereq_tasks:
        return []
    s, today = ctx.session, ctx.now.date()
    out = []
    for name in [x.strip() for x in job.prereq_tasks.split(",") if x.strip()]:
        pre = s.scalars(select(SyJob).where(SyJob.task_name == name)).first()
        if pre is None or not pre.use_yn or (pre.skip_weekend and today.weekday() >= 5):
            continue
        done = s.scalars(select(SyJobRun.run_seq).where(SyJobRun.job_seq == pre.job_seq, SyJobRun.base_date == today,
                                                        SyJobRun.ended_at.is_not(None)).limit(1)).first()
        if done is None:
            out.append(name)
    return out
