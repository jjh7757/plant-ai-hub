"""로그인·세션·2단계 인증·비밀번호·설정 링크 (그룹웨어 01 5.1·5.2·5.6절, 7.3·7.4절, 9.5절).
응답 모양은 `plant/gw/frontend/백엔드-약속.md` 1절.

| 주소 (`/api/v1/gw/auth`) | 요청 | 응답 |
|---|---|---|
| `POST login` | `{user_id, password}` | `{next: "done"·"mfa"·"password", csrf_token, user, sent_to?}`. 실패는 401 `{code, message}` |
| `POST mfa` | `{code}` | 같은 모양 (로그인 때 받은 `gw_mfa` 쿠키가 어떤 시도인지 알려 준다) |
| `POST mfa/resend` | — | `{sent_to}`. 마지막 발송 뒤 1분이 안 지났으면 429 |
| `POST password` | `{current_password, new_password}` | `{next: "done", csrf_token, user}`. 세션을 새로 발급한다 |
| `POST logout` | — | `{message}` |
| `POST unlock` | `{password}` | `{csrf_token}`, 틀리면 403 |
| `GET me` | — | `{user, csrf_token, screen_lock_minutes, must_change_password}` |
| `GET brand`·`GET password-rules` | — (세션 없이) | `{company_name}` · `{text}` |
| `POST setup-link` | `{emp_no, email}` | 늘 200 `{message}` |
| `POST setup/peek` | `{token}` | `{name_masked, emp_no}` (토큰을 쓰지 않는다) |
| `POST setup` | `{token, new_password}` | 200 `{message}` |
| `GET next?path=` | — | `{path}` `auth_safe_next`의 결과(없으면 null) |

- 세션은 서버 쪽(`sy_session`, 토큰의 SHA-256) + `HttpOnly`·`SameSite=Lax` 쿠키(`gw_session`). CSRF 토큰은 세션 토큰의 HMAC이고
  GET이 아닌 요청의 `X-CSRF-Token` 헤더로 온다. `Lax`인 까닭은 7.3절(ERP 화면에서 새 탭으로 오는 이동에 쿠키가 따라와야 한다).
- 2단계 인증 1단계를 통과했다는 표는 서명한 쿠키(`gw_mfa`)에 담는다. 그래서 `/auth/mfa`는 `{code}`만 받는다.
- `next: "password"`인 동안 세션은 있지만 다른 API는 403(`password_change_required`).
- 실패 문구는 하나다(5.1절): "사용자ID 또는 비밀번호가 맞지 않습니다". `비밀번호미설정`이면 같은 문구에 `code: "password_not_set"`만 더한다.
"""

from __future__ import annotations

import secrets
from datetime import datetime, time, timedelta

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.errors import AppError, FieldError, Forbidden, Invalid, Unauthenticated
from plant_common.security import (
    PasswordPolicy, check_password, hash_mfa_code, hash_password, new_token, read_ticket, sha256_hex, sign_ticket,
    verify_password,
)
from plant_common.web import Principal, SessionAuth
from plant_common.web.demo_login import LOCKED, NOT_USABLE, add_demo_login

from ..nt.mailing import SECRET_MASKS, send_secret_mail
from ..og.models import OgEmp
from .models import SyLoginLog, SyMfaChallenge, SyPwHistory, SyPwSetupToken, SySession, SyUser
from .services import (
    _CURRENT_PRINCIPAL, SYSTEM_NAMES, account_log, auth_safe_next, code, code_name, effective_groups, emp_is_active,
    emp_is_internal, end_user_sessions, env, env_int, login_policy, member_groups, notify_account_locked, program_by_id,
    status_blocks_login, user_can_login, user_dept,
)

MFA_COOKIE = "gw_mfa"
GENERIC_FAIL = "사용자ID 또는 비밀번호가 맞지 않습니다."
LOGIN_PROGRAM = "01-01"
RESEND_WAIT_SEC = 60
SETUP_REQUEST_MSG = "입력한 정보가 등록된 것과 맞으면 메일을 보냈습니다."


class TooSoon(AppError):
    """다시 보내기를 너무 일찍 눌렀다."""

    status = 429
    code = "too_soon"


