"""로그인 (ERP 01 4.3·4.4·7.4절, 5.0절 로그인·비밀번호 변경 부품).

| 주소 | 요청 | 응답 |
|---|---|---|
| `POST /api/v1/auth/login` | `{user_id, password}` | `{next: "done" · "mfa" · "password", csrf_token, user}` |
| `POST /api/v1/auth/mfa` | `{code}` | 같은 모양 |
| `POST /api/v1/auth/password` | `{current_password, new_password}` | 같은 모양(`next: "done"`) |
| `POST /api/v1/auth/unlock` | `{password}` | `{csrf_token}` 또는 403 |
| `POST /api/v1/auth/logout` | — | `{message}` |
| `GET /api/v1/auth/me` | — | `{user, csrf_token, screen_lock_minutes}` |

- 세션은 서버 쪽(`sy_session`, 토큰의 SHA-256) + `HttpOnly`·`SameSite=Lax` 쿠키. CSRF 토큰은 세션 토큰에서 HMAC으로 만든다.
- 2단계 인증의 1단계 통과 표시는 서명한 쿠키(`erp_mfa`, HttpOnly)에 담는다. 그래서 `/auth/mfa`는 `{code}`만 받는다.
- `next: "password"`(임시암호·유효일수 지남)인 동안 세션은 있지만 다른 API는 403(`password_change_required`).
"""

from __future__ import annotations

import ipaddress
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid, Unauthenticated
from plant_common.security import (
    PasswordPolicy, check_password, hash_mfa_code, hash_password, new_mfa_code, new_token, read_ticket, sha256_hex,
    sign_ticket, verify_password,
)
from plant_common.settings import env_bool
from plant_common.web import Principal, SessionAuth

from ..da.models import DaBizUnit, DaDept
from ..hr.models import HrEmp
from .models import (
    SyCompany, SyIpGroup, SyIpGroupCidr, SyIpGroupUser, SyLoginLog, SyMfaChallenge, SyPwHistory, SySession, SyUser,
)
from .services import account_log, is_admin_user, login_policy, user_group_seqs

MFA_COOKIE = "erp_mfa"
MFA_MAX_TRY = 5
GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."


# ---------------------------------------------------------------- 공통


def _st(name: str) -> str:
    return code("1001", name)


def policy_of(p) -> PasswordPolicy:
    return PasswordPolicy(min_len=p.pw_min_len, repeat_limit=p.pw_repeat_limit, req_digit=p.req_digit,
                          req_upper=p.req_upper, req_lower=p.req_lower, req_special=p.req_special,
                          reuse_limit=p.reuse_limit)


def _emp(s: Session, u: SyUser) -> HrEmp | None:
    return s.get(HrEmp, u.emp_seq) if u.emp_seq else None


def _log_login(s: Session, *, input_user_id: str, user: SyUser | None, result: str, request: Request,
               session_id: str | None = None, mfa_method: str | None = None) -> None:
    s.add(SyLoginLog(login_at=clock.now(), input_user_id=(input_user_id or "")[:50],
                     user_seq=user.user_seq if user else None,
                     client_ip=request.client.host if request.client else None,
                     user_agent=(request.headers.get("user-agent") or "")[:300], result=code("1022", result),
                     mfa_method=mfa_method, session_id=session_id))


def status_blocks_login(u: SyUser) -> str | None:
    """4.3절: 로그인할 수 없으면 로그인결과 이름(잠김·사용불가상태)."""
    st = code_name(u.login_status)
    if st == "영구사용":
        return None
    if st == "기간사용":
        t = clock.today()
        if (u.use_from and t < u.use_from) or (u.use_to and t > u.use_to):
            return "사용불가상태"
        return None
    if st == "잠김":
        return "잠김"
    return "사용불가상태"


def ip_blocked(s: Session, u: SyUser, client_ip: str | None) -> bool:
    if not env_bool("SY_IP_LIMIT_USE", False, session=s):
        return False
    if not client_ip:
        return True
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return True
    q = (select(SyIpGroupCidr.cidr)
         .join(SyIpGroup, SyIpGroup.ip_group_seq == SyIpGroupCidr.ip_group_seq)
         .join(SyIpGroupUser, SyIpGroupUser.ip_group_seq == SyIpGroup.ip_group_seq)
         .where(SyIpGroupUser.user_seq == u.user_seq, SyIpGroup.use_yn == True))  # noqa: E712
    for cidr in s.scalars(q):
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return False
        except ValueError:
            continue
    return True


