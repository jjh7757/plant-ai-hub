"""로그인 (설계서 01 4.5절, 5.1절, 7.1절, 7.5절). 요청·응답 모양은 화면 정의 규격 2.0·2.5절 그대로다.

| 주소 | 요청 | 응답 |
|---|---|---|
| `POST /api/v1/pms/auth/login` | `{user_id, password}` | `{next: "done" · "mfa" · "password", csrf_token, user}` (mfa면 `sent_to`) |
| `POST /api/v1/pms/auth/mfa` | `{code}` | 같은 모양 |
| `POST /api/v1/pms/auth/password` | `{current_password, new_password}` | 같은 모양(`next: "done"`) |
| `POST /api/v1/pms/auth/unlock` | `{password}` | `{csrf_token}` 또는 403 |
| `POST /api/v1/pms/auth/logout` | — | `{message}` |
| `GET /api/v1/pms/auth/me` | — | `{user, csrf_token, must_change_password, screen_lock_minutes}` |

- 세션은 서버 쪽(`sy_session`, 토큰의 SHA-256만) + `HttpOnly`·`SameSite=Lax` 쿠키 `pms_session`이다. CSRF 토큰은 세션 토큰에서 HMAC으로 만든다.
- 2단계 인증의 1단계 통과 표는 서명한 쿠키 `pms_mfa`(HttpOnly)에 담는다. 그래서 `/auth/mfa`는 `{code}`만 받는다.
  인증번호(해시)·만료·시도 횟수는 `sy_user`의 `mfa_*` 칸에 둔다(6.2절). 인증번호 메일은 알림 엔진을 거치지 않고 공용 `mailer()`로 바로 보낸다(7.5절).
- `next: "password"`(임시 비밀번호·유효일수 지남)인 동안 세션은 있지만 비밀번호 변경·로그아웃·`me` 말고는 403 `password_change_required`(7.1절 1).
- 설정(`01.login.*`)은 `sy_config`에서 요청마다 읽는다. 바꾼 값은 다음 요청부터 적용된다.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import FieldError, Forbidden, Invalid, Unauthenticated
from plant_common.security import (
    PasswordPolicy, check_password, hash_mfa_code, hash_password, new_mfa_code, new_token, read_ticket, sha256_hex,
    sign_ticket, verify_password,
)
from plant_common.web import Principal, SessionAuth
from plant_common.web.demo_login import LOCKED, NOT_USABLE, add_demo_login

from .models import SyBizUnit, SyDept, SyLoginLog, SySession, SyUser
from .notify import nt_put
from .services import audit, config, config_list, end_sessions, group_members, groups_of

MFA_COOKIE = "pms_mfa"
MFA_MAX_TRY = 5  # 인증번호 5회
MFA_VALID_MIN = 5  # 인증번호 유효 5분
TEMP_PW_HOURS = 72  # 임시 비밀번호는 발급 뒤 72시간 안에 바꿔야 한다(7.5절)
GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."  # 5.1절: 원인을 가르지 않는다
UNUSABLE = "사용할 수 없는 계정입니다."  # 잠김·중지만 이 문구
EXPIRED_TEMP = "임시 비밀번호의 유효 시간이 지났습니다. 시스템 관리자에게 비밀번호 초기화를 요청하십시오."
MFA_EXPIRED = "인증번호가 만료되었습니다. 다시 로그인하십시오."


# ---------------------------------------------------------------- 공통


def _acct(name: str) -> str:
    return code("1006", name)


def is_login_account(u: SyUser) -> bool:
    """로그인할 수 있는 계정인가. `SYSTEM`·`SYSTEM-ERP`처럼 사용자구분이 `시스템`이고 비밀번호가 없는 계정은 로그인 불가(4.5절 1, 3.4절).
    `pmsadmin`도 사용자구분은 `시스템`이지만 비밀번호가 있어 로그인한다(설계서 3.4절과 4.5절의 어긋남, 12절)."""
    return not (code_name(u.user_kind_cd) == "시스템" and not u.pw_hash)


def must_change_password(u: SyUser) -> bool:
    """비밀번호유형이 `임시`이거나 유효일수가 지났다(4.5절 5, 7.1절 1)."""
    if code_name(u.pw_type_cd) == "임시":
        return True
    days = config("01.login.pw_valid_days", 90)
    if days and u.pw_changed_at:
        return clock.now() > u.pw_changed_at + timedelta(days=int(days))
    return False


def temp_password_expired(u: SyUser) -> bool:
    return (code_name(u.pw_type_cd) == "임시" and u.pw_changed_at is not None
            and clock.now() > u.pw_changed_at + timedelta(hours=TEMP_PW_HOURS))


def mfa_required(s: Session, u: SyUser) -> bool:
    """2단계 인증 대상 그룹(`01.login.mfa_groups`, 기본 `SYSADMIN,PARTNER`)에 든 사람."""
    targets = set(config_list("01.login.mfa_groups", ["SYSADMIN", "PARTNER"], session=s))
    return any(g.group_cd in targets for g in groups_of(s, u.user_seq))


def mask_email(addr: str | None) -> str | None:
    """앞 한 글자만 보이는 안내(5.1절)."""
    if not addr or "@" not in addr:
        return addr
    name, _, domain = addr.partition("@")
    return f"{name[:1]}***@{domain}"


def _log_login(s: Session, *, login_id: str, user: SyUser | None, result: str, request: Request) -> None:
    s.add(SyLoginLog(attempted_at=clock.now(), login_id=(login_id or "")[:30], user_seq=user.user_seq if user else None,
                     result_cd=code("1013", result), auth_method="자체",
                     client_ip=request.client.host if request.client else None,
                     user_agent=(request.headers.get("user-agent") or "")[:300]))


def register_fail(s: Session, u: SyUser) -> bool:
    """비밀번호 실패: 실패 횟수 +1. `01.login.fail_limit`에 이르면 계정상태 `잠김`, 세션 종료, 감사 기록, 알림 `SY-ACCOUNT-LOCKED`. 잠겼으면 True."""
    u.fail_count = int(u.fail_count or 0) + 1
    limit = int(config("01.login.fail_limit", 5, session=s))
    if limit and u.fail_count >= limit and u.acct_status_cd == _acct("사용"):
        u.acct_status_cd = _acct("잠김")
        s.flush()
        ctx = ctxmod.current()
        with ctxmod.use(actor_kind="system", actor_label=f"로그인:{u.login_id}", client_ip=ctx.client_ip):
            audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"acct_status": "사용"}, {"acct_status": "잠김"},
                  f"비밀번호 {u.fail_count}회 연속 실패", session=s)
            end_sessions(u.user_seq, "계정중지", session=s)
            nt_put("SY-ACCOUNT-LOCKED", group_members("SYSADMIN", session=s),
                   {"ref_table": "sy_user", "ref_seq": u.user_seq},
                   {"login_id": u.login_id, "user_name": u.user_name, "user_seq": u.user_seq},
                   dedup_key=f"locked:{u.user_seq}:{clock.now().isoformat()}", session=s)
        return True
    return False


def user_json(s: Session, u: SyUser) -> dict:
    dept = s.get(SyDept, u.dept_seq) if u.dept_seq else None
    bu = s.get(SyBizUnit, dept.biz_unit_seq) if dept else None
    return {
        "user_seq": u.user_seq,
        "user_id": u.login_id,
        "name": u.user_name,
        "emp_seq": None,  # PMS에는 사원 테이블이 없다. 사번은 emp_no
        "emp_no": u.emp_no,
        "emp_nm": u.user_name,
        "dept_seq": dept.dept_seq if dept else None,
        "dept_cd": dept.dept_cd if dept else None,
        "dept_nm": dept.dept_name if dept else None,
        "biz_unit_seq": bu.biz_unit_seq if bu else None,
        "biz_unit_cd": bu.biz_unit_cd if bu else None,
        "biz_unit_nm": bu.biz_unit_name if bu else None,
        "user_kind": code_name(u.user_kind_cd),
        "is_ext": code_name(u.user_kind_cd) == "협력업체",
        # 서버의 오늘. 화면의 기본값·"오늘" 표시가 브라우저 날짜가 아니라 이 날짜를 쓴다(시연 기준일 `PMS_DEMO_TODAY`를 따르게)
        "today": clock.today().isoformat(),
        "groups": [g.group_cd for g in groups_of(s, u.user_seq)],
    }


def load_principal(s: Session, raw_token: str) -> Principal | None:
    """세션 쿠키 → 로그인한 사람. 마지막 요청 뒤 `01.login.session_min`분이 지났거나 계정이 `사용`이 아니면 None(세션을 끝낸다)."""
    sess = s.get(SySession, sha256_hex(raw_token))
    if sess is None or sess.ended_at is not None:
        return None
    u = s.get(SyUser, sess.user_seq)
    now = clock.now()
    if u is None or u.is_deleted or u.acct_status_cd != _acct("사용"):
        sess.ended_at, sess.end_reason = now, "계정중지"  # 7.1절 5
        return None
    minutes = int(config("01.login.session_min", 30, session=s))
    if minutes and now > sess.last_seen_at + timedelta(minutes=minutes):
        sess.ended_at, sess.end_reason = now, "시간초과"
        return None
    sess.last_seen_at = now
    sess.expires_at = now + timedelta(minutes=minutes or 30)
    dept = s.get(SyDept, u.dept_seq) if u.dept_seq else None
    groups = groups_of(s, u.user_seq)
    p = Principal(user_seq=u.user_seq, user_id=u.login_id, user_name=u.user_name, emp_no=u.emp_no,
                  biz_unit_seq=dept.biz_unit_seq if dept else None, dept_seq=u.dept_seq,
                  is_admin="SYSADMIN" in {g.group_cd for g in groups},
                  is_ext=code_name(u.user_kind_cd) == "협력업체", group_seqs=tuple(g.group_seq for g in groups),
                  must_change_password=must_change_password(u), session_id=sess.session_hash)
    p.extra["groups"] = tuple(g.group_cd for g in groups)
    return p


def open_session(s: Session, u: SyUser, request: Request, response: Response, sa: SessionAuth) -> dict:
    raw = new_token()
    now = clock.now()
    minutes = int(config("01.login.session_min", 30, session=s))
    s.add(SySession(session_hash=sha256_hex(raw), user_seq=u.user_seq, issued_at=now, last_seen_at=now,
                    expires_at=now + timedelta(minutes=minutes), client_ip=request.client.host if request.client else None))
    u.fail_count = 0
    u.last_login_at = now
    u.mfa_code_hash, u.mfa_expires_at, u.mfa_tries = None, None, 0
    _log_login(s, login_id=u.login_id, user=u, result="성공", request=request)
    sa.set_cookie(response, raw)
    response.delete_cookie(MFA_COOKIE, path="/")
    return {"next": "password" if must_change_password(u) else "done", "csrf_token": sa.csrf(raw), "user": user_json(s, u)}


# ---------------------------------------------------------------- 비밀번호 (7.5절)


def password_errors(u: SyUser, new: str) -> list[str]:
    """비밀번호 정책(7.5절)에 어긋나는 이유 목록. 최소 길이는 `01.login.pw_min_len`."""
    policy = PasswordPolicy(min_len=int(config("01.login.pw_min_len", 9)), repeat_limit=3, req_digit=True,
                            req_upper=False, req_lower=False, req_special=True, reuse_limit=0)
    errs = check_password(new, policy)
    if not any(ch.isascii() and ch.isalpha() for ch in new):
        errs.append("영문을 넣어야 합니다.")
    low = new.lower()
    for p in (u.login_id, u.emp_no, u.user_name):
        if p and len(p) >= 2 and p.lower() in low:
            errs.append("사번·이름을 비밀번호에 그대로 쓸 수 없습니다.")
            break
    if verify_password(u.pw_hash, new) or verify_password(u.pw_prev_hash, new):
        errs.append("직전 비밀번호와 같은 비밀번호는 쓸 수 없습니다.")
    return errs


def set_password(s: Session, u: SyUser, new: str, *, temp: bool = False) -> list[str]:
    """정책 검사 뒤 비밀번호를 바꾼다. 어긋나면 이유 목록을 돌려주고 바꾸지 않는다.

    `temp=True`는 관리자가 임시 비밀번호로 초기화할 때(비밀번호유형 `임시`, 이 발급 시각부터 72시간).
    """
    errs = password_errors(u, new)
    if errs:
        return errs
    u.pw_prev_hash = u.pw_hash
    u.pw_hash = hash_password(new)
    u.pw_type_cd = code("1007", "임시" if temp else "정상")
    u.pw_changed_at = clock.now()
    audit("비밀번호초기화" if temp else "비밀번호변경", "sy_user", u.user_seq, u.login_id,
          None, {"pw_type": "임시" if temp else "정상"}, session=s)
    return []


# ---------------------------------------------------------------- 라우터


def build_auth_router(database, sa: SessionAuth, secret: str) -> APIRouter:
    r = APIRouter(prefix="/api/v1/pms/auth", tags=["auth"])
    any_user = sa.dependency(allow_password_change=True)

    def _ctx(request: Request, user_seq=None):
        return ctxmod.use(ctxmod.RunContext(user_seq=user_seq, actor_kind="user" if user_seq else "system",
                                            actor_label=None, client_ip=request.client.host if request.client else None))

    def open_demo(user_id: str, request: Request, response: Response) -> str | None:
        """시연 서버의 바로 로그인(plant_common.web.demo_login). 비밀번호와 로그인 2단계 인증만 건너뛰고 계정 상태는 똑같이 본다."""
        with database.session() as s, _ctx(request):
            u = s.scalars(select(SyUser).where(SyUser.login_id == user_id)).first()
            if u is None or u.is_deleted or not is_login_account(u):
                return NOT_USABLE
            if u.acct_status_cd != _acct("사용"):
                locked = u.acct_status_cd == _acct("잠김")
                _log_login(s, login_id=user_id, user=u, result="잠김" if locked else "사용불가상태", request=request)
                return LOCKED if locked else NOT_USABLE
            open_session(s, u, request, response, sa)
        return None

    add_demo_login(r, "PMS_DEMO_LOGIN", open_demo)

    @r.post("/login", summary="로그인 (01 4.5절)")
    def login(request: Request, response: Response, body: dict = Body(...)):
        login_id = str(body.get("user_id") or "").strip()
        password = str(body.get("password") or "")
        with database.session() as s, _ctx(request):
            u = s.scalars(select(SyUser).where(SyUser.login_id == login_id)).first()
            if u is None or u.is_deleted or not is_login_account(u):  # 1
                _log_login(s, login_id=login_id, user=None, result="없는사용자", request=request)
                outcome = GENERIC_FAIL
            elif u.acct_status_cd != _acct("사용"):  # 2
                blocked = "잠김" if u.acct_status_cd == _acct("잠김") else "사용불가상태"
                _log_login(s, login_id=login_id, user=u, result=blocked, request=request)
                outcome = UNUSABLE
            elif not verify_password(u.pw_hash, password):  # 3
                locked = register_fail(s, u)
                _log_login(s, login_id=login_id, user=u, result="비밀번호오류", request=request)
                outcome = UNUSABLE if locked else GENERIC_FAIL
            elif temp_password_expired(u):  # 7.5절: 임시 비밀번호 72시간
                _log_login(s, login_id=login_id, user=u, result="사용불가상태", request=request)
                outcome = EXPIRED_TEMP
            elif mfa_required(s, u):  # 4
                to = (u.email or "").strip()
                if not to:
                    _log_login(s, login_id=login_id, user=u, result="2단계인증실패", request=request)
                    outcome = "인증번호를 보낼 이메일이 등록되어 있지 않습니다. 시스템 관리자에게 문의하십시오."
                else:
                    digits = new_mfa_code()
                    u.mfa_code_hash = hash_mfa_code(secret, u.user_seq, digits)
                    u.mfa_expires_at = clock.now() + timedelta(minutes=MFA_VALID_MIN)
                    u.mfa_tries = 0
                    site = config("01.site.name", "PMS", session=s)
                    mail.send(to, f"[{site}] 로그인 인증번호",
                              f"인증번호: {digits}\n{MFA_VALID_MIN}분 안에 입력하십시오.")
                    response.set_cookie(MFA_COOKIE, sign_ticket(secret, str(u.user_seq)), httponly=True,
                                        samesite="lax", secure=sa.secure_cookie, path="/")
                    return {"next": "mfa", "csrf_token": None, "user": None, "sent_to": mask_email(to)}
            else:  # 5, 6
                return open_session(s, u, request, response, sa)
        raise Unauthenticated(outcome)

    @r.post("/mfa", summary="2단계 인증번호 확인")
    def mfa(request: Request, response: Response, body: dict = Body(...)):
        digits = str(body.get("code") or "").strip()
        ticket = request.cookies.get(MFA_COOKIE)
        seq = read_ticket(secret, ticket) if ticket else None
        if not seq:
            raise Unauthenticated("로그인부터 다시 하십시오.")
        fail_msg = None
        with database.session() as s, _ctx(request):
            u = s.get(SyUser, int(seq))
            now = clock.now()
            if (u is None or u.acct_status_cd != _acct("사용") or not u.mfa_code_hash or u.mfa_expires_at is None
                    or now > u.mfa_expires_at or int(u.mfa_tries or 0) >= MFA_MAX_TRY):
                fail_msg = MFA_EXPIRED
            elif u.mfa_code_hash != hash_mfa_code(secret, u.user_seq, digits):
                u.mfa_tries = int(u.mfa_tries or 0) + 1
                if u.mfa_tries >= MFA_MAX_TRY:
                    u.mfa_code_hash = None  # 5회 틀리면 그 인증번호는 무효
                    fail_msg = "인증번호를 5회 틀렸습니다. 다시 로그인하십시오."
                else:
                    fail_msg = "인증번호가 맞지 않습니다."
            if fail_msg:
                _log_login(s, login_id=u.login_id if u else "", user=u, result="2단계인증실패", request=request)
            else:
                return open_session(s, u, request, response, sa)
        raise Unauthenticated(fail_msg)

    @r.post("/password", summary="비밀번호 변경 (01 7.5절)")
    def change_password(request: Request, body: dict = Body(...), user: Principal = Depends(any_user)):
        cur = str(body.get("current_password") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if not verify_password(u.pw_hash, cur):
                raise Invalid("현재 비밀번호가 맞지 않습니다.", [FieldError("head", None, "current_password", "현재 비밀번호가 맞지 않습니다.")])
            errs = set_password(s, u, new, temp=False)
            if errs:
                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            raw = request.cookies.get(sa.cookie_name)
            return {"next": "done", "csrf_token": sa.csrf(raw), "user": user_json(s, u)}

    @r.post("/unlock", summary="화면 잠금 해제")
    def unlock(request: Request, response: Response, body: dict = Body(...), user: Principal = Depends(any_user)):
        pw = str(body.get("password") or "")
        locked = False
        with database.session() as s, _ctx(request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if verify_password(u.pw_hash, pw):
                u.fail_count = 0
                return {"csrf_token": sa.csrf(request.cookies.get(sa.cookie_name))}
            locked = register_fail(s, u)
        if locked:
            sa.clear_cookie(response)
            raise Unauthenticated("비밀번호를 여러 번 틀려 계정이 잠겼습니다.")
        raise Forbidden("비밀번호가 맞지 않습니다.")

    @r.post("/logout", summary="로그아웃")
    def logout(request: Request, response: Response, user: Principal = Depends(any_user)):
        with database.session() as s:
            sess = s.get(SySession, user.session_id)
            if sess is not None and sess.ended_at is None:
                sess.ended_at, sess.end_reason = clock.now(), "로그아웃"
        sa.clear_cookie(response)
        return {"message": "로그아웃했습니다."}

    @r.get("/me", summary="로그인한 사용자")
    def me(request: Request, user: Principal = Depends(any_user)):
        with database.session() as s:
            u = s.get(SyUser, user.user_seq)
            return {"user": user_json(s, u), "csrf_token": user.csrf_token,
                    "must_change_password": user.must_change_password, "screen_lock_minutes": 0}

    return r