class GwSessionAuth(SessionAuth):
    """공용 세션 인증에 지금 요청의 로그인한 사람을 `services.current_principal()`로 남기는 것만 더한다.
    (`in_group`·`has_func`가 이 요청의 2단계 인증 상태를 보려고 쓴다, 7.1절 7번.) 쿠키는 공용 그대로 `SameSite=Lax`다."""

    def principal(self, request: Request, *, allow_password_change: bool = False) -> Principal:
        p = super().principal(request, allow_password_change=allow_password_change)
        _CURRENT_PRINCIPAL.set(p)
        return p


# ---------------------------------------------------------------- 공통


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _emp(s: Session, u: SyUser) -> OgEmp | None:
    return s.get(OgEmp, u.emp_seq) if u.emp_seq else None


def _name(s: Session, u: SyUser) -> str:
    e = _emp(s, u)
    return e.emp_name if e else SYSTEM_NAMES.get(u.user_id, u.user_id)


def mask_name(name: str | None) -> str:
    """이름 가림(`김도윤` → `김*윤`, 두 글자는 `김*`)."""
    n = name or ""
    if len(n) <= 1:
        return n
    return n[0] + "*" if len(n) == 2 else n[0] + "*" * (len(n) - 2) + n[-1]


def must_change_password(s: Session, u: SyUser) -> bool:
    """7.3절 6번: 임시 비밀번호이거나 유효일수가 지났다."""
    if code_name(u.pw_type) == "임시":
        return True
    p = login_policy(s)
    if p.pw_valid_days and u.pw_changed_at:
        return clock.now() > u.pw_changed_at + timedelta(days=int(p.pw_valid_days))
    return False


def mfa_required(s: Session, u: SyUser) -> bool:
    """7.3절 5번. 2단계 인증 필수 그룹의 구성원이거나, 정책이 전체(`all`)·지정 사용자(`listed`, 2단계 인증을 등록한 사람)를 대상으로 한다."""
    if any(g.mfa_required for g in member_groups(s, u)):
        return True
    p = login_policy(s)
    if not p.mfa_use:
        return False
    if p.mfa_target == "all":
        return True
    return p.mfa_target == "listed" and u.mfa_enrolled_at is not None


def _log_login(s: Session, *, input_user_id: str, user: SyUser | None, result: str, request: Request,
               session_hash: str | None = None, mfa_method: str | None = None) -> None:
    s.add(SyLoginLog(login_at=clock.now(), input_user_id=(input_user_id or "")[:50],
                     user_seq=user.user_seq if user else None, client_ip=_ip(request),
                     user_agent=(request.headers.get("user-agent") or "")[:300], result=code("1503", result, session=s),
                     mfa_method=mfa_method, session_hash=session_hash))


def _end_session(s: Session, sess: SySession, kind: str) -> None:
    now = clock.now()
    if sess.ended_at is None:
        sess.ended_at, sess.end_kind = now, code("1504", kind, session=s)
    s.execute(update(SyLoginLog).where(SyLoginLog.session_hash == sess.session_hash, SyLoginLog.logout_at.is_(None))
              .values(logout_at=now, logout_kind=code("1504", kind, session=s)))


def register_fail(s: Session, u: SyUser) -> bool:
    """비밀번호 실패: 실패 횟수 +1(`로그인실패` 기록). 정책의 횟수에 이르면 `잠김`(앞 상태를 보관, `SY-ACCOUNT-LOCKED`). 잠겼으면 True."""
    u.fail_count = int(u.fail_count or 0) + 1
    account_log(s, "로그인실패", u.user_seq, {"fail_count": u.fail_count})
    p = login_policy(s)
    if p.fail_limit and u.fail_count >= p.fail_limit and code_name(u.user_status) != "잠김":
        old = u.user_status
        u.prev_status = old
        u.user_status = code("1501", "잠김", session=s)
        account_log(s, "상태변경", u.user_seq, {"user_status": [code_name(old), "잠김"], "reason": "비밀번호 실패"})
        notify_account_locked(s, u)
        return True
    return False


