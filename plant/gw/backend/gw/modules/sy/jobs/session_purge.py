"""예약 작업 `SY.SESSION.PURGE` (간격 10분, 01 4.7절·7.3절): 만료된 세션을 끝내고 만료된 설정 링크·인증번호를 없앤다.

- 세션: 마지막 요청 뒤 `session_timeout_min`(로그인 정책, 기본 30분)이 지난 열린 세션을 `세션만료`로 끝내고 로그인 기록의 로그아웃 일시·구분을 채운다.
  요청이 오면 어차피 만료로 거절되므로(7.3절) 이 작업은 기록과 정리를 맞추는 것이다.
- 설정 링크(`sy_pw_setup_token`): 유효 시간이 지난 링크 행을 지운다. 해시만 든 행이라 남길 이유가 없다. 다만 **오늘 요청한 행은 남긴다**
  (하루 요청 한도 `acct.setup_link_daily_limit`가 이 행을 센다, 7.4절).
- 인증번호(`sy_mfa_challenge`): 유효 시간이 지나고 하루가 지난 행을 지운다(마지막 요청 시각은 다시 보내기 간격 검사에 쓰이므로 바로 지우지 않는다).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select

from plant_common.jobs import JobContext, JobResult, job

from ..login import _end_session
from ..models import SyMfaChallenge, SyPwSetupToken, SySession
from ..services import login_policy


def purge_sessions(s, now: datetime) -> int:
    p = login_policy(s)
    if not p.session_timeout_min:
        return 0
    edge = now - timedelta(minutes=int(p.session_timeout_min))
    n = 0
    for sess in s.scalars(select(SySession).where(SySession.ended_at.is_(None), SySession.last_access_at < edge)):
        _end_session(s, sess, "세션만료")
        n += 1
    return n


def purge_credentials(s, now: datetime) -> tuple[int, int]:
    today = datetime.combine(now.date(), datetime.min.time())
    links = s.execute(delete(SyPwSetupToken).where(SyPwSetupToken.expires_at < now, SyPwSetupToken.requested_at < today)).rowcount or 0
    codes = s.execute(delete(SyMfaChallenge).where(SyMfaChallenge.expires_at < now - timedelta(days=1))).rowcount or 0
    return int(links), int(codes)


@job("SY.SESSION.PURGE")
def session_purge(ctx: JobContext) -> JobResult:
    ended = purge_sessions(ctx.session, ctx.now)
    links, codes = purge_credentials(ctx.session, ctx.now)
    return JobResult(processed=ended + links + codes,
                     detail=f"끝낸 세션 {ended}, 지운 설정 링크 {links}, 지운 인증번호 {codes}")
