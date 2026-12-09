"""예약 작업 `PJ.FORECAST` (PMS 02 3.2절 배치 표): 진행 프로젝트마다 `recalc_forecast`(기준일 오늘), 팀 구성 `is_active` 갱신(01 4.9절, 02 6절 `pj_team`)."""

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job

from ..lock import sweep_idle_locks
from ..models import PjProject, PjTeam
from ..common import cd


def refresh_team_active(s, today: date | None = None) -> int:
    """참여 종료일이 지났거나 01에서 퇴직(재직 상태가 재직·휴직이 아님)이면 0, 아니면 1. 바뀐 줄 수."""
    from ...sy.models import SyUser

    today = today or clock.today()
    emp_ok = {cd(s, "1001", n) for n in ("재직", "휴직")}
    users = {u.user_seq: u for u in s.scalars(select(SyUser))}
    n = 0
    for m in s.scalars(select(PjTeam)):
        u = users.get(m.user_seq)
        active = (m.join_to is None or m.join_to >= today) and (u is None or u.emp_status_cd in emp_ok)
        if bool(m.is_active) != active:
            m.is_active = active
            n += 1
    s.flush()
    return n


@job("PJ.FORECAST")
def run(ctx: JobContext) -> JobResult:
    from .. import schedule

    s = ctx.session
    done = cd(s, "2002", "종료")
    projects = list(s.scalars(select(PjProject).where(PjProject.mgmt_status_cd != done).order_by(PjProject.pjt_seq)))
    errors = 0
    for p in projects:
        try:
            schedule.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=ctx.now.date())
        except Exception:  # noqa: BLE001  한 프로젝트의 실패가 나머지를 막지 않는다
            errors += 1
    changed = refresh_team_active(s, ctx.now.date())
    sweep_idle_locks(s)
    return JobResult(processed=len(projects), errors=errors, detail=f"예상 일정 {len(projects)}건, 팀 활성 {changed}건 갱신")