def user_json(s: Session, u: SyUser) -> dict:
    """`/auth/me`의 `user`. `rank_nm`은 머리 띠의 `이름 직급`용(백엔드-약속.md 1절 가정)."""
    e = _emp(s, u)
    dept, bu = user_dept(s, e)
    return {
        "user_seq": u.user_seq,
        "user_id": u.user_id,
        "name": _name(s, u),
        "emp_seq": e.emp_seq if e else None,
        "emp_no": e.emp_no if e else None,
        "emp_nm": e.emp_name if e else None,
        "rank_nm": code_name(e.grade_cd) if e else None,
        "duty_nm": code_name(e.duty_cd) if e else None,
        "dept_seq": dept.dept_seq if dept else None,
        "dept_cd": dept.dept_cd if dept else (e.dept_cd if e else None),
        "dept_nm": dept.dept_name if dept else None,
        "biz_unit_seq": bu.biz_unit_seq if bu else None,
        "biz_unit_cd": bu.biz_unit_cd if bu else None,
        "biz_unit_nm": bu.biz_unit_name if bu else None,
        "is_admin": bool(u.is_super),
        "is_ext": False,
        # 서버의 오늘. 화면의 기본값·"오늘" 표시가 브라우저 날짜가 아니라 이 날짜를 쓴다(시연 기준일 `GW_DEMO_TODAY`를 따르게)
        "today": clock.today().isoformat(),
    }


def read_session(s: Session, raw_token: str, *, touch: bool) -> Principal | None:
    """세션 쿠키 → 로그인한 사람. 세션이 끝났거나 만료됐거나 계정을 쓸 수 없으면 None(401).
    `touch`면 마지막 접근 시각을 올리고 끝난 세션을 닫는다. 아니면 읽기만 한다(`auth_current`, 7.3절)."""
    sess = s.get(SySession, sha256_hex(raw_token))
    if sess is None or sess.ended_at is not None:
        return None
    u = s.get(SyUser, sess.user_seq)
    now = clock.now()
    if not user_can_login(s, u):
        if touch:
            _end_session(s, sess, "강제")
        return None
    p = login_policy(s)
    if p.session_timeout_min and now > sess.last_access_at + timedelta(minutes=int(p.session_timeout_min)):
        if touch:
            _end_session(s, sess, "세션만료")
        return None
    if touch:
        sess.last_access_at = now
    e = _emp(s, u)
    dept, bu = user_dept(s, e)
    mfa_done = sess.mfa_at is not None
    groups = effective_groups(s, u, mfa_done)
    return Principal(
        user_seq=u.user_seq, user_id=u.user_id, user_name=_name(s, u), emp_seq=u.emp_seq,
        emp_no=e.emp_no if e else None, biz_unit_seq=bu.biz_unit_seq if bu else None,
        dept_seq=dept.dept_seq if dept else None, is_admin=bool(u.is_super), is_ext=False,
        group_seqs=tuple(g.group_seq for g in groups), must_change_password=must_change_password(s, u),
        session_id=sess.session_hash,
        extra={"mfa_done": mfa_done, "dept_cd": e.dept_cd if e else None, "groups": [g.group_cd for g in groups],
               "session_issued_at": sess.issued_at})


def load_principal(s: Session, raw_token: str) -> Principal | None:
    """`SessionAuth`의 loader."""
    return read_session(s, raw_token, touch=True)


def auth_current(request: Request) -> dict | None:
    """7.3절·9.1절: 요청의 세션 쿠키로 세션을 찾아 `{user_seq, emp_no, name, dept_cd, groups, mfa_done, session_issued_at}`을 준다.
    세션이 없거나 만료·사용 불가면 None. 세션 시각을 갱신하지 않는다(확인만으로 세션이 늘어나지 않게).
    `groups`는 권한 계산에 쓰는 그룹코드(2단계 인증을 마치지 않았으면 관리 그룹은 빠진다, 7.1절 7번)."""
    from plant_common.system import cfg

    c = cfg()
    raw = request.cookies.get(c.extra["settings"].cookie_name)
    if not raw:
        return None
    with c.database.session() as s:
        p = read_session(s, raw, touch=False)
    if p is None:
        return None
    return {"user_seq": p.user_seq, "user_id": p.user_id, "emp_no": p.emp_no, "name": p.user_name,
            "dept_cd": p.extra.get("dept_cd"), "groups": list(p.extra.get("groups", [])),
            "mfa_done": bool(p.extra.get("mfa_done")), "session_issued_at": p.extra.get("session_issued_at")}


