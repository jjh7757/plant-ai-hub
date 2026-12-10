"""01 기본관리가 다른 문서에 제공하는 처리 (설계서 01 9.5절). 다른 문서는 이 파일의 함수를 부른다.

| 처리 | 설명 |
|---|---|
| `code(major, name)`, `code_name(code_cd)` | 공용 그대로 다시 내보낸다 |
| `grade_level(code_cd)` | 보안등급 코드 → 숫자값 1~4(없으면 0). 대외비 이상 = 3 이상 |
| `config(key, default=None)` | 시스템 설정 값(형식에 맞춰 변환). `set_config`로 고친다 |
| `audit(event_cd, target_table, target_seq, label, before, after, reason, pjt_seq)` | 감사 기록 한 줄 |
| `group_members(group_cd)`, `user_by_emp_no(emp_no)`, `system_user(kind)`, `dept_of(user_seq, d)` | 사람·조직 조회 |
| `if_seq_ok(if_no, if_key, seq)` | 순번 칸을 따로 두지 않은 받는 처리의 순서 거르기 |
| `enqueue`, `if_endpoint`, `hold_inbound`, `release_hold`, `job` | 공용 연동·예약 작업 기능을 그대로 다시 내보낸다 |
| `nt_put`, `nt_extractor` | `notify.py` (알림 엔진) |

`PmsAuthProvider`는 공용 화면 라우터가 부르는 PMS의 권한 판정이다(7.1절).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db.engine import current_session, has_current_session
from plant_common.errors import Invalid
from plant_common.integration import enqueue, hold_inbound, if_endpoint, release_hold
from plant_common.jobs import job
from plant_common.screen import REGISTRY, ScreenAuth
from plant_common.security.tokens import Cipher
from plant_common.system import cfg
from plant_common.web import Principal

from .models import (
    IfKeyState, SyAuditLog, SyCode, SyConfig, SyMenu, SyMenuAuth, SyRoleGroup, SyRoleGroupMember, SySession, SyUser,
    SyUserHist,
)

__all__ = [
    "code", "code_name", "grade_level", "config", "config_list", "set_config", "audit", "group_members", "groups_of",
    "user_by_emp_no", "system_user", "dept_of", "if_seq_ok", "end_sessions", "enqueue", "if_endpoint", "hold_inbound",
    "release_hold", "job", "PmsAuthProvider", "nt_put", "nt_extractor",
]

OPEN_END = date(9999, 12, 31)


@contextmanager
def _read(session: Session | None = None) -> Iterator[Session]:
    """세션을 받았거나 지금 열린 세션이 있으면 그것을, 없으면 읽기용 세션을 잠깐 연다."""
    if session is not None:
        yield session
    elif has_current_session():
        yield current_session()
    else:
        own = cfg().database.new_session()
        try:
            yield own
        finally:
            own.close()


# ---------------------------------------------------------------- 코드·보안등급

_GRADE: dict[str, int] | None = None


def reset_grade_cache() -> None:
    global _GRADE
    _GRADE = None


def grade_level(code_cd: str | None, *, session: Session | None = None) -> int:
    """보안등급 코드(1008) → 숫자값(공개 1, 사내 2, 대외비 3, 통제기술 4). 모르는 값·빈 값은 0.

    등급을 비교하는 모든 처리는 코드가 아니라 이 숫자값을 쓴다(3.2절). 숫자값은 `sy_code.num_val`이다.
    """
    global _GRADE
    if not code_cd:
        return 0
    if _GRADE is None:
        with _read(session) as s:
            loaded = {c.code_cd: int(c.num_val or 0) for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1008"))}
        if not loaded:
            return 0  # 코드 seed 전에는 기억하지 않는다
        _GRADE = loaded
    return _GRADE.get(code_cd.strip(), 0)


# ---------------------------------------------------------------- 시스템 설정

TRUE_WORDS = {"1", "예", "y", "true", "t", "yes"}


def _to_time(text: str) -> time:
    parts = [int(x) for x in text.strip().split(":")]
    return time(*parts)


def config(key: str, default: Any = None, *, session: Session | None = None) -> Any:
    """설정 값을 형식(숫자·글·시각·예아니오·비밀)에 맞춰 돌려준다. 없거나 비었으면 `default`.

    숫자 → `int`, 예아니오 → `bool`, 시각 → `datetime.time`, 글 → `str`, 비밀 → 복호화한 `str`.
    예아니오는 `"1"`/`"0"`으로 저장한다(설정 화면의 체크 칸이 문자열 "1"/"0"으로 오간다, 12절).
    """
    with _read(session) as s:
        row = s.get(SyConfig, key)
        if row is None:
            return default
        t = row.value_type
        if t == "비밀":
            if not row.value_enc:
                return default
            return Cipher(cfg().enc_key).decrypt(row.value_enc).decode("utf-8")
        v = row.value_text
        if v is None or v == "":
            return default
        try:
            if t == "숫자":
                return int(v)
            if t == "예아니오":
                return v.strip().lower() in TRUE_WORDS
            if t == "시각":
                return _to_time(v)
        except ValueError:
            return default
        return v


def config_list(key: str, default: list[str] | None = None, *, session: Session | None = None) -> list[str]:
    """쉼표로 이은 글 설정(`01.login.mfa_groups`, `01.org.scope_duties`)을 목록으로."""
    v = config(key, None, session=session)
    if v is None:
        return list(default or [])
    return [x.strip() for x in str(v).split(",") if x.strip()]


def set_config(key: str, value: Any, *, session: Session | None = None) -> None:
    """설정 값을 바꾼다(형식 검사 포함). 설정 화면의 저장과 테스트가 쓴다. 감사 기록은 부르는 쪽이 남긴다."""
    with _read(session) as s:
        row = s.get(SyConfig, key)
        if row is None:
            raise LookupError(f"설정 키 '{key}'가 없습니다.")
        t = row.value_type
        if t == "비밀":
            row.value_text = None
            row.value_enc = Cipher(cfg().enc_key).encrypt(str(value).encode("utf-8")) if value not in (None, "") else None
        else:
            row.value_text = encode_config_value(row, value)
        s.flush()


def encode_config_value(row: SyConfig, value: Any) -> str | None:
    """형식 검사 뒤 저장할 글로 바꾼다. 어긋나면 `Invalid`."""
    if value is None or value == "":
        return None
    t = row.value_type
    if t == "숫자":
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise Invalid(f"{row.config_name}: 숫자를 넣으십시오.") from None
        if row.min_val is not None and n < row.min_val or row.max_val is not None and n > row.max_val:
            raise Invalid(f"{row.config_name}: {row.min_val}~{row.max_val} 사이의 값이어야 합니다.")
        return str(n)
    if t == "예아니오":
        if isinstance(value, bool):
            return "1" if value else "0"
        return "1" if str(value).strip().lower() in TRUE_WORDS else "0"
    if t == "시각":
        try:
            tm = value if isinstance(value, time) else _to_time(str(value))
        except (ValueError, TypeError):
            raise Invalid(f"{row.config_name}: 시각은 HH:MM 형식입니다.") from None
        return tm.strftime("%H:%M")
    return str(value)


# ---------------------------------------------------------------- 감사 기록

_ACTOR_KIND = {"user": "사용자", "if": "연동", "system": "시스템"}


def _json(v: Any) -> str | None:
    if v is None:
        return None
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text[:2000]


def audit(event_cd: str, target_table: str, target_seq: int | None = None, label: str = "", before: Any = None,
          after: Any = None, reason: str | None = None, pjt_seq: int | None = None, *,
          session: Session | None = None) -> int:
    """감사 기록(`sy_audit_log`)에 한 줄을 쓴다. `event_cd`는 코드값(1014) 또는 이름(`"계정상태변경"`).

    행위자는 실행 문맥에서 읽는다: 사람이면 `사용자`와 이름, 연동 수신이면 `연동`과 `연동:계정ID`, 예약 작업·seed면 `시스템`.
    `before`·`after`는 JSON으로 저장한다. **비밀 값(비밀번호, 인증키, 토큰)은 넣지 않는다**(6.5절). 반환: `audit_seq`.
    """
    ev = event_cd if (len(event_cd) == 7 and event_cd.isdigit()) else code("1014", event_cd)
    ctx = ctxmod.current()
    kind = _ACTOR_KIND.get(ctx.actor_kind, "시스템")
    label_actor = (ctx.actor_label or ("시스템" if kind == "시스템" else ""))[:80]
    with _read(session) as s:
        row = SyAuditLog(occurred_at=clock.now_ms(), actor_kind=kind, actor_user_seq=ctx.user_seq,
                         actor_label=label_actor, event_cd=ev, target_table=target_table, target_seq=target_seq,
                         target_label=(label or "")[:200], pjt_seq=pjt_seq, before_val=_json(before),
                         after_val=_json(after), reason=(reason or None) and reason[:500], client_ip=ctx.client_ip)
        s.add(row)
        s.flush()
        return row.audit_seq


# ---------------------------------------------------------------- 사람·조직


def groups_of(s: Session, user_seq: int) -> list[SyRoleGroup]:
    """사용자가 든 권한그룹(사용 중인 것만). 요청마다 읽는다 — 세션에 권한을 담아 두지 않는다(5.6절 규칙 6)."""
    return list(s.scalars(
        select(SyRoleGroup).join(SyRoleGroupMember, SyRoleGroupMember.group_seq == SyRoleGroup.group_seq)
        .where(SyRoleGroupMember.user_seq == user_seq, SyRoleGroup.use_yn == True)  # noqa: E712
        .order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)))


def group_members(group_cd: str, *, session: Session | None = None) -> list[int]:
    """권한그룹 구성원의 `user_seq`(계정 `사용`인 사람만)."""
    with _read(session) as s:
        return list(s.scalars(
            select(SyUser.user_seq).join(SyRoleGroupMember, SyRoleGroupMember.user_seq == SyUser.user_seq)
            .join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
            .where(SyRoleGroup.group_cd == group_cd, SyUser.acct_status_cd == code("1006", "사용", session=s),
                   SyUser.is_deleted == False)  # noqa: E712
            .order_by(SyUser.user_seq)))


def user_by_emp_no(emp_no: str, *, session: Session | None = None) -> int | None:
    """사번(외부직원번호 포함) → `user_seq`. 없으면 None."""
    with _read(session) as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.emp_no == emp_no, SyUser.is_deleted == False)).first()  # noqa: E712


SYSTEM_USERS = {"시스템": "SYSTEM", "시스템(ERP)": "SYSTEM-ERP", "SYSTEM": "SYSTEM", "SYSTEM-ERP": "SYSTEM-ERP"}


def system_user(kind: str, *, session: Session | None = None) -> int:
    """`시스템` / `시스템(ERP)` → `SYSTEM`·`SYSTEM-ERP`의 `user_seq`(배치가 만든 행의 작성자, 자동 이슈의 제기자)."""
    login_id = SYSTEM_USERS.get(kind)
    if login_id is None:
        raise ValueError(f"시스템 계정 종류를 알 수 없습니다: {kind}")
    with _read(session) as s:
        seq = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == login_id)).first()
    if seq is None:
        raise LookupError(f"시스템 계정 {login_id}가 없습니다(seed 확인).")
    return seq


def dept_of(user_seq: int, d: date | None = None, *, session: Session | None = None) -> int | None:
    """그 날의 부서(`sy_user_hist`의 유효 기간이 d를 덮는 줄). 사람이 만든 행의 `act_dept_seq`에 쓴다(7.7절)."""
    day = d or clock.today()
    with _read(session) as s:
        return s.scalars(
            select(SyUserHist.dept_seq)
            .where(SyUserHist.user_seq == user_seq, SyUserHist.valid_from <= day, SyUserHist.valid_to >= day)
            .order_by(SyUserHist.valid_from.desc()).limit(1)).first()


def end_sessions(user_seq: int, reason: str, *, session: Session | None = None) -> int:
    """그 사람의 열린 세션을 모두 끝낸다(7.1절 5: 계정이 `사용`이 아니게 되면 `계정중지`). 끝낸 수."""
    with _read(session) as s:
        r = s.execute(update(SySession).where(SySession.user_seq == user_seq, SySession.ended_at.is_(None))
                      .values(ended_at=clock.now(), end_reason=reason))
        return r.rowcount or 0


# ---------------------------------------------------------------- 연동 순서 거르기


def if_seq_ok(if_no: str, if_key: str, seq: int | None, *, changed_at: datetime | None = None,
              session: Session | None = None) -> bool:
    """새 순번이면 참이고 `if_key_state`를 갱신한다. 이미 처리한 순번 이하면 거짓(연동 계약 6절 "순서")."""
    if seq is None:
        return True
    with _read(session) as s:
        row = s.get(IfKeyState, (if_no, if_key))
        if row is None:
            s.add(IfKeyState(if_no=if_no, if_key=if_key, last_seq=seq, last_changed_at=changed_at,
                             updated_at=clock.now()))
            s.flush()
            return True
        if row.last_seq is not None and seq <= row.last_seq:
            return False
        row.last_seq = seq
        row.last_changed_at = changed_at or row.last_changed_at
        row.updated_at = clock.now()
        s.flush()
        return True


# ---------------------------------------------------------------- 화면 권한 판정 (7.1절)


class PmsAuthProvider:
    """공용 화면 라우터가 부르는 PMS의 권한 판정.

    그 화면의 `menu_cd` 중 하나라도 사용자의 권한그룹(`sy_menu_auth`)에 있고 메뉴 `use_yn`이 켜져 있으면 읽기·쓰기·엑셀이
    모두 참이다(PMS는 메뉴 단위로 읽기/쓰기를 나누지 않는다). 프로젝트 안에서 할 수 있는 일은 역할(8.3절)이 정한다.
    권한은 요청마다 DB에서 읽는다. 엑셀의 등급 검사(7.4절)는 엑셀 구현에서 붙인다.
    """

    def screen_auth(self, s: Session, user: Principal, program_id: str) -> ScreenAuth:
        scr = REGISTRY.get(program_id)
        menu_cds = tuple(getattr(scr, "menu_cds", lambda: ())()) if scr is not None else ()
        if not menu_cds:
            return ScreenAuth()
        hit = s.scalars(
            select(SyMenu.menu_seq)
            .join(SyMenuAuth, SyMenuAuth.menu_seq == SyMenu.menu_seq)
            .join(SyRoleGroup, SyRoleGroup.group_seq == SyMenuAuth.group_seq)
            .join(SyRoleGroupMember, SyRoleGroupMember.group_seq == SyRoleGroup.group_seq)
            .where(SyMenu.menu_cd.in_(menu_cds), SyMenu.use_yn == True, SyRoleGroup.use_yn == True,  # noqa: E712
                   SyRoleGroupMember.user_seq == user.user_seq)
            .limit(1)).first()
        return ScreenAuth.full("메뉴권한") if hit is not None else ScreenAuth()

    def action_allowed(self, s: Session, user: Principal, action_cd: str) -> bool:
        return True


# 알림 엔진(notify.py)의 공개 이름을 다시 내보낸다. 순환을 피하려고 맨 아래에서 불러온다.
from .notify import nt_extractor, nt_put  # noqa: E402
from .org import (  # noqa: E402,F401  조직 계산(7.3·7.7절): 다른 문서는 여기서 불러 쓴다
    dept_current, dept_name_at, dept_path_at, dept_rollup, dept_tree, users_in_dept,
)
