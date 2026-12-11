"""사용자·그룹·설정 링크·로그인 정책 (AI 01 2절).

로그인 정책은 ERP의 기본값(ERP 01 7.4절)을 따르고 값은 환경설정(`sy_env`)에 둔다: 실패 5회 잠금, 세션 30분,
인증번호 6자리·5분, 설정 링크 24시간. 허브에는 정책 화면이 없다(ERP 로그인 정책 표를 옮기지 않았다).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.codes import code, code_name
from plant_common.security import PasswordPolicy, new_token, sha256_hex
from plant_common.settings import env_int, env_value
from plant_common.system import cfg

from .models import SyEmp, SyGroup, SyGroupMember, SyLoginLog, SySession, SySetupLink, SyUser

IT_OPS, EMP, EXT, AUDIT = "IT-OPS", "EMP", "EXT", "AUDIT"
GROUPS = (IT_OPS, EMP, EXT, AUDIT)
ST_ACTIVE, ST_LOCKED, ST_STOPPED = "사용", "잠김", "중지"


def status_code(name: str, s: Session | None = None) -> str:
    return code("1001", name, session=s)


def status_name(u: SyUser) -> str | None:
    return code_name(u.login_status)


def fail_limit(s: Session) -> int:
    return env_int("SY_LOGIN_FAIL_LIMIT", 5, session=s)


def session_timeout_min(s: Session) -> int:
    return env_int("SY_SESSION_TIMEOUT_MIN", 30, session=s)


def mfa_valid_min(s: Session) -> int:
    return env_int("SY_MFA_VALID_MIN", 5, session=s)


def setup_link_hours(s: Session) -> int:
    return env_int("SY_SETUP_LINK_HOURS", 24, session=s)


def password_policy() -> PasswordPolicy:
    return PasswordPolicy()  # ERP 기본값과 같다(9자 이상, 숫자·영문 소문자·특수문자, 최근 3개 재사용 금지)


# ---------------------------------------------------------------- 그룹


def group(s: Session, group_cd: str) -> SyGroup:
    g = s.scalars(select(SyGroup).where(SyGroup.group_cd == group_cd)).first()
    if g is None:
        raise LookupError(f"그룹 '{group_cd}'이(가) 없습니다.")
    return g


def user_groups(s: Session, user_seq: int) -> list[str]:
    q = (select(SyGroup.group_cd).join(SyGroupMember, SyGroupMember.group_seq == SyGroup.group_seq)
         .where(SyGroupMember.user_seq == user_seq).order_by(SyGroup.group_cd))
    return list(s.scalars(q))


def add_member(s: Session, user_seq: int, group_cd: str, *, auto: bool = False) -> bool:
    g = group(s, group_cd)
    if s.get(SyGroupMember, (g.group_seq, user_seq)) is not None:
        return False
    s.add(SyGroupMember(group_seq=g.group_seq, user_seq=user_seq, auto_yn=auto))
    s.flush()
    return True


def remove_member(s: Session, user_seq: int, group_cd: str, *, only_auto: bool = False) -> bool:
    g = group(s, group_cd)
    m = s.get(SyGroupMember, (g.group_seq, user_seq))
    if m is None or (only_auto and not m.auto_yn):
        return False
    s.delete(m)
    s.flush()
    return True


def mfa_required(s: Session, u: SyUser) -> bool:
    """로그인 때 2단계 인증: 관리자(`hubadmin`)와 로그인 2단계 인증 그룹(IT-OPS)은 늘(01 2.1절)."""
    if u.is_system:
        return True
    q = (select(SyGroup.mfa_login).join(SyGroupMember, SyGroupMember.group_seq == SyGroup.group_seq)
         .where(SyGroupMember.user_seq == u.user_seq))
    return any(bool(x) for x in s.scalars(q))


# ---------------------------------------------------------------- 사용자


def emp_of(s: Session, u: SyUser) -> SyEmp | None:
    return s.get(SyEmp, u.emp_no) if u.emp_no else None


def user_email(s: Session, u: SyUser) -> str | None:
    emp = emp_of(s, u)
    return (emp.email if emp and emp.email else None) or u.email


def user_name(s: Session, u: SyUser) -> str:
    emp = emp_of(s, u)
    return emp.emp_name if emp else u.user_id


def user_by_emp(s: Session, emp_no: str) -> SyUser | None:
    return s.scalars(select(SyUser).where(SyUser.emp_no == emp_no)).first()


def revoke_sessions(s: Session, user_seq: int, *, keep_session_id: str | None = None, kind: str = "강제") -> int:
    now = clock.now()
    n = 0
    for sess in s.scalars(select(SySession).where(SySession.user_seq == user_seq, SySession.revoked_at.is_(None))):
        if sess.session_id == keep_session_id:
            continue
        sess.revoked_at, sess.revoke_kind = now, kind
        s.execute(update(SyLoginLog).where(SyLoginLog.session_id == sess.session_id, SyLoginLog.logout_at.is_(None))
                  .values(logout_at=now, logout_kind=kind))
        n += 1
    return n


# ---------------------------------------------------------------- 설정 링크 (01 2.1절)


def public_url() -> str:
    settings = cfg().extra.get("settings")
    return (getattr(settings, "public_url", None) or "http://127.0.0.1:8500").rstrip("/")


def issue_setup_link(s: Session, u: SyUser) -> str | None:
    """설정 링크(일회용, 24시간)를 만들어 등록된 메일로 보낸다. 앞서 보낸 쓰지 않은 링크는 무효로 한다.
    보낸 주소(가림)를 돌려준다. 메일이 없으면 만들지 않고 None. 토큰은 주소의 조각(`#` 뒤)에 실어 서버 기록에 남지 않게 한다."""
    to = user_email(s, u)
    if not to:
        return None
    now = clock.now()
    for old in s.scalars(select(SySetupLink).where(SySetupLink.user_seq == u.user_seq, SySetupLink.used_at.is_(None),
                                                   SySetupLink.revoked_at.is_(None))):
        old.revoked_at = now
    raw = new_token()
    link = SySetupLink(user_seq=u.user_seq, token_hash=sha256_hex(raw), sent_to=mail.mask_email(to),
                       expires_at=now + timedelta(hours=setup_link_hours(s)), created_at=now)
    s.add(link)
    s.flush()
    hours = setup_link_hours(s)
    mail.send(to, "[AI 허브] 비밀번호 설정 안내",
              f"AI 허브 계정이 만들어졌습니다(사용자 ID {u.user_id}).\n"
              f"아래 주소에서 {hours}시간 안에 비밀번호를 정하십시오. 주소는 한 번만 쓸 수 있습니다.\n"
              f"{public_url()}/setup#{raw}\n")
    return link.sent_to


def find_setup_link(s: Session, raw: str) -> SySetupLink | None:
    if not raw:
        return None
    link = s.scalars(select(SySetupLink).where(SySetupLink.token_hash == sha256_hex(raw))).first()
    if link is None or link.used_at is not None or link.revoked_at is not None or clock.now() > link.expires_at:
        return None
    return link


def company_label() -> str:
    """메일 제목 머리. 회사 이름은 ERP seed 한 곳에서만 정하므로 허브는 쓰지 않는다(구현 공통 지시 4.8)."""
    return env_value("SY_MAIL_PREFIX", "AI 허브") or "AI 허브"