def open_session(s: Session, u: SyUser, request: Request, response: Response, sa: SessionAuth, *,
                 mfa_at: datetime | None = None, mfa_method: str | None = None, log: bool = True) -> dict:
    """7.3절 7번: 세션 발급, 로그인 기록, 실패 0, `last_login_at`. 6번이면 `next: password`.
    `log`가 거짓이면 로그인 기록과 `last_login_at`을 건드리지 않는다(비밀번호를 바꾼 뒤 세션을 새로 줄 때)."""
    raw = new_token()
    h = sha256_hex(raw)
    now = clock.now()
    s.add(SySession(session_hash=h, user_seq=u.user_seq, issued_at=now, last_access_at=now, client_ip=_ip(request),
                    user_agent=(request.headers.get("user-agent") or "")[:300], mfa_at=mfa_at))
    u.fail_count = 0
    if log:
        u.last_login_at = now
        _log_login(s, input_user_id=u.user_id, user=u, result="성공", request=request, session_hash=h,
                   mfa_method=mfa_method)
    sa.set_cookie(response, raw)
    response.delete_cookie(MFA_COOKIE, path="/")
    return {"next": "password" if must_change_password(s, u) else "done", "csrf_token": sa.csrf(raw),
            "user": user_json(s, u)}


def policy_of(s: Session) -> PasswordPolicy:
    p = login_policy(s)
    return PasswordPolicy(min_len=p.pw_min_len, repeat_limit=p.pw_repeat_limit, req_digit=p.req_digit,
                          req_upper=p.req_upper, req_lower=p.req_lower, req_special=p.req_special,
                          reuse_limit=p.reuse_limit)


def set_password(s: Session, u: SyUser, new: str, *, temp: bool = False) -> list[str]:
    """비밀번호 정책 검사(길이·반복·문자 종류·재사용·사번 포함 금지, ERP 01 7.4절과 같다) 뒤 바꾼다.
    어긋나면 이유 목록을 돌려주고 바꾸지 않는다. 관리자가 정하는 임시 비밀번호는 `temp=True`(01-07)."""
    p = login_policy(s)
    e = _emp(s, u)
    history = [h.pw_hash for h in s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)
                                            .order_by(SyPwHistory.serl.desc()).limit(max(int(p.reuse_limit or 0), 1)))]
    if u.pw_hash:
        history = [u.pw_hash] + history
    email = e.email if e else None
    errs = check_password(new, policy_of(s), personal=[u.user_id, e.emp_no if e else None,
                                                       email.split("@")[0] if email else None],
                          history_hashes=history)
    if errs:
        return errs
    if u.pw_hash:
        serl = (s.scalar(select(SyPwHistory.serl).where(SyPwHistory.user_seq == u.user_seq)
                         .order_by(SyPwHistory.serl.desc()).limit(1)) or 0) + 1
        s.add(SyPwHistory(user_seq=u.user_seq, serl=serl, pw_hash=u.pw_hash, changed_at=clock.now()))
    u.pw_hash = hash_password(new)
    u.pw_type = code("1502", "임시" if temp else "인증", session=s)
    u.pw_changed_at = clock.now()
    account_log(s, "비밀번호변경", u.user_seq, {"pw_type": "임시" if temp else "인증"})
    return []


def password_rules_text(s: Session) -> str:
    p = login_policy(s)
    kinds = [k for k, on in (("숫자", p.req_digit), ("영문 대문자", p.req_upper), ("영문 소문자", p.req_lower),
                             ("특수문자", p.req_special)) if on]
    lines = [f"{p.pw_min_len}자 이상으로 정하십시오."]
    if kinds:
        lines.append(f"{', '.join(kinds)}를 모두 넣으십시오.")
    if p.pw_repeat_limit and p.pw_repeat_limit > 1:
        lines.append(f"같은 문자를 {p.pw_repeat_limit}번 이상 연속해 쓸 수 없습니다.")
    lines.append("사용자ID·사번·이메일 앞부분을 그대로 쓸 수 없습니다.")
    if p.reuse_limit:
        lines.append(f"최근 {p.reuse_limit}번 안에 쓴 비밀번호는 다시 쓸 수 없습니다.")
    if p.pw_valid_days:
        lines.append(f"{p.pw_valid_days}일마다 바꿔야 합니다.")
    return "\n".join(lines)


