"""예약 작업 `SY.USER.EXPIRE` (매일 00:10, 01 4.3·4.7절): 사용종료일이 지난 `기간사용` 계정을 `영구중지`로 바꾼다.

- 사용종료일 당일까지는 쓸 수 있다(7.3절 `status_blocks_login`이 종료일 다음 날부터 막는다). 그래서 오늘이 종료일보다 뒤인 계정만 바꾼다.
- 앞 상태를 `prev_status`에 두고, 계정 변경 기록(`상태변경`, 작업자 시스템)을 남기고, 그 사람의 세션을 모두 끝낸다(`계정변경`).
- 이 전이를 알리는 알림 규칙은 7.12절에 없다. 기간제 계정은 계약 종료가 정해져 있고 01-07에서 보이므로 알림을 지어내지 않았다.
- 되돌리려면 01-07에서 사용종료일을 늘리고 `기간사용`으로 바꾼다(4.3절).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code
from plant_common.jobs import JobContext, JobResult, job

from ..models import SyUser
from ..services import account_log, end_user_sessions


def expire_users(s, today: date) -> int:
    n = 0
    st_in, st_out = code("1501", "기간사용", session=s), code("1501", "영구중지", session=s)
    for u in s.scalars(select(SyUser).where(SyUser.user_status == st_in, SyUser.is_system == False,  # noqa: E712
                                           SyUser.use_to.is_not(None), SyUser.use_to < today)):
        u.prev_status = u.user_status
        u.user_status = st_out
        s.flush()
        account_log(s, "상태변경", u.user_seq, {"user_id": u.user_id, "user_status": ["기간사용", "영구중지"],
                                             "reason": "사용종료일이 지남", "use_to": u.use_to.isoformat()})
        end_user_sessions(s, u.user_seq, "계정변경")
        n += 1
    return n


@job("SY.USER.EXPIRE")
def user_expire(ctx: JobContext) -> JobResult:
    n = expire_users(ctx.session, ctx.now.date())
    return JobResult(processed=n, detail=f"영구중지로 바꾼 기간 만료 계정 {n}")
