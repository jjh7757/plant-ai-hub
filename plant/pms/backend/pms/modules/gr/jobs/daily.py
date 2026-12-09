"""예약 작업 `gr.daily` (PMS 04 7.14절): 매일 06:00(03 `WK.DELAY.JUDGE` 뒤), 관리 상태가 진행인 프로젝트마다 한 트랜잭션.

순서: ① 게이트 지연·이슈(7.4절) ② 조건 기한경과·이슈(7.3절) ③ 이슈 지연일수·심각도(`run_issue_daily`, 7.7·7.8절). 점 5개·건수는 다시 계산하지 않는다.
매개변수 `pjt_seq`(선택): 01-15 `지금 실행`에서 프로젝트 하나만 다시 돌린다. 한 프로젝트의 실패가 나머지를 막지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.jobs import JobContext, JobResult, job
from plant_common.screen import F

from ...pj.models import PjProject
from ...sy.runner import declare_job_params
from .. import gate_daily
from ..daily import run_issue_daily

declare_job_params("gr.daily", [F("pjt_seq", "프로젝트", "int")])


@job("gr.daily")
def run(ctx: JobContext) -> JobResult:
    s = ctx.session
    one = (ctx.params or {}).get("pjt_seq")
    qy = select(PjProject).where(PjProject.mgmt_status_cd == code("2002", "진행", session=s)).order_by(PjProject.pjt_seq)
    if one:
        qy = qy.where(PjProject.pjt_seq == int(one))
    projects = list(s.scalars(qy))
    errors = delayed = overdue = 0
    for p in projects:
        try:
            with s.begin_nested():
                r = gate_daily.run(s, ctx.now.date(), pjt_seq=p.pjt_seq)
                run_issue_daily(s, ctx.now.date(), pjt_seq=p.pjt_seq)
                delayed += r["delayed"]
                overdue += r["cond_overdue"]
        except Exception:  # noqa: BLE001
            errors += 1
    return JobResult(processed=len(projects), errors=errors, detail=f"프로젝트 {len(projects)}건, 지연 게이트 {delayed}건, 기한경과 조건 {overdue}건")