# ---------------------------------------------------------------- 설정 링크 (7.4절)


def _setup_link_mail(s: Session, u: SyUser, to: str, token: str, valid_min: int, purpose: str = "첫설정") -> None:
    """메일 본문에는 링크 전체가 들어가야 한다. 알림 엔진의 메일 보내기(`send_secret_mail`)가 보내고, 메일 기록(`nt_mail`)에는
    링크를 "(설정 링크 — 메일에서만 보입니다)"로 가려 남긴다(7.4절·7.12절). 규칙은 첫 설정이면 `SY-ACCOUNT-NEW`, 아니면 `SY-PW-LINK`."""
    base = (env("sy.base_url", "", session=s) or "").rstrip("/")
    company = env("sy.company_name", "그룹웨어", session=s)
    link = f"{base}/setup#{token}"
    send_secret_mail("SY-ACCOUNT-NEW" if purpose == "첫설정" else "SY-PW-LINK", u.user_seq, to,
                     f"[{company}] 비밀번호 설정 링크",
                     f"{_name(s, u)}님, 아래 링크에서 비밀번호를 설정하십시오. 링크는 {valid_min}분 동안 한 번만 쓸 수 있습니다.\n"
                     f"{link}\n본인이 요청하지 않았다면 이 메일을 무시하십시오.",
                     secrets={link: SECRET_MASKS["link"], token: "(가림)"}, session=s)


def send_setup_link(s: Session, u: SyUser, to: str, *, purpose: str, request_ip: str, requested_by: int | None = None,
                    extra: dict | None = None) -> str:
    """설정 링크를 만들어 메일로 보낸다(토큰은 32바이트 난수, 서버는 SHA-256만 둔다). 만든 토큰 원문을 돌려주지 않는다.
    `extra`는 계정 변경 기록의 세부에 더할 것(IF-AI-12의 승인 번호·승인자. 링크·토큰은 넣지 않는다)."""
    valid_min = env_int("acct.setup_link_valid_min", 30, session=s)
    token = new_token(32)
    now = clock.now()
    s.add(SyPwSetupToken(token_hash=sha256_hex(token), user_seq=u.user_seq, purpose=purpose,
                         sent_to=mail.mask_email(to) or "", requested_at=now, requested_ip=request_ip,
                         requested_by=requested_by, expires_at=now + timedelta(minutes=valid_min)))
    account_log(s, "설정링크발송", u.user_seq, {"purpose": purpose, "sent_to": mail.mask_email(to), **(extra or {})})
    _setup_link_mail(s, u, to, token, valid_min, purpose)
    return "ok"


def _find_setup_token(s: Session, token: str) -> tuple[SyPwSetupToken, SyUser] | None:
    row = s.get(SyPwSetupToken, sha256_hex(token or ""))
    if row is None or row.used_at is not None or clock.now() > row.expires_at:
        return None
    u = s.get(SyUser, row.user_seq)
    if u is None or not u.can_login or code_name(u.user_status) == "영구중지":
        return None
    return row, u


# ---------------------------------------------------------------- 라우터


