"""로그인 (AI 01 2.1절, ERP `erp/modules/sy/login.py`에서 옮김).

| 주소 | 요청 | 응답 |
|---|---|---|
| `POST /api/v1/auth/login` | `{user_id, password}` (사번 또는 `hubadmin`) | `{next: "done" · "mfa", csrf_token, user}` |
| `POST /api/v1/auth/mfa` | `{code}` | 같은 모양 |
| `POST /api/v1/auth/setup` | `{token, new_password}` | `{message}` — 설정 링크로 첫 비밀번호 |
| `POST /api/v1/auth/password` | `{current_password, new_password}` | `{next: "done", csrf_token, user}` |
| `POST /api/v1/auth/logout` | — | `{message}` |
| `GET /api/v1/auth/me` | — | `{user, csrf_token}` |

ERP에서 그대로 가져온 규칙:
- 비밀번호가 맞기 전의 실패(없는 ID·잠김·중지·설정 전·틀림)는 같은 문구·같은 401이고 해시 검증 시간도 같다.
  맞은 뒤에만 잠김·중지를 알린다. 로그인 기록의 사유는 구분해 남기고, 없는 ID의 입력값은 앞 몇 글자만 남긴다.
- 실패 5회면 잠긴다(Argon2id). 틀린 인증번호·틀린 현재 비밀번호도 계정 실패 횟수에 더한다.
- 2단계 인증의 1단계 통과 표시는 서명한 쿠키(`hub_mfa`, HttpOnly). 쓰지 않은 인증번호를 보낸 뒤 60초 안에는 다시 보내지 않는다.
- 세션은 서버 쪽(`sy_session`, 토큰의 SHA-256) + HttpOnly·SameSite=Lax 쿠키, CSRF는 세션 토큰의 HMAC. 30분 동안 쓰지 않으면 끝난다.

허브에서 바꾼 것: 2단계 인증 대상은 `IT-OPS`(그룹의 `mfa_login`)와 `hubadmin`(01 2.1절). 첫 비밀번호는 허브가 만들어 주지 않고
설정 링크로 본인이 정한다. 잠김은 서버에서 `uv run hub unlock <사용자ID>`로 푼다(관리 화면은 다음 단계).
감사 기록 사건 `로그인`·`로그인실패`를 남긴다(01 6.1절).
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import FieldError, Invalid, Unauthenticated
from plant_common.security import (
    check_password, hash_mfa_code, hash_password, new_mfa_code, new_token, read_ticket, same, sha256_hex, sign_ticket,
    verify_password,
)
from plant_common.web import Principal, SessionAuth
from plant_common.web.demo_login import LOCKED, NOT_USABLE, add_demo_login

from ..au import services as au
from .models import SyLoginLog, SyMfaChallenge, SyPwHistory, SySession, SyUser
from .services import (
    ST_ACTIVE, ST_LOCKED, fail_limit, find_setup_link, mfa_required, mfa_valid_min, password_policy, revoke_sessions,
    session_timeout_min, status_code, status_name, user_email, user_groups, user_name,
)

MFA_COOKIE = "hub_mfa"
MFA_MAX_TRY = 5
MFA_RESEND_SECONDS = 60
GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."
BLOCKED_MSG = {"잠김": "계정이 잠겼습니다. IT 운영 담당에게 잠금 해제를 요청하십시오.",
               "사용불가상태": "사용할 수 없는 계정입니다."}

_DUMMY: list[str] = []


def _dummy_hash() -> str:
    if not _DUMMY:
        _DUMMY.append(hash_password("dummy-password-for-timing"))
    return _DUMMY[0]


def _masked_input(user_id: str) -> str:
    shown = user_id[:2] if len(user_id) > 4 else user_id[:1]
    return f"{shown}***" if user_id else ""


def _log_login(s: Session, *, input_user_id: str, user: SyUser | None, result: str, request: Request,
               session_id: str | None = None, mfa_used: bool = False) -> None:
    s.add(SyLoginLog(login_at=clock.now(), input_user_id=(input_user_id or "")[:50],
                     user_seq=user.user_seq if user else None,
                     client_ip=request.client.host if request.client else None,
                     user_agent=(request.headers.get("user-agent") or "")[:300], result=code("1022", result, session=s),
                     mfa_used=mfa_used, session_id=session_id))


def status_blocks_login(u: SyUser) -> str | None:
    """로그인할 수 없으면 로그인결과 이름(잠김·사용불가상태). 비밀번호를 아직 정하지 않았으면 `설정전`."""
    st = status_name(u)
    if st == ST_LOCKED:
        return "잠김"
    if st != ST_ACTIVE:
        return "사용불가상태"
    if not u.pw_hash:
        return "설정전"
    return None


def register_fail(s: Session, u: SyUser) -> bool:
    """비밀번호(또는 인증번호) 실패: 실패 횟수 +1. 허용 횟수에 이르면 잠김. 잠겼으면 True."""
    u.fail_count = int(u.fail_count or 0) + 1
    if u.fail_count >= fail_limit(s) and status_name(u) == ST_ACTIVE:
        u.login_status = status_code(ST_LOCKED, s)
        return True
    return False


def user_json(s: Session, u: SyUser) -> dict:
    return {"user_seq": u.user_seq, "user_id": u.user_id, "name": user_name(s, u), "emp_no": u.emp_no,
            "groups": user_groups(s, u.user_seq), "is_admin": bool(u.is_system), "today": clock.today().isoformat()}


def load_principal(s: Session, raw_token: str) -> Principal | None:
    sess = s.get(SySession, sha256_hex(raw_token))
    if sess is None or sess.revoked_at is not None:
        return None
    u = s.get(SyUser, sess.user_seq)
    now = clock.now()
    if u is None or status_name(u) != ST_ACTIVE:
        sess.revoked_at, sess.revoke_kind = now, "강제"
        return None
    timeout = session_timeout_min(s)
    if timeout and sess.last_access_at and now > sess.last_access_at + timedelta(minutes=timeout):
        sess.revoked_at, sess.revoke_kind = now, "세션만료"
        s.execute(update(SyLoginLog).where(SyLoginLog.session_id == sess.session_id, SyLoginLog.logout_at.is_(None))
                  .values(logout_at=now, logout_kind="세션만료"))
        return None
    prev, sess.last_access_at = sess.last_access_at, now
    groups = user_groups(s, u.user_seq)
    return Principal(user_seq=u.user_seq, user_id=u.user_id, user_name=user_name(s, u), emp_no=u.emp_no,
                     is_admin=bool(u.is_system), is_ext="EXT" in groups, session_id=sess.session_id,
                     extra={"groups": groups, "mfa_at": sess.mfa_at, "access_prev": prev, "access_at": now})


def undo_access(s: Session, p: Principal) -> None:
    """화면이 스스로 다시 부른 요청(`auto=1`)은 "썼다"고 치지 않는다: 마지막 접근 시각을 되돌린다. 되돌리지 않으면 탭을 열어 두기만 해도
    세션이 끝나지 않는다. 그 사이 사람이 쓴 요청이 시각을 바꿨으면 건드리지 않는다."""
    s.execute(update(SySession).where(SySession.session_id == p.session_id, SySession.last_access_at == p.extra["access_at"])
              .values(last_access_at=p.extra["access_prev"]))


def open_session(s: Session, u: SyUser, request: Request, response: Response, sa: SessionAuth, *,
                 mfa_used: bool = False) -> dict:
    raw = new_token()
    sid = sha256_hex(raw)
    now = clock.now()
    s.add(SySession(session_id=sid, user_seq=u.user_seq, issued_at=now, last_access_at=now,
                    client_ip=request.client.host if request.client else None, mfa_at=now if mfa_used else None))
    u.fail_count = 0
    u.last_login_at = now
    _log_login(s, input_user_id=u.user_id, user=u, result="성공", request=request, session_id=sid, mfa_used=mfa_used)
    sa.set_cookie(response, raw)
    response.delete_cookie(MFA_COOKIE, path="/")
    return {"next": "done", "csrf_token": sa.csrf(raw), "user": user_json(s, u)}


def set_password(s: Session, u: SyUser, new: str, *, keep_session_id: str | None = None) -> list[str]:
    """정책 검사 뒤 비밀번호를 바꾼다. 어긋나면 이유 목록. 바뀌면 그 사용자의 다른 세션을 모두 끝낸다."""
    pol = password_policy()
    history = [h.pw_hash for h in s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)
                                            .order_by(SyPwHistory.serl.desc()).limit(max(pol.reuse_limit, 1)))]
    if u.pw_hash:
        history = [u.pw_hash] + history
    email = user_email(s, u)
    errs = check_password(new, pol, personal=[u.user_id, u.emp_no, email.split("@")[0] if email else None],
                          history_hashes=history)
    if errs:
        return errs
    if u.pw_hash:
        serl = (s.scalar(select(SyPwHistory.serl).where(SyPwHistory.user_seq == u.user_seq)
                         .order_by(SyPwHistory.serl.desc()).limit(1)) or 0) + 1
        s.add(SyPwHistory(user_seq=u.user_seq, serl=serl, pw_hash=u.pw_hash, changed_at=clock.now()))
    u.pw_hash = hash_password(new)
    u.pw_changed_at = clock.now()
    revoke_sessions(s, u.user_seq, keep_session_id=keep_session_id)
    return []


def _audit_login(ok: bool, user_id: str, reason: str, ip: str | None) -> None:
    au.record("로그인" if ok else "로그인실패", actor_kind=au.PERSON, actor_id=user_id[:50] if ok else _masked_input(user_id),
              target="허브", result="성공" if ok else "실패", detail={"reason": reason, "client_ip": ip})


def build_auth_router(database, sa: SessionAuth, secret: str) -> APIRouter:
    r = APIRouter(prefix="/api/v1/auth", tags=["auth"])
    any_user = sa.dependency()

    def _ctx(request: Request, user_seq=None):
        return ctxmod.use(ctxmod.RunContext(user_seq=user_seq, actor_kind="user",
                                            client_ip=request.client.host if request.client else None))

    def open_demo(user_id: str, request: Request, response: Response) -> str | None:
        """시연 서버의 바로 로그인(plant_common.web.demo_login). 비밀번호와 로그인 2단계 인증만 건너뛰고 계정 상태는 똑같이 본다."""
        ip = request.client.host if request.client else None
        with database.session() as s, _ctx(request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            blocked = "없는사용자" if u is None else status_blocks_login(u)
            if blocked is not None:
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
            else:
                open_session(s, u, request, response, sa)
        _audit_login(blocked is None, user_id, f"시연 바로 로그인({blocked})" if blocked else "시연 바로 로그인", ip)
        if blocked is None:
            return None
        return LOCKED if blocked == "잠김" else NOT_USABLE

    add_demo_login(r, "HUB_DEMO_LOGIN", open_demo)

    @r.post("/login", summary="로그인 (01 2.1절)")
    def login(request: Request, response: Response, body: dict = Body(...)):
        user_id = str(body.get("user_id") or "").strip()
        password = str(body.get("password") or "")
        ip = request.client.host if request.client else None
        reason = ""
        with database.session() as s, _ctx(request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None:
                verify_password(_dummy_hash(), password)
                _log_login(s, input_user_id=_masked_input(user_id), user=None, result="없는사용자", request=request)
                outcome, reason = GENERIC_FAIL, "없는사용자"
            elif (blocked := status_blocks_login(u)) is not None:
                right = verify_password(u.pw_hash or _dummy_hash(), password)
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
                outcome = BLOCKED_MSG[blocked] if (right and blocked in BLOCKED_MSG) else GENERIC_FAIL
                reason = blocked
            elif not verify_password(u.pw_hash, password):
                locked = register_fail(s, u)
                _log_login(s, input_user_id=user_id, user=u, result="잠김" if locked else "비밀번호오류", request=request)
                outcome, reason = GENERIC_FAIL, "잠김" if locked else "비밀번호오류"
            elif mfa_required(s, u):
                now = clock.now()
                valid = mfa_valid_min(s)
                prev = s.scalars(select(SyMfaChallenge).where(SyMfaChallenge.user_seq == u.user_seq,
                                                              SyMfaChallenge.purpose == "로그인")
                                 .order_by(SyMfaChallenge.challenge_seq.desc())).first()
                if (prev is not None and prev.used_at is None and prev.created_at is not None
                        and now < prev.created_at + timedelta(seconds=MFA_RESEND_SECONDS)):
                    if now <= prev.expires_at and prev.try_count < MFA_MAX_TRY:
                        response.set_cookie(MFA_COOKIE, sign_ticket(secret, str(prev.challenge_seq)), httponly=True,
                                            samesite="lax", secure=sa.secure_cookie, path="/")
                        return {"next": "mfa", "csrf_token": None, "user": None, "sent_to": prev.sent_to}
                    outcome, reason = "인증번호를 방금 보냈습니다. 잠시 뒤에 다시 로그인하십시오.", "인증번호재발송제한"
                else:
                    ch = SyMfaChallenge(user_seq=u.user_seq, purpose="로그인", code_hash="-",
                                        expires_at=now + timedelta(minutes=valid), try_count=0, created_at=now)
                    s.add(ch)
                    s.flush()
                    digits = new_mfa_code()
                    ch.code_hash = hash_mfa_code(secret, ch.challenge_seq, digits)
                    to = user_email(s, u)
                    ch.sent_to = mail.mask_email(to)
                    mail.send(to or "(이메일 없음)", "[AI 허브] 로그인 인증번호",
                              f"인증번호: {digits}\n{valid}분 안에 입력하십시오.")
                    response.set_cookie(MFA_COOKIE, sign_ticket(secret, str(ch.challenge_seq)), httponly=True,
                                        samesite="lax", secure=sa.secure_cookie, path="/")
                    return {"next": "mfa", "csrf_token": None, "user": None, "sent_to": ch.sent_to}
            else:
                out = open_session(s, u, request, response, sa)
                outcome = None
        if outcome is None:
            _audit_login(True, user_id, "비밀번호", ip)
            return out
        _audit_login(False, user_id, reason, ip)
        raise Unauthenticated(outcome)

    @r.post("/mfa", summary="2단계 인증번호 확인")
    def mfa(request: Request, response: Response, body: dict = Body(...)):
        digits = str(body.get("code") or "").strip()
        ticket = request.cookies.get(MFA_COOKIE)
        seq = read_ticket(secret, ticket) if ticket else None
        if not seq or not seq.isdigit():
            raise Unauthenticated("로그인부터 다시 하십시오.")
        ip = request.client.host if request.client else None
        fail_msg, who, out = None, "", None
        with database.session() as s, _ctx(request):
            ch = s.get(SyMfaChallenge, int(seq))
            u = s.get(SyUser, ch.user_seq) if ch else None
            who = u.user_id if u else ""
            now = clock.now()
            if (ch is None or u is None or ch.purpose != "로그인" or ch.used_at is not None or now > ch.expires_at
                    or ch.try_count >= MFA_MAX_TRY):
                fail_msg = "인증번호가 만료되었습니다. 다시 로그인하십시오."
            elif not same(ch.code_hash, hash_mfa_code(secret, ch.challenge_seq, digits)):
                ch.try_count += 1
                fail_msg = "인증번호가 맞지 않습니다." if ch.try_count < MFA_MAX_TRY else "인증번호를 5회 틀렸습니다. 다시 로그인하십시오."
                if register_fail(s, u):
                    fail_msg = "인증번호·비밀번호를 여러 번 틀려 계정이 잠겼습니다."
            elif status_blocks_login(u):
                fail_msg = "사용할 수 없는 계정입니다."
            if fail_msg:
                if u is not None:
                    _log_login(s, input_user_id=u.user_id, user=u, result="2단계인증실패", request=request, mfa_used=True)
            else:
                ch.used_at = now
                out = open_session(s, u, request, response, sa, mfa_used=True)
        if out is not None:
            _audit_login(True, who, "2단계인증", ip)
            return out
        _audit_login(False, who or "(만료)", "2단계인증실패", ip)
        raise Unauthenticated(fail_msg)

    @r.post("/setup", summary="설정 링크로 첫 비밀번호 정하기 (01 2.1절)")
    def setup(request: Request, body: dict = Body(...)):
        token = str(body.get("token") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(request):
            link = find_setup_link(s, token)
            u = s.get(SyUser, link.user_seq) if link else None
            if link is None or u is None or status_name(u) != ST_ACTIVE:
                raise Invalid("설정 링크가 맞지 않거나 만료되었습니다. IT 운영 담당에게 다시 보내 달라고 요청하십시오.",
                              code="link_invalid")
            errs = set_password(s, u, new)
            if errs:
                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            link.used_at = clock.now()
            u.fail_count = 0
            return {"message": "비밀번호를 정했습니다. 사번과 새 비밀번호로 로그인하십시오.", "user_id": u.user_id}

    @r.post("/password", summary="비밀번호 변경")
    def change_password(request: Request, response: Response, body: dict = Body(...), user: Principal = Depends(any_user)):
        cur = str(body.get("current_password") or "")
        new = str(body.get("new_password") or "")
        locked = False
        with database.session() as s, _ctx(request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if not verify_password(u.pw_hash, cur):
                locked = register_fail(s, u)
                if locked:
                    revoke_sessions(s, u.user_seq, kind="강제")
            else:
                errs = set_password(s, u, new, keep_session_id=user.session_id)
                if errs:
                    raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
                raw = request.cookies.get(sa.cookie_name)
                return {"next": "done", "csrf_token": sa.csrf(raw), "user": user_json(s, u)}
        if locked:
            sa.clear_cookie(response)
            raise Unauthenticated("비밀번호를 여러 번 틀려 계정이 잠겼습니다.")
        raise Invalid("현재 비밀번호가 맞지 않습니다.", field="current_password")

    @r.post("/logout", summary="로그아웃")
    def logout(request: Request, response: Response, user: Principal = Depends(any_user)):
        with database.session() as s:
            sess = s.get(SySession, user.session_id)
            now = clock.now()
            if sess and sess.revoked_at is None:
                sess.revoked_at, sess.revoke_kind = now, "로그아웃"
            s.execute(update(SyLoginLog).where(SyLoginLog.session_id == user.session_id, SyLoginLog.logout_at.is_(None))
                      .values(logout_at=now, logout_kind="사용자"))
        sa.clear_cookie(response)
        return {"message": "로그아웃했습니다."}

    @r.get("/me", summary="로그인한 사용자")
    def me(user: Principal = Depends(any_user)):
        with database.session() as s:
            u = s.get(SyUser, user.user_seq)
            return {"user": user_json(s, u), "csrf_token": user.csrf_token}

    return r


def unlock_user(s: Session, user_id: str) -> str:
    """잠긴 사용자를 풀고 실패 횟수를 0으로 한다(`hub unlock`, 서버에 들어갈 수 있는 사람만)."""
    u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
    if u is None:
        raise LookupError(f"사용자 '{user_id}'이(가) 없습니다.")
    old = status_name(u)
    if old == ST_LOCKED:
        u.login_status = status_code(ST_ACTIVE, s)
    was = u.fail_count
    u.fail_count = 0
    return f"{user_id}: 상태 {old} → {status_name(u)}, 실패 횟수 {was} → 0"