def mfa_required(s: Session, u: SyUser) -> bool:
    # Administrator 구성원은 정책과 상관없이 늘 2단계 인증(8.4절 "관리자 계정: 2단계 인증 필수", 12절)
    if is_admin_user(s, u.user_seq):
        return True
    p = login_policy(s, u.company_seq)
    if not p.mfa_use:
        return False
    target = p.mfa_target or "all"
    if target == "all":
        return True
    if target == "ext_admin":
        return code_name(u.user_kind) == "외부사원" or is_admin_user(s, u.user_seq)
    # listed: 지정 사용자 = 사용자등록에서 2단계인증수단을 넣은 사용자 [자체]
    return bool(u.mfa_method)


def must_change_password(s: Session, u: SyUser) -> bool:
    if code_name(u.pw_type) == "임시암호":
        return True
    p = login_policy(s, u.company_seq)
    if p.pw_valid_days and u.pw_changed_at:
        return clock.now() > u.pw_changed_at + timedelta(days=int(p.pw_valid_days))
    return False


def register_fail(s: Session, u: SyUser) -> bool:
    """비밀번호 실패: 실패 횟수 +1, `로그인실패` 기록. 실패허용 횟수에 이르면 잠김. 잠겼으면 True."""
    u.fail_count = int(u.fail_count or 0) + 1
    account_log(s, "로그인실패", u.user_seq, {"fail_count": u.fail_count})
    p = login_policy(s, u.company_seq)
    if p.fail_limit and u.fail_count >= p.fail_limit and code_name(u.login_status) != "잠김":
        old = u.login_status
        u.login_status = _st("잠김")
        account_log(s, "로그인상태변경", u.user_seq, {"login_status": [code_name(old), "잠김"], "reason": "비밀번호 실패"})
        return True
    return False


def user_json(s: Session, u: SyUser) -> dict:
    emp = _emp(s, u)
    dept = s.get(DaDept, emp.dept_seq) if emp and emp.dept_seq else None
    bu = s.get(DaBizUnit, emp.biz_unit_seq) if emp and emp.biz_unit_seq else None
    company = s.get(SyCompany, u.company_seq)
    return {
        "user_seq": u.user_seq,
        "user_id": u.user_id,
        "name": emp.emp_name if emp else u.user_id,
        "emp_seq": emp.emp_seq if emp else None,
        "emp_no": emp.emp_no if emp else None,
        "emp_nm": emp.emp_name if emp else None,
        "dept_seq": dept.dept_seq if dept else None,
        "dept_cd": dept.dept_cd if dept else None,
        "dept_nm": dept.dept_name if dept else None,
        "biz_unit_seq": bu.biz_unit_seq if bu else None,
        "biz_unit_cd": bu.biz_unit_cd if bu else None,
        "biz_unit_nm": bu.biz_unit_name if bu else None,
        "is_admin": is_admin_user(s, u.user_seq),
        "is_ext": code_name(u.user_kind) == "외부사원",
        "company_seq": u.company_seq,
        "company_name": company.company_name if company else None,
    }


def load_principal(s: Session, raw_token: str) -> Principal | None:
    """세션 쿠키 → 로그인한 사람. 세션종료 기준시간이 지났거나 계정을 쓸 수 없으면 None."""
    sess = s.get(SySession, sha256_hex(raw_token))
    if sess is None or sess.revoked_at is not None:
        return None
    u = s.get(SyUser, sess.user_seq)
    now = clock.now()
    p = login_policy(s, u.company_seq if u else 1)
    if u is None or u.is_deleted or status_blocks_login(u):
        sess.revoked_at, sess.revoke_kind = now, "강제"
        return None
    if p.session_timeout_min and sess.last_access_at and now > sess.last_access_at + timedelta(minutes=int(p.session_timeout_min)):
        sess.revoked_at, sess.revoke_kind = now, "세션만료"
        s.execute(update(SyLoginLog).where(SyLoginLog.session_id == sess.session_id, SyLoginLog.logout_at.is_(None))
                  .values(logout_at=now, logout_kind="세션만료"))
        return None
    sess.last_access_at = now
    emp = _emp(s, u)
    return Principal(user_seq=u.user_seq, user_id=u.user_id, user_name=emp.emp_name if emp else u.user_id,
                     company_seq=u.company_seq, emp_seq=u.emp_seq, emp_no=emp.emp_no if emp else None,
                     biz_unit_seq=emp.biz_unit_seq if emp else None, dept_seq=emp.dept_seq if emp else None,
                     is_admin=is_admin_user(s, u.user_seq), is_ext=code_name(u.user_kind) == "외부사원",
                     group_seqs=tuple(user_group_seqs(s, u.user_seq)),
                     must_change_password=must_change_password(s, u), session_id=sess.session_id)


