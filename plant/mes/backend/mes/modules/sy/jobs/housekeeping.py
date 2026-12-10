"""01 sy의 예약 작업 처리 (MES 01 4.8절 표 중 sy가 처리를 가진 것).

- `SY.LOG.PURGE`(매월 1일 03:00): 보관 기간이 지난 기록(`@purge`로 등록된 표 전부)과 성공 뒤 `log.payload_days`(30일)가
  지난 대기열 본문을 지운다. 지운 건수를 실행 기록에 남긴다(7.15절 "보관"). 기록을 지우는 길은 이 처리뿐이다.
- `SY.SESSION.PURGE`(10분): 마지막 요청 뒤 `session_timeout_min`이 지난 관리 화면 세션을 `세션만료`로 닫는다(7.3절).
- `SY.USER.DORMANT`(매일 01:00): 마지막 로그인(없으면 계정을 만든 때) 뒤 `dormant_days`가 지난 관리 화면 계정을
  `휴면`으로 바꾸고 계정 변경 기록(`상태변경`)을 남긴다(5.11절). 시스템 계정은 건너뛴다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, func, select, update

from plant_common.codes import code

from ....db import Base
from ...ifm.models import IfOutbox
from ..job_services import PURGES, JobContext, JobResult, cutoff_of, job
from ..models import SyLoginLog, SySession, SyUser
from ..services import account_log, env_int, login_policy


@job("SY.LOG.PURGE")
def log_purge(ctx: JobContext) -> JobResult:
    s = ctx.session
    total, parts = 0, []
    for spec in sorted(PURGES.values(), key=lambda p: p.table):
        table = Base.metadata.tables.get(spec.table)
        if table is None or spec.date_column not in table.c:
            parts.append(f"{spec.table}: 표·칸 없음")
            continue
        n = env_int(spec.env_key, spec.default, session=s)
        if n <= 0:
            continue
        cutoff = cutoff_of(spec, n, ctx.now)
        res = s.execute(delete(table).where(table.c[spec.date_column] < cutoff))
        if res.rowcount:
            total += res.rowcount
            parts.append(f"{spec.table} {res.rowcount}")
    days = env_int("log.payload_days", 30, session=s)
    res = s.execute(update(IfOutbox).where(IfOutbox.state == code("1516", "성공"),
                                           IfOutbox.done_at < ctx.now - timedelta(days=days),
                                           IfOutbox.payload.is_not(None))
                    .values(payload=None).execution_options(synchronize_session=False))
    if res.rowcount:
        total += res.rowcount
        parts.append(f"대기열 본문 {res.rowcount}")
    return JobResult(processed=total, detail=("지움: " + ", ".join(parts)) if parts else "지울 기록 없음")


@job("SY.SESSION.PURGE")
def session_purge(ctx: JobContext) -> JobResult:
    s = ctx.session
    minutes = int(login_policy(s).session_timeout_min or 30)
    limit = ctx.now - timedelta(minutes=minutes)
    kind = code("1504", "세션만료", session=s)
    n = 0
    for sess in s.scalars(select(SySession).where(SySession.ended_at.is_(None), SySession.last_access_at < limit)):
        sess.ended_at = ctx.now
        sess.end_kind = kind
        n += 1
        for lg in s.scalars(select(SyLoginLog).where(SyLoginLog.session_hash == sess.session_hash,
                                                     SyLoginLog.logout_at.is_(None))):
            lg.logout_at = ctx.now
            lg.logout_kind = kind
    return JobResult(processed=n)


@job("SY.USER.DORMANT")
def user_dormant(ctx: JobContext) -> JobResult:
    s = ctx.session
    days = int(login_policy(s).dormant_days or 90)
    limit = ctx.now - timedelta(days=days)
    active = [code("1501", "영구사용", session=s), code("1501", "기간사용", session=s)]
    dormant = code("1501", "휴면", session=s)
    n = 0
    q = select(SyUser).where(SyUser.is_system == False, SyUser.is_deleted == False,  # noqa: E712
                             SyUser.user_status.in_(active),
                             func.coalesce(SyUser.last_login_at, SyUser.created_at) < limit)
    for u in s.scalars(q):
        u.prev_status, u.user_status = u.user_status, dormant
        account_log(s, "상태변경", "사용자", u.user_seq, {"user_id": u.user_id, "user_status": ["→", "휴면"],
                                                     "reason": f"마지막 로그인 뒤 {days}일"})
        n += 1
    return JobResult(processed=n)
