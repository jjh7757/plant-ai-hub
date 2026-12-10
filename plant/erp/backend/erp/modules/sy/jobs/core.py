"""운영 모듈의 예약 작업 처리 (ERP 01 4.8절). 행은 seed `s180_jobs.py`가 넣는다."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, or_, select, update

from plant_common import attach, clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict
from plant_common.jobs import JobContext, JobResult, job

from ...ifm.models import IfLog, IfOutbox
from .. import appr
from ..models import (
    SyAccountChangeLog, SyAuthChangeLog, SyDataChangeLog, SyLoginLog, SyProgUseLog, SySession, SyUser,
)
from ..services import account_log, login_policy


def _last_admin_reason(ctx: JobContext, u: SyUser, why: str) -> str | None:
    """Administrator가 한 명 이상 남아야 한다(5.14절): 이 계정이 로그인할 수 있는 마지막 구성원이면 사유 문구."""
    from ..auth_services import ensure_admin_remains

    try:
        ensure_admin_remains(ctx.session, u.user_seq, why)
    except Conflict as e:
        return f"{u.user_id}: {e.message}"
    return None


def _stop(ctx: JobContext, u: SyUser, new_status: str, reason: str) -> None:
    old = code_name(u.login_status)
    u.login_status = code("1001", new_status)
    account_log(ctx.session, "로그인상태변경", u.user_seq, {"login_status": [old, new_status], "reason": reason})
    ctx.session.execute(update(SySession).where(SySession.user_seq == u.user_seq, SySession.revoked_at.is_(None))
                        .values(revoked_at=clock.now(), revoke_kind="강제"))


@job("SY.USER.EXPIRE")
def expire_users(ctx: JobContext) -> JobResult:
    """기간 만료 계정 중지: 기간사용 계정의 사용종료일이 지나면 영구중지(4.3절)."""
    today = clock.today()
    n = 0
    skipped: list[str] = []
    for u in ctx.session.scalars(select(SyUser).where(SyUser.login_status == code("1001", "기간사용"),
                                                      SyUser.use_to < today, SyUser.is_deleted == False)):  # noqa: E712
        why = _last_admin_reason(ctx, u, "사용종료일이 지나 계정을 중지하면")
        if why:  # 마지막 Administrator는 건너뛴다(사용종료일을 늘려 주어야 한다)
            skipped.append(why)
            continue
        _stop(ctx, u, "영구중지", "사용종료일 지남")
        n += 1
    return JobResult(processed=n, warnings=len(skipped), detail="건너뜀: " + "; ".join(skipped) if skipped else None)


@job("SY.USER.DORMANT")
def dormant_users(ctx: JobContext) -> JobResult:
    """휴면 계정 처리: 마지막 로그인 뒤 휴면처리 기간이 지난 계정(4.3절)."""
    p = login_policy(ctx.session)
    if not p.dormant_days:
        return JobResult(detail="휴면처리 기간이 없습니다.")
    limit = clock.now() - timedelta(days=int(p.dormant_days))
    n = 0
    skipped: list[str] = []
    q = select(SyUser).where(SyUser.login_status.in_([code("1001", "영구사용"), code("1001", "기간사용")]),
                             SyUser.is_deleted == False,  # noqa: E712
                             or_(SyUser.last_login_at < limit,
                                 SyUser.last_login_at.is_(None) & (SyUser.created_at < limit)))
    for u in ctx.session.scalars(q):
        why = _last_admin_reason(ctx, u, "휴면으로 계정을 중지하면")
        if why:  # 마지막 Administrator는 건너뛴다
            skipped.append(why)
            continue
        u.prev_login_status = u.login_status
        _stop(ctx, u, "휴면", f"{p.dormant_days}일 미접속")
        n += 1
    return JobResult(processed=n, warnings=len(skipped), detail="건너뜀: " + "; ".join(skipped) if skipped else None)


@job("SY.APPR.EXPIRE")
def expire_composing(ctx: JobContext) -> JobResult:
    return JobResult(processed=appr.expire_composing(session=ctx.session))


@job("SY.LOG.PURGE")
def purge_logs(ctx: JobContext) -> JobResult:
    """기록 보관 정리(7.8·7.11절): 로그인·프로그램 사용 2년, 계정·권한·데이터 변경 5년, 연동 기록 5년,
    성공한 대기열의 본문은 30일 뒤 비움, 삭제 표시된 첨부 파일 지움. 연동 기록 보관 기간은 설계서에 없어
    변경 기록과 같은 5년으로 정했다."""
    s = ctx.session
    now = clock.now()
    two, five = now - timedelta(days=730), now - timedelta(days=1826)
    n = 0
    n += s.execute(delete(SyLoginLog).where(SyLoginLog.login_at < two)).rowcount or 0
    n += s.execute(delete(SyProgUseLog).where(SyProgUseLog.created_at < two)).rowcount or 0
    n += s.execute(delete(SyAccountChangeLog).where(SyAccountChangeLog.work_at < five)).rowcount or 0
    n += s.execute(delete(SyAuthChangeLog).where(SyAuthChangeLog.work_at < five)).rowcount or 0
    n += s.execute(delete(SyDataChangeLog).where(SyDataChangeLog.created_at < five)).rowcount or 0
    n += s.execute(delete(IfLog).where(IfLog.created_at < five)).rowcount or 0
    n += s.execute(update(IfOutbox).where(IfOutbox.state == code("1010", "성공"), IfOutbox.done_at < now - timedelta(days=30),
                                          IfOutbox.payload.is_not(None)).values(payload=None)).rowcount or 0
    n += attach.purge_deleted(session=s)
    return JobResult(processed=n)
