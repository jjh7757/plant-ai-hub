"""관리 화면 로그인·세션 (MES 01 5.1절 01-01, 7.3절, 5.11절 정책). 응답 모양은 `plant/mes/frontend/백엔드-약속.md` 1절.

| 주소 (`/api/v1/mes/auth`) | 요청 | 응답 |
|---|---|---|
| `GET info` | — (로그인 전에도 읽는다) | `{company_name, system_name}` 로그인 화면 머리(5.1절) |
| `POST login` | `{user_id, password}` | `{next: "done"·"password", csrf_token, user}`. 실패는 401 `{code, message}` |
| `GET me` | — | `{user, csrf_token, screen_lock_minutes, must_change_password}` |
| `POST password` | `{current_password, new_password}` | `{next: "done", csrf_token, user}` |
| `POST unlock` | `{password}` | `{csrf_token}`, 틀리면 403 |
| `POST logout` | — | `{message}` |

- 세션: 32바이트 난수 토큰을 쿠키(`mes_session`, HttpOnly·SameSite=Strict, Secure는 설정 `MES_SECURE_COOKIE`)로 주고
  서버는 SHA-256만 둔다(`sy_session`). CSRF 토큰은 세션 토큰의 HMAC이고 GET이 아닌 요청의 `X-CSRF-Token` 헤더로 온다.
- 세션은 마지막 요청 뒤 `session_timeout_min`(30분)이 지나면 끝난다(`세션만료`). 화면 잠금은 `lock_screen_min`(15분).
- 2단계 인증은 없다(5.11절, 2차).
- 실패 문구는 하나다(5.1절: 없는 ID인지 알려 주지 않는다).
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import FieldError, Forbidden, Invalid, Unauthenticated
from plant_common.security import PasswordPolicy, check_password, hash_password, new_token, sha256_hex, verify_password
from plant_common.web import Principal, SessionAuth
from plant_common.web.demo_login import LOCKED, NOT_USABLE, add_demo_login

from ..md.models import MdDept, MdPlant, MdWorker
from .models import SyLoginLog, SyPwHistory, SySession, SyUser, SyUserGroupMember
from .services import (
    account_log, code, code_name, env, is_ext_worker, login_policy, program_by_id, status_blocks_login,
)

GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."
LOGIN_PROGRAM = "01-01"


class MesSessionAuth(SessionAuth):
    """공용 세션 인증에서 쿠키만 7.3절대로 `SameSite=Strict`로 바꾼다(공용은 Lax)."""

    def set_cookie(self, response: Response, raw_token: str) -> None:
        response.set_cookie(self.cookie_name, raw_token, httponly=True, samesite="strict", secure=self.secure_cookie,
                            path="/")


# ---------------------------------------------------------------- 공통


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _worker(s: Session, u: SyUser) -> MdWorker | None:
    return s.get(MdWorker, u.worker_seq) if u.worker_seq else None


def worker_blocks_login(s: Session, u: SyUser) -> bool:
    """7.3절 2번의 작업자 부분: 작업자가 있으면 재직이어야 한다(설치 관리자는 작업자가 없다)."""
    w = _worker(s, u)
    if u.worker_seq is None:
        return False
    return w is None or code_name(w.work_status) != "재직"


def must_change_password(s: Session, u: SyUser) -> bool:
    """7.3절 4번: 임시 비밀번호이거나 유효일수가 지났다."""
    if code_name(u.pw_type) == "임시":
        return True
    p = login_policy(s)
    if p.pw_valid_days and u.pw_changed_at:
        return clock.now() > u.pw_changed_at + timedelta(days=int(p.pw_valid_days))
    return False


def _log_login(s: Session, *, input_user_id: str, user: SyUser | None, result: str, request: Request,
               session_hash: str | None = None) -> None:
    s.add(SyLoginLog(login_at=clock.now(), input_user_id=(input_user_id or "")[:50],
                     user_seq=user.user_seq if user else None, client_ip=_ip(request),
                     user_agent=(request.headers.get("user-agent") or "")[:300], result=code("1502", result),
                     session_hash=session_hash))


def _end_session(s: Session, sess: SySession, kind: str) -> None:
    now = clock.now()
    if sess.ended_at is None:
        sess.ended_at, sess.end_kind = now, code("1504", kind)
    s.execute(update(SyLoginLog).where(SyLoginLog.session_hash == sess.session_hash, SyLoginLog.logout_at.is_(None))
              .values(logout_at=now, logout_kind=code("1504", kind)))


def notify_account_locked(s: Session, u: SyUser) -> None:
    """7.3절 3번의 `SY-ACCOUNT-LOCKED` 알림. 알림 엔진(`nt.services.notify_account_locked`)에 맡긴다."""
    from ..nt.services import notify_account_locked as _notify  # 지연 import(순환 방지)

    _notify(s, u)


def register_fail(s: Session, u: SyUser) -> bool:
    """비밀번호 실패: 실패 횟수 +1(`로그인실패` 기록). 실패허용 횟수에 이르면 `잠김`. 잠겼으면 True."""
    u.fail_count = int(u.fail_count or 0) + 1
    account_log(s, "로그인실패", "사용자", u.user_seq, {"fail_count": u.fail_count})
    p = login_policy(s)
    if p.fail_limit and u.fail_count >= p.fail_limit and code_name(u.user_status) != "잠김":
        old = u.user_status
        u.prev_status = old
        u.user_status = code("1501", "잠김")
        account_log(s, "상태변경", "사용자", u.user_seq,
                    {"user_status": [code_name(old), "잠김"], "reason": "비밀번호 실패"})
        notify_account_locked(s, u)
        return True
    return False


def user_json(s: Session, u: SyUser) -> dict:
    """`/auth/me`의 `user`. `biz_unit_*`에는 작업자의 공장을 싣는다(공장 = ERP 사업단위, 백엔드 약속 1절)."""
    w = _worker(s, u)
    dept = s.scalars(select(MdDept).where(MdDept.dept_cd == w.dept_cd)).first() if w else None
    plant = s.get(MdPlant, w.plant_seq) if w and w.plant_seq else None
    return {
        "user_seq": u.user_seq,
        "user_id": u.user_id,
        "name": w.worker_name if w else u.user_id,
        "emp_seq": w.worker_seq if w else None,
        "emp_no": w.emp_no if w else None,
        "emp_nm": w.worker_name if w else None,
        "worker_seq": w.worker_seq if w else None,
        "dept_seq": dept.dept_seq if dept else None,
        "dept_cd": dept.dept_cd if dept else (w.dept_cd if w else None),
        "dept_nm": dept.dept_name if dept else None,
        "biz_unit_seq": plant.plant_seq if plant else None,
        "biz_unit_cd": plant.biz_unit_cd if plant else None,
        "biz_unit_nm": plant.plant_name if plant else None,
        "is_admin": bool(u.is_super),
        "is_ext": is_ext_worker(w),
        # 서버의 오늘. 화면의 기본값·"오늘" 표시가 브라우저 날짜가 아니라 이 날짜를 쓴다(시연 기준일 `MES_DEMO_TODAY`를 따르게)
        "today": clock.today().isoformat(),
    }


def load_principal(s: Session, raw_token: str) -> Principal | None:
    """세션 쿠키 → 로그인한 사람. 세션이 끝났거나 계정을 쓸 수 없으면 None(401)."""
    sess = s.get(SySession, sha256_hex(raw_token))
    if sess is None or sess.ended_at is not None:
        return None
    u = s.get(SyUser, sess.user_seq)
    now = clock.now()
    if u is None or u.is_deleted or not u.can_login or status_blocks_login(u) or worker_blocks_login(s, u):
        _end_session(s, sess, "강제")
        return None
    p = login_policy(s)
    if p.session_timeout_min and now > sess.last_access_at + timedelta(minutes=int(p.session_timeout_min)):
        _end_session(s, sess, "세션만료")
        return None
    sess.last_access_at = now
    w = _worker(s, u)
    groups = tuple(s.scalars(select(SyUserGroupMember.group_seq).where(SyUserGroupMember.worker_seq == u.worker_seq))) \
        if u.worker_seq else ()
    return Principal(user_seq=u.user_seq, user_id=u.user_id, user_name=w.worker_name if w else u.user_id,
                     emp_seq=u.worker_seq, emp_no=w.emp_no if w else None,
                     biz_unit_seq=w.plant_seq if w else None, is_admin=bool(u.is_super), is_ext=is_ext_worker(w),
                     group_seqs=groups, must_change_password=must_change_password(s, u),
                     session_id=sess.session_hash, extra={"worker_seq": u.worker_seq})


def open_session(s: Session, u: SyUser, request: Request, response: Response, sa: SessionAuth) -> dict:
    """7.3절 5번: 세션 발급, 로그인 기록, 실패 횟수 0. 4번이면 `next: password`."""
    raw = new_token()
    h = sha256_hex(raw)
    now = clock.now()
    s.add(SySession(session_hash=h, user_seq=u.user_seq, issued_at=now, last_access_at=now, client_ip=_ip(request)))
    u.fail_count = 0
    u.last_login_at = now
    _log_login(s, input_user_id=u.user_id, user=u, result="성공", request=request, session_hash=h)
    sa.set_cookie(response, raw)
    return {"next": "password" if must_change_password(s, u) else "done", "csrf_token": sa.csrf(raw),
            "user": user_json(s, u)}


def policy_of(s: Session) -> PasswordPolicy:
    p = login_policy(s)
    return PasswordPolicy(min_len=p.pw_min_len, repeat_limit=p.pw_repeat_limit, req_digit=p.req_digit,
                          req_upper=p.req_upper, req_lower=p.req_lower, req_special=p.req_special,
                          reuse_limit=p.reuse_limit)


def set_password(s: Session, u: SyUser, new: str, *, temp: bool) -> list[str]:
    """비밀번호 정책 검사(길이·반복·문자 종류·재사용·사번 포함 금지, ERP 01 7.4절과 같다) 뒤 바꾼다.
    어긋나면 이유 목록을 돌려주고 바꾸지 않는다. 관리자가 정하는 임시 비밀번호는 `temp=True`."""
    p = login_policy(s)
    w = _worker(s, u)
    history = [h.pw_hash for h in s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)
                                            .order_by(SyPwHistory.serl.desc()).limit(max(int(p.reuse_limit or 0), 1)))]
    if u.pw_hash:
        history = [u.pw_hash] + history
    email = w.email if w else None
    errs = check_password(new, policy_of(s), personal=[u.user_id, w.emp_no if w else None,
                                                       email.split("@")[0] if email else None],
                          history_hashes=history)
    if errs:
        return errs
    if u.pw_hash:
        serl = (s.scalar(select(SyPwHistory.serl).where(SyPwHistory.user_seq == u.user_seq)
                         .order_by(SyPwHistory.serl.desc()).limit(1)) or 0) + 1
        s.add(SyPwHistory(user_seq=u.user_seq, serl=serl, pw_hash=u.pw_hash, changed_at=clock.now()))
    u.pw_hash = hash_password(new)
    u.pw_type = code("1535", "임시" if temp else "인증")
    u.pw_changed_at = clock.now()
    account_log(s, "비밀번호변경", "사용자", u.user_seq, {"pw_type": "임시" if temp else "인증"})
    return []


# ---------------------------------------------------------------- 라우터


def build_auth_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/mes/auth", tags=["auth"])
    any_user = sa.dependency(allow_password_change=True)

    def _ctx(s: Session, request: Request, user_seq=None):
        p = program_by_id(s, LOGIN_PROGRAM)
        return ctxmod.use(ctxmod.RunContext(user_seq=user_seq, actor_kind="user", client_ip=_ip(request),
                                            program_id=LOGIN_PROGRAM, program_seq=p.program_seq if p else None))

    @r.get("/info", summary="로그인 화면 머리 (01-01, 5.1절) — 로그인 전에도 읽는다")
    def info():
        """회사 표시 이름(`sy.company_name`)만 준다. 민감한 값은 담지 않는다."""
        with database.session() as s:
            return {"company_name": env("sy.company_name", "", session=s) or "", "system_name": "MES"}

    def open_demo(user_id: str, request: Request, response: Response) -> str | None:
        """시연 서버의 바로 로그인(plant_common.web.demo_login). 비밀번호와 로그인 2단계 인증만 건너뛰고 계정 상태는 똑같이 본다."""
        with database.session() as s, _ctx(s, request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None or u.is_deleted or not u.can_login:
                return NOT_USABLE
            blocked = status_blocks_login(u) or ("사용불가상태" if worker_blocks_login(s, u) else None)
            if blocked is not None:
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
                return LOCKED if blocked == "잠김" else NOT_USABLE
            open_session(s, u, request, response, sa)
        return None

    add_demo_login(r, "MES_DEMO_LOGIN", open_demo)

    @r.post("/login", summary="로그인 (01-01, 7.3절)")
    def login(request: Request, response: Response, body: dict = Body(...)):
        user_id = str(body.get("user_id") or "").strip()
        password = str(body.get("password") or "")
        with database.session() as s, _ctx(s, request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None or u.is_deleted or not u.can_login:  # 1
                _log_login(s, input_user_id=user_id, user=None, result="없는사용자", request=request)
            elif (blocked := status_blocks_login(u)) is not None:  # 2 사용자상태
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
            elif worker_blocks_login(s, u):  # 2 작업자 재직
                _log_login(s, input_user_id=user_id, user=u, result="사용불가상태", request=request)
            elif not verify_password(u.pw_hash, password):  # 3
                locked = register_fail(s, u)
                _log_login(s, input_user_id=user_id, user=u, result="잠김" if locked else "비밀번호오류", request=request)
            else:  # 4, 5
                return open_session(s, u, request, response, sa)
        raise Unauthenticated(GENERIC_FAIL)

    @r.post("/password", summary="비밀번호 변경 (01-01 비밀번호 변경 창)")
    def change_password(request: Request, body: dict = Body(...), user: Principal = Depends(any_user)):
        cur = str(body.get("current_password") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(s, request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if not verify_password(u.pw_hash, cur):
                msg = "현재 비밀번호가 맞지 않습니다."
                raise Invalid(msg, [FieldError("head", None, "current_password", msg)])
            errs = set_password(s, u, new, temp=False)
            if errs:
                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            return {"next": "done", "csrf_token": sa.csrf(request.cookies.get(sa.cookie_name)), "user": user_json(s, u)}

    @r.post("/unlock", summary="화면 잠금 해제 (7.3절)")
    def unlock(request: Request, response: Response, body: dict = Body(...), user: Principal = Depends(any_user)):
        pw = str(body.get("password") or "")
        locked = False
        with database.session() as s, _ctx(s, request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if verify_password(u.pw_hash, pw):
                u.fail_count = 0
                return {"csrf_token": sa.csrf(request.cookies.get(sa.cookie_name))}
            locked = register_fail(s, u)
            if locked:
                sess = s.get(SySession, user.session_id)
                if sess is not None:
                    _end_session(s, sess, "강제")
        if locked:
            sa.clear_cookie(response)
            raise Unauthenticated("비밀번호를 여러 번 틀려 계정이 잠겼습니다.")
        raise Forbidden("비밀번호가 맞지 않습니다.")

    @r.post("/logout", summary="로그아웃")
    def logout(response: Response, user: Principal = Depends(any_user)):
        with database.session() as s:
            sess = s.get(SySession, user.session_id)
            if sess is not None:
                _end_session(s, sess, "사용자")
        sa.clear_cookie(response)
        return {"message": "로그아웃했습니다."}

    @r.get("/me", summary="로그인한 사용자")
    def me(user: Principal = Depends(any_user)):
        with database.session() as s:
            u = s.get(SyUser, user.user_seq)
            p = login_policy(s)
            return {"user": user_json(s, u), "csrf_token": user.csrf_token,
                    "must_change_password": user.must_change_password,
                    "screen_lock_minutes": int(p.lock_screen_min or 0)}

    return r
