"""예약 작업 `SY.USER.DORMANT` (매일 01:00, 01 4.3·4.7절·7.3절): 마지막 로그인 뒤 휴면 기간(로그인 정책 `dormant_days`, 기본 90일)이 지난 계정을 `휴면`으로.

- 대상은 `영구사용`·`기간사용` 계정이다(잠김·영구중지는 그대로. 시스템 계정은 로그인하지 않으므로 뺀다).
- 로그인한 적이 없는 계정(`last_login_at` 없음)은 계정을 만든 날을 기준으로 센다. 설계서가 비운 세부이며, 써 보지 않은 계정을 열어 두지 않는 쪽(더 막는 쪽)이다.
- 앞 상태를 `prev_status`에 두고(01-07 [로그인정보 초기화]가 앞 상태로 되돌린다), 계정 변경 기록(`상태변경`, 작업자 시스템)을 남기고, 세션을 모두 끝낸다.
- `휴면`을 알리는 알림 규칙은 7.12절에 없어 알림은 보내지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.jobs import JobContext, JobResult, job

from ..models import SyUser
from ..services import account_log, end_user_sessions, login_policy


def dormant_users(s, now: datetime) -> int:
    days = int(login_policy(s).dormant_days or 0)
    if days <= 0:
        return 0
    edge = now - timedelta(days=days)
    active = [code("1501", "영구사용", session=s), code("1501", "기간사용", session=s)]
    dormant = code("1501", "휴면", session=s)
    q = select(SyUser).where(SyUser.user_status.in_(active), SyUser.is_system == False, SyUser.can_login == True,  # noqa: E712
                             or_(SyUser.last_login_at < edge, (SyUser.last_login_at.is_(None)) & (SyUser.created_at < edge)))
    n = 0
    for u in s.scalars(q):
        old = u.user_status
        u.prev_status = old
        u.user_status = dormant
        s.flush()
        since = u.last_login_at or u.created_at
        account_log(s, "상태변경", u.user_seq, {"user_id": u.user_id, "user_status": [code_name(old, session=s), "휴면"],
                                             "reason": f"마지막 로그인 뒤 {days}일 지남",
                                             "last_login_at": since.isoformat() if since else None})
        end_user_sessions(s, u.user_seq, "계정변경")
        n += 1
    return n


@job("SY.USER.DORMANT")
def user_dormant(ctx: JobContext) -> JobResult:
    n = dormant_users(ctx.session, ctx.now)
    return JobResult(processed=n, detail=f"휴면으로 바꾼 계정 {n}")