def build_auth_router(database, sa: SessionAuth, secret: str) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/auth", tags=["auth"])
    any_user = sa.dependency(allow_password_change=True)

    def _ctx(s: Session, request: Request, user_seq=None):
        p = program_by_id(s, LOGIN_PROGRAM)
        return ctxmod.use(ctxmod.RunContext(user_seq=user_seq, actor_kind="user", client_ip=_ip(request),
                                            program_id=LOGIN_PROGRAM, program_seq=p.program_seq if p else None))

    def _new_digits(n: int) -> str:
        return f"{secrets.randbelow(10 ** n):0{n}d}"

    def _issue_mfa(s: Session, u: SyUser, response: Response, request: Request, *, purpose: str = "로그인") -> str | None:
        """인증번호를 메일로 보내고 1단계 통과 표(쿠키)를 준다. 받을 메일이 없으면 None."""
        e = _emp(s, u)
        to = e.email if e else None
        if not to:
            return None
        p = login_policy(s)
        n = int(p.mfa_code_len or 6)
        minutes = int(p.mfa_code_valid_min or 5)
        method = (p.mfa_methods or "").split(",")[0].strip() or code("1505", "E-mail", session=s)
        ch = SyMfaChallenge(user_seq=u.user_seq, purpose=purpose, method=method, code_hash="-",
                            sent_to=mail.mask_email(to) or "", expires_at=clock.now() + timedelta(minutes=minutes),
                            try_count=0)
        s.add(ch)
        s.flush()
        digits = _new_digits(n)
        ch.code_hash = hash_mfa_code(secret, ch.challenge_seq, digits)
        company = env("sy.company_name", "그룹웨어", session=s)
        send_secret_mail("SY-MFA-CODE", u.user_seq, to, f"[{company}] 로그인 인증번호",
                         f"인증번호: {digits}\n{minutes}분 안에 입력하십시오.", secrets={digits: SECRET_MASKS["code"]}, session=s)
        response.set_cookie(MFA_COOKIE, sign_ticket(secret, str(ch.challenge_seq)), httponly=True, samesite="lax",
                            secure=sa.secure_cookie, path="/", max_age=(minutes + 5) * 60)
        return ch.sent_to

    def _ticket_challenge(s: Session, request: Request) -> SyMfaChallenge | None:
        ticket = request.cookies.get(MFA_COOKIE)
        seq = read_ticket(secret, ticket) if ticket else None
        return s.get(SyMfaChallenge, int(seq)) if seq and seq.isdigit() else None

    @r.get("/brand", summary="로그인 화면 머리의 회사 표시 이름(세션 없이)")
    def brand():
        with database.session() as s:
            return {"company_name": env("sy.company_name", "그룹웨어 결재", session=s)}

    @r.get("/password-rules", summary="비밀번호 규칙 안내문(세션 없이)")
    def password_rules():
        with database.session() as s:
            return {"text": password_rules_text(s)}

    @r.get("/next", summary="돌아갈 경로 확인(auth_safe_next)")
    def safe_next(path: str = Query("")):
        with database.session() as s:
            return {"path": auth_safe_next(path, session=s)}

    def open_demo(user_id: str, request: Request, response: Response) -> str | None:
        """시연 서버의 바로 로그인(plant_common.web.demo_login). 비밀번호와 로그인 2단계 인증만 건너뛰고 계정 상태는 똑같이 본다."""
        with database.session() as s, _ctx(s, request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None or not u.can_login:
                return NOT_USABLE
            if not user_can_login(s, u):
                blocked = status_blocks_login(u) or "사용불가상태"
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
                return LOCKED if blocked == "잠김" else NOT_USABLE
            open_session(s, u, request, response, sa)
        return None

    add_demo_login(r, "GW_DEMO_LOGIN", open_demo)

    @r.post("/login", summary="로그인 (7.3절)")
    def login(request: Request, response: Response, body: dict = Body(...)):
        user_id = str(body.get("user_id") or "").strip()
        password = str(body.get("password") or "")
        fail_code: str | None = None
        with database.session() as s, _ctx(s, request):
            u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
            if u is None or not u.can_login:  # 1
                _log_login(s, input_user_id=user_id, user=None, result="없는사용자", request=request)
            elif code_name(u.pw_type) == "미설정" or not u.pw_hash:  # 2
                _log_login(s, input_user_id=user_id, user=u, result="비밀번호미설정", request=request)
                fail_code = "password_not_set"
            elif (blocked := status_blocks_login(u)) is not None:  # 3 사용자상태
                _log_login(s, input_user_id=user_id, user=u, result=blocked, request=request)
            elif u.emp_seq is not None and not emp_is_active(_emp(s, u)):  # 3 재직
                _log_login(s, input_user_id=user_id, user=u, result="사용불가상태", request=request)
            elif not verify_password(u.pw_hash, password):  # 4
                locked = register_fail(s, u)
                _log_login(s, input_user_id=user_id, user=u, result="잠김" if locked else "비밀번호오류", request=request)
            elif mfa_required(s, u):  # 5
                sent_to = _issue_mfa(s, u, response, request)
                if sent_to is None:
                    _log_login(s, input_user_id=user_id, user=u, result="2단계인증실패", request=request)
                    fail_code = "mfa_no_email"
                else:
                    return {"next": "mfa", "csrf_token": None, "user": None, "sent_to": sent_to}
            else:  # 6, 7
                return open_session(s, u, request, response, sa)
        if fail_code == "mfa_no_email":
            raise Unauthenticated("2단계 인증번호를 받을 이메일이 등록되어 있지 않습니다. 시스템관리자에게 문의하십시오.",
                                  code=fail_code)
        raise Unauthenticated(GENERIC_FAIL, **({"code": fail_code} if fail_code else {}))

    @r.post("/mfa", summary="2단계 인증번호 확인 (7.3절 5번)")
    def mfa(request: Request, response: Response, body: dict = Body(...)):
        digits = str(body.get("code") or "").strip()
        fail_msg = None
        with database.session() as s, _ctx(s, request):
            ch = _ticket_challenge(s, request)
            u = s.get(SyUser, ch.user_seq) if ch else None
            now = clock.now()
            limit = int(login_policy(s).mfa_fail_limit or 5)
            if ch is None or u is None:
                fail_msg = "로그인부터 다시 하십시오."
            elif ch.used_at is not None or now > ch.expires_at or ch.try_count >= limit:
                fail_msg = "인증번호가 만료되었습니다. 다시 로그인하십시오."
            elif ch.code_hash != hash_mfa_code(secret, ch.challenge_seq, digits):
                ch.try_count += 1
                if ch.try_count >= limit:
                    ch.used_at = now  # 그 인증번호는 무효
                    fail_msg = f"인증번호를 {limit}회 틀렸습니다. 다시 로그인하십시오."
                else:
                    fail_msg = "인증번호가 맞지 않습니다."
                _log_login(s, input_user_id=u.user_id, user=u, result="2단계인증실패", request=request, mfa_method=ch.method)
            if fail_msg is None:
                if not user_can_login(s, u):
                    fail_msg = "사용할 수 없는 계정입니다."
                else:
                    ch.used_at = now
                    if u.mfa_enrolled_at is None:
                        u.mfa_enrolled_at = now
                        account_log(s, "2단계인증등록", u.user_seq, {"method": code_name(ch.method)})
                    return open_session(s, u, request, response, sa, mfa_at=now, mfa_method=ch.method)
        raise Unauthenticated(fail_msg)

    @r.post("/mfa/resend", summary="인증번호 다시 보내기 (5.1절, 1분 뒤)")
    def mfa_resend(request: Request, response: Response):
        too_soon = False
        sent_to = None
        with database.session() as s, _ctx(s, request):
            ch = _ticket_challenge(s, request)
            u = s.get(SyUser, ch.user_seq) if ch else None
            if ch is None or u is None or ch.used_at is not None:
                raise Unauthenticated("로그인부터 다시 하십시오.")
            now = clock.now()
            if ch.created_at is not None and now < ch.created_at + timedelta(seconds=RESEND_WAIT_SEC):
                too_soon = True
            else:
                ch.used_at = now  # 앞 인증번호는 무효
                sent_to = _issue_mfa(s, u, response, request)
        if too_soon:
            raise TooSoon("인증번호는 1분 뒤에 다시 보낼 수 있습니다.")
        return {"sent_to": sent_to}

    @r.post("/password", summary="비밀번호 변경 (5.1절 변경 창, 5.6절)")
    def change_password(request: Request, response: Response, body: dict = Body(...), user: Principal = Depends(any_user)):
        cur = str(body.get("current_password") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(s, request, user.user_seq):
            u = s.get(SyUser, user.user_seq)
            if not verify_password(u.pw_hash, cur):
                msg = "현재 비밀번호가 맞지 않습니다."
                raise Invalid(msg, [FieldError("head", None, "current_password", msg)])
            errs = set_password(s, u, new)
            if errs:
                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            # 7.3절: 비밀번호를 바꾸면 그 사람의 열린 세션을 모두 끝낸다. 지금 세션도 끝내고 인증 상태를 이어 받는 새 세션을 준다
            # (비밀번호 변경은 새 로그인이 아니므로 로그인 기록은 남기지 않는다).
            old = s.get(SySession, user.session_id)
            mfa_at = old.mfa_at if old else None
            end_user_sessions(s, u.user_seq, "계정변경")
            return open_session(s, u, request, response, sa, mfa_at=mfa_at, log=False)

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
                end_user_sessions(s, u.user_seq, "강제")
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
            return {"user": user_json(s, u), "csrf_token": user.csrf_token,
                    "must_change_password": user.must_change_password,
                    "screen_lock_minutes": int(login_policy(s).lock_screen_min or 0)}

    @r.post("/setup-link", summary="비밀번호 설정 링크 요청 (01-02 요청 단계, 7.4절)")
    def setup_link(request: Request, body: dict = Body(...)):
        emp_no = str(body.get("emp_no") or "").strip()
        email = str(body.get("email") or "").strip().casefold()
        with database.session() as s, _ctx(s, request):
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first() if emp_no else None
            u = s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).first() if e else None
            ok = (e is not None and u is not None and u.can_login and emp_is_internal(e)
                  and code_name(u.user_status) != "영구중지" and bool(e.email) and e.email.strip().casefold() == email)
            if ok:
                today = datetime.combine(clock.today(), time.min)
                n = s.scalar(select(func.count()).select_from(SyPwSetupToken).where(
                    SyPwSetupToken.user_seq == u.user_seq, SyPwSetupToken.requested_at >= today,
                    SyPwSetupToken.requested_by.is_(None)))
                if n < env_int("acct.setup_link_daily_limit", 3, session=s):  # 한도를 넘으면 조용히 보내지 않는다
                    purpose = "첫설정" if code_name(u.pw_type) == "미설정" else "찾기"
                    send_setup_link(s, u, e.email, purpose=purpose, request_ip=_ip(request))
        return {"message": SETUP_REQUEST_MSG}

    @r.post("/setup/peek", summary="설정 링크 확인(토큰을 쓰지 않는다)")
    def setup_peek(request: Request, body: dict = Body(...)):
        with database.session() as s:
            found = _find_setup_token(s, str(body.get("token") or ""))
            if found is None:
                raise Invalid("설정 링크가 만료되었거나 이미 사용했습니다. 새 링크를 받으십시오.")
            _row, u = found
            e = _emp(s, u)
            return {"name_masked": mask_name(e.emp_name if e else u.user_id), "emp_no": e.emp_no if e else u.user_id}

    @r.post("/setup", summary="새 비밀번호 설정 (01-02 설정 단계, 5.2절)")
    def setup(request: Request, body: dict = Body(...)):
        token = str(body.get("token") or "")
        new = str(body.get("new_password") or "")
        with database.session() as s, _ctx(s, request):
            found = _find_setup_token(s, token)
            if found is None:
                raise Invalid("설정 링크가 만료되었거나 이미 사용했습니다. 새 링크를 받으십시오.")
            row, u = found
            errs = set_password(s, u, new)
            if errs:
                raise Invalid(errs[0], [FieldError("head", None, "new_password", e) for e in errs])
            row.used_at, row.used_ip = clock.now(), _ip(request)
            u.fail_count = 0
            if code_name(u.user_status) == "잠김" and u.prev_status:  # 잠김이면 앞 상태로(휴면은 풀지 않는다)
                u.user_status, u.prev_status = u.prev_status, None
                account_log(s, "상태변경", u.user_seq, {"user_status": ["잠김", code_name(u.user_status)], "reason": "비밀번호 설정"})
            end_user_sessions(s, u.user_seq, "계정변경")
        return {"message": "비밀번호를 설정했습니다. 로그인하십시오."}

    return r
