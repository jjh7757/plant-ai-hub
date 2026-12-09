"""운영 모듈의 예약 작업 처리 (ERP 01 4.8절). 행은 seed `s180_jobs.py`가 넣는다."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, or_, select, update

from plant_common import attach, clock
from plant_common.codes import code, code_name
from plant_common.jobs import JobContext, JobResult, job

from ...ifm.models import IfLog, IfOutbox
from .. import appr
from ..models import (
    SyAccountChangeLog, SyAuthChangeLog, SyDataChangeLog, SyLoginLog, SyProgUseLog, SySession, SyUser,
)
from ..services import account_log, login_policy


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
    for u in ctx.session.scalars(select(SyUser).where(SyUser.login_status == code("1001", "기간사용"),
                                                      SyUser.use_to < today, SyUser.is_deleted == False)):  # noqa: E712
        _stop(ctx, u, "영구중지", "사용종료일 지남")
        n += 1
    return JobResult(processed=n)


@job("SY.USER.DORMANT")
def dormant_users(ctx: JobContext) -> JobResult:
    """휴면 계정 처리: 마지막 로그인 뒤 휴면처리 기간이 지난 계정(4.3절)."""
    p = login_policy(ctx.session)
    if not p.dormant_days:
        return JobResult(detail="휴면처리 기간이 없습니다.")
    limit = clock.now() - timedelta(days=int(p.dormant_days))
    n = 0
    q = select(SyUser).where(SyUser.login_status.in_([code("1001", "영구사용"), code("1001", "기간사용")]),
                             SyUser.is_deleted == False,  # noqa: E712
                             or_(SyUser.last_login_at < limit,
                                 SyUser.last_login_at.is_(None) & (SyUser.created_at < limit)))
    for u in ctx.session.scalars(q):
        u.prev_login_status = u.login_status
        _stop(ctx, u, "휴면", f"{p.dormant_days}일 미접속")
        n += 1
    return JobResult(processed=n)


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