def open_session(s: Session, u: SyUser, request: Request, response: Response, sa: SessionAuth,
                 mfa_method: str | None = None) -> dict:
    raw = new_token()
    sid = sha256_hex(raw)
    now = clock.now()
    s.add(SySession(session_id=sid, user_seq=u.user_seq, issued_at=now, last_access_at=now,
                    client_ip=request.client.host if request.client else None, company_seq=u.company_seq))
    u.fail_count = 0
    u.last_login_at = now
    _log_login(s, input_user_id=u.user_id, user=u, result="성공", request=request, session_id=sid, mfa_method=mfa_method)
    sa.set_cookie(response, raw)
    response.delete_cookie(MFA_COOKIE, path="/")
    return {"next": "password" if must_change_password(s, u) else "done", "csrf_token": sa.csrf(raw),
            "user": user_json(s, u)}


# ---------------------------------------------------------------- 라우터


def build_auth_router(database, sa: SessionAuth, secret: str) -> APIRouter:
    r = APIRouter(prefix="/api/v1/auth", tags=["auth"])
    any_user = sa.dependency(allow_password_change=True)

    def _ctx(request: Request, user_seq=None):
        return ctxmod.use(ctxmod.RunContext(user_seq=user_seq, actor_kind="user",
                                            client_ip=request.client.host if request.client else None))

    @r.post("/login", summary="로그인 (4.4절)")
    def login(request: Request, response: Response, body: dict = Body(...)):
        user_id = str(body.get("user_id") or "").strip()
        password = str(body.get("password") or "")
        with database.session() as s, _ctx(request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None or u.is_deleted:  # 1
                _log_login(s, input_user_id=user_id, user=None, result="없는사용자", request=request)
                outcome = ("fail", GENERIC_FAIL)
            elif (blocked := status_blocks_login(u)) is not None:  # 2
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
                outcome = ("fail", "계정이 잠겼습니다. 관리자에게 로그인정보 초기화를 요청하십시오." if blocked == "잠김"
                           else "사용할 수 없는 계정입니다.")
            elif ip_blocked(s, u, request.client.host if request.client else None):  # 3
                _log_login(s, input_user_id=user_id, user=u, result="IP차단", request=request)
                outcome = ("fail", "허용되지 않은 위치에서 접속했습니다.")
            elif not verify_password(u.pw_hash, password):  # 4
                locked = register_fail(s, u)
                _log_login(s, input_user_id=user_id, user=u, result="잠김" if locked else "비밀번호오류", request=request)
                outcome = ("fail", "비밀번호를 여러 번 틀려 계정이 잠겼습니다." if locked else GENERIC_FAIL)
            elif mfa_required(s, u):  # 5
                p = login_policy(s, u.company_seq)
                method = u.mfa_method or code("1004", "E-mail")
                ch = SyMfaChallenge(user_seq=u.user_seq, method=method, code_hash="-",
                                    expires_at=clock.now() + timedelta(minutes=int(p.mfa_code_valid_min or 5)),
                                    try_count=0, company_seq=u.company_seq)
                s.add(ch)
                s.flush()
                digits = new_mfa_code()
                ch.code_hash = hash_mfa_code(secret, ch.challenge_seq, digits)
                to = u.email or (getattr(_emp(s, u), "email", None))
                ch.sent_to = mail.mask_email(to)
                company = s.get(SyCompany, u.company_seq)
                mail.send(to or "(이메일 없음)", f"[{company.company_name if company else 'ERP'}] 로그인 인증번호",
                          f"인증번호: {digits}\n{int(p.mfa_code_valid_min or 5)}분 안에 입력하십시오.")
                response.set_cookie(MFA_COOKIE, sign_ticket(secret, str(ch.challenge_seq)), httponly=True,
                                    samesite="lax", secure=sa.secure_cookie, path="/")
                return {"next": "mfa", "csrf_token": None, "user": None, "sent_to": ch.sent_to}
            else:  # 6, 7
                return open_session(s, u, request, response, sa)
        raise Unauthenticated(outcome[1])

    @r.post("/mfa", summary="2단계 인증번호 확인")
    def mfa(request: Request, response: Response, body: dict = Body(...)):
        digits = str(body.get("code") or "").strip()
        ticket = request.cookies.get(MFA_COOKIE)
        seq = read_ticket(secret, ticket) if ticket else None
        if not seq:
            raise Unauthenticated("로그인부터 다시 하십시오.")
        fail_msg = None
        with database.session() as s, _ctx(request):
            ch = s.get(SyMfaChallenge, int(seq))
            u = s.get(SyUser, ch.user_seq) if ch else None
            now = clock.now()
            if ch is None or u is None or ch.used_at is not None or now > ch.expires_at or ch.try_count >= MFA_MAX_TRY:
                fail_msg = "인증번호가 만료되었습니다. 다시 로그인하십시오."
            elif ch.code_hash != hash_mfa_code(secret, ch.challenge_seq, digits):
                ch.try_count += 1
                fail_msg = "인증번호가 맞지 않습니다." if ch.try_count < MFA_MAX_TRY else "인증번호를 5회 틀렸습니다. 다시 로그인하십시오."
            if fail_msg:
                _log_login(s, input_user_id=u.user_id if u else "", user=u, result="2단계인증실패", request=request,
                           mfa_method=ch.method if ch else None)
            else:
                ch.used_at = now
                if status_blocks_login(u):
                    raise Unauthenticated("사용할 수 없는 계정입니다.")
                return open_session(s, u, request, response, sa, mfa_method=ch.method)
        raise Unauthenticated(fail_msg)

    @r.post("/password", summary="비밀번호 변경 (5.0절, 7.4절)")
    def change_password(request: Request, body: dict = Body(...), user: Principal = Depends(any_user)):
        cur = str(body.get("current_password") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if not verify_password(u.pw_hash, cur):
                raise Invalid("현재 비밀번호가 맞지 않습니다.", errors=[], field="current_password")
            errs = set_password(s, u, new, temp=False)
            if errs:
                from plant_common.errors import FieldError

                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            raw = request.cookies.get(sa.cookie_name)
            return {"next": "done", "csrf_token": sa.csrf(raw), "user": user_json(s, u)}

    @r.post("/unlock", summary="화면 잠금 해제 (4.4절)")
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
                sess = s.get(SySession, user.session_id)
                if sess:
                    sess.revoked_at, sess.revoke_kind = clock.now(), "강제"
        if locked:
            sa.clear_cookie(response)
            raise Unauthenticated("비밀번호를 여러 번 틀려 계정이 잠겼습니다.")
        raise Forbidden("비밀번호가 맞지 않습니다.")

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
    def me(request: Request, user: Principal = Depends(any_user)):
        with database.session() as s:
            u = s.get(SyUser, user.user_seq)
            p = login_policy(s, u.company_seq)
            return {"user": user_json(s, u), "csrf_token": user.csrf_token,
                    "must_change_password": user.must_change_password,
                    "screen_lock_minutes": int(p.lock_screen_min or 0)}

    return r


def set_password(s: Session, u: SyUser, new: str, *, temp: bool) -> list[str]:
    """정책 검사(7.4절) 뒤 비밀번호를 바꾼다. 어긋나면 이유 목록을 돌려주고 바꾸지 않는다.

    사용자비밀번호수정(5.13절, 관리자가 바꿈)은 `temp=True`로 불러 비밀번호유형을 임시암호로 둔다.
    """
    p = login_policy(s, u.company_seq)
    emp = _emp(s, u)
    email = u.email or (emp.email if emp else None)
    history = [h.pw_hash for h in s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)
                                            .order_by(SyPwHistory.serl.desc()).limit(max(int(p.reuse_limit or 0), 1)))]
    if u.pw_hash:
        history = [u.pw_hash] + history
    errs = check_password(new, policy_of(p), personal=[u.user_id, emp.emp_no if emp else None,
                                                       email.split("@")[0] if email else None],
                          history_hashes=history)
    if errs:
        return errs
    serl = (s.scalar(select(SyPwHistory.serl).where(SyPwHistory.user_seq == u.user_seq)
                     .order_by(SyPwHistory.serl.desc()).limit(1)) or 0) + 1
    if u.pw_hash:
        s.add(SyPwHistory(user_seq=u.user_seq, serl=serl, pw_hash=u.pw_hash, changed_at=clock.now(),
                          company_seq=u.company_seq))
    u.pw_hash = hash_password(new)
    u.pw_type = code("1002", "임시암호" if temp else "인증암호")
    u.pw_changed_at = clock.now()
    account_log(s, "패스워드변경", u.user_seq, {"pw_type": "임시암호" if temp else "인증암호"})
    return []
