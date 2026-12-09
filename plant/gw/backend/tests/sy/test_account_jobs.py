"""계정·세션 예약 작업 `SY.SESSION.PURGE`·`SY.USER.EXPIRE`·`SY.USER.DORMANT` (01 4.3·4.7·7.3절). 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import run_job
from plant_common.security import sha256_hex

from gw.modules.sy import admin_services as adm
from gw.modules.sy.jobs.session_purge import purge_credentials, purge_sessions
from gw.modules.sy.jobs.user_dormant import dormant_users
from gw.modules.sy.jobs.user_expire import expire_users
from gw.modules.sy.models import (
    SyAccountChangeLog, SyJob, SyJobRun, SyLoginLog, SyMfaChallenge, SyPwSetupToken, SySession, SyUser,
)


def _user(s, user_id: str) -> SyUser:
    return s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()


def _logs(s, user_seq: int):
    return list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == user_seq,
                                                         SyAccountChangeLog.target_kind == "사용자")
                          .order_by(SyAccountChangeLog.log_seq)))


def _session(s, user_seq: int, last: datetime, h: str) -> SySession:
    x = SySession(session_hash=h * 64, user_seq=user_seq, issued_at=last, last_access_at=last, client_ip="127.0.0.1", user_agent="t")
    s.add(x)
    s.add(SyLoginLog(login_at=last, input_user_id="t", user_seq=user_seq, client_ip="1", user_agent="t",
                     result=code("1503", "성공", session=s), session_hash=x.session_hash))
    s.flush()
    return x


def test_session_purge_ends_expired_sessions(make_user, db):  # 7.3절 세션은 마지막 요청 뒤 30분이 지나면 끝난다
    u = make_user("tj-sess")
    now = clock.now()
    with db() as s:
        old = _session(s, u.user_seq, now - timedelta(minutes=45), "a")
        live = _session(s, u.user_seq, now - timedelta(minutes=5), "b")
        assert purge_sessions(s, now) == 1
        s.flush()
        assert old.ended_at is not None and code_name(old.end_kind) == "세션만료" and live.ended_at is None
        lg = s.scalars(select(SyLoginLog).where(SyLoginLog.session_hash == old.session_hash)).one()
        assert lg.logout_at is not None and code_name(lg.logout_kind) == "세션만료"


def test_session_purge_clears_expired_links_but_keeps_todays(make_user, db):  # 4.7절: 만료된 설정 링크·인증번호 무효 / 7.4절 하루 한도가 오늘 행을 센다
    u = make_user("tj-link")
    now = clock.now()
    with db() as s:
        def tok(name, req_at, exp):
            s.add(SyPwSetupToken(token_hash=sha256_hex(name), user_seq=u.user_seq, purpose="찾기", sent_to="t**", requested_at=req_at,
                                 requested_ip="1", expires_at=exp))
        tok("old", now - timedelta(days=2), now - timedelta(days=2) + timedelta(minutes=30))
        tok("today-expired", datetime.combine(now.date(), datetime.min.time()) + timedelta(seconds=1),
            datetime.combine(now.date(), datetime.min.time()) + timedelta(minutes=1))
        tok("valid", now, now + timedelta(minutes=30))
        for n, exp in (("o", now - timedelta(days=3)), ("n", now + timedelta(minutes=5))):
            s.add(SyMfaChallenge(user_seq=u.user_seq, purpose="로그인", method=code("1505", "E-mail", session=s), code_hash=n * 64,
                                 sent_to="t**", expires_at=exp))
        s.flush()
        links, codes = purge_credentials(s, now)
        assert (links, codes) == (1, 1)
        left = {t.token_hash for t in s.scalars(select(SyPwSetupToken))}
        assert sha256_hex("old") not in left and sha256_hex("today-expired") in left and sha256_hex("valid") in left


def test_user_expire_moves_period_accounts_to_permanent_stop(make_user, db):  # 4.3절: 기간사용의 사용종료일이 지나면 영구중지
    today = clock.today()
    a = make_user("tj-exp-a", status="기간사용", use_from=today - timedelta(days=100), use_to=today - timedelta(days=1))
    b = make_user("tj-exp-b", status="기간사용", use_from=today - timedelta(days=100), use_to=today)  # 종료일 당일은 쓸 수 있다
    c = make_user("tj-exp-c")  # 영구사용은 그대로
    with db() as s:
        _session(s, a.user_seq, clock.now(), "c")
        assert expire_users(s, today) >= 1
        s.flush()
        ua, ub, uc = (s.get(SyUser, x.user_seq) for x in (a, b, c))
        assert code_name(ua.user_status) == "영구중지" and code_name(ua.prev_status) == "기간사용"
        assert code_name(ub.user_status) == "기간사용" and code_name(uc.user_status) == "영구사용"
        log = [x for x in _logs(s, a.user_seq) if code_name(x.work_kind) == "상태변경"][-1]
        assert log.actor_user_seq is None and "영구중지" in log.detail and "사용종료일" in log.detail  # 작업자 시스템
        assert s.get(SySession, "c" * 64).ended_at is not None  # 세션 종료(계정변경)


def test_user_dormant_after_policy_days_and_reset_restores(make_user, db):  # 4.3·7.3절: 마지막 로그인 뒤 90일 → 휴면, 초기화가 앞 상태로
    now = clock.now()
    a = make_user("tj-dor-a")
    b = make_user("tj-dor-b")
    c = make_user("tj-dor-c", status="잠김")
    d = make_user("tj-dor-d", status="기간사용", use_to=now.date() + timedelta(days=300))
    with db() as s:
        _user(s, "tj-dor-a").last_login_at = now - timedelta(days=91)
        _user(s, "tj-dor-b").last_login_at = now - timedelta(days=10)
        _user(s, "tj-dor-c").last_login_at = now - timedelta(days=200)
        _user(s, "tj-dor-d").last_login_at = now - timedelta(days=120)
        s.flush()
        assert dormant_users(s, now) >= 2
        s.flush()
        ua, ub, uc, ud = (s.get(SyUser, x.user_seq) for x in (a, b, c, d))
        assert code_name(ua.user_status) == "휴면" and code_name(ua.prev_status) == "영구사용"
        assert code_name(ub.user_status) == "영구사용" and code_name(uc.user_status) == "잠김"  # 잠김은 그대로
        assert code_name(ud.user_status) == "휴면" and code_name(ud.prev_status) == "기간사용"
        assert "마지막 로그인" in [x for x in _logs(s, a.user_seq) if code_name(x.work_kind) == "상태변경"][-1].detail
        adm.reset_login_info(s, ua)  # 4.3절 [로그인정보 초기화] → 앞 상태
        assert code_name(ua.user_status) == "영구사용"


def test_user_dormant_counts_never_logged_in_from_creation(make_user, db):  # 설계서가 비운 세부: 로그인한 적 없는 계정은 만든 날부터 센다
    make_user("tj-dor-n")
    with db() as s:
        assert _user(s, "tj-dor-n").last_login_at is None
        assert dormant_users(s, clock.now() + timedelta(days=89)) == 0
        assert dormant_users(s, clock.now() + timedelta(days=91)) >= 1
        assert code_name(_user(s, "tj-dor-n").user_status) == "휴면"


def test_dormant_respects_policy_days(make_user, db):  # 5.11절 휴면처리 기간(일)이 기준
    from gw.modules.sy.models import SyLoginPolicy

    now = clock.now()
    make_user("tj-dor-p")
    with db() as s:
        s.get(SyLoginPolicy, 1).dormant_days = 30
        _user(s, "tj-dor-p").last_login_at = now - timedelta(days=40)
        s.flush()
        assert dormant_users(s, now) >= 1
        assert code_name(_user(s, "tj-dor-p").user_status) == "휴면"


def test_jobs_run_through_runner(app, db, make_user):  # 4.7절: 세 작업이 등록되어 있고 실행기로 돈다(실행 기록 성공)
    make_user("tj-run", status="기간사용", use_to=clock.today() - timedelta(days=2))
    for task in ("SY.SESSION.PURGE", "SY.USER.EXPIRE", "SY.USER.DORMANT"):
        with db() as s:
            job_seq = s.scalars(select(SyJob).where(SyJob.task_name == task)).one().job_seq
        run_seq = run_job(job_seq)
        with db() as s:
            r = s.get(SyJobRun, run_seq)
            assert code_name(r.gw_result) in ("성공", "경고"), (task, r.gw_detail)
            if task == "SY.USER.EXPIRE":
                assert r.processed_count >= 1
    with db() as s:
        assert code_name(_user(s, "tj-run").user_status) == "영구중지"
