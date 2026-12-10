"""01 기본관리(sy)가 다른 문서에 주는 처리 — 그룹웨어 01 9.1절 중 권한·세션, 코드·채번·설정, 기록.

02~04는 이 파일을 직접 부르지 않고 `from gw.core import …`로 가져온다(구현 안내 5절).

세션 규약(`gw/core.py` 머리말과 같다): 처리는 DB 세션을 위치 인자로 받지 않는다. 모두 키워드 인자 `session=`을 받고,
없으면 `plant_common.db.current_session()`(화면 API·`db.session()` 블록이 연 세션)을 쓴다. 커밋하지 않는다.

사용자 인자(`Who`): `user_seq`(int) 또는 로그인한 사람(`Principal`, 화면 API에서는 `ctx.user`).
그룹의 2단계 인증 조건(7.1절 7번)은 `Principal.extra["mfa_done"]`로 본다. int로 부르면 지금 요청의 사람과 같을 때만 그 세션의
인증 상태를 쓰고, 다른 사람(알림 수신자 찾기 등)이거나 요청 밖(배치)이면 인증 조건 없이 구성원만 본다.
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from datetime import date, datetime
from typing import Any
from urllib.parse import quote, unquote, urlparse

from sqlalchemy import event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import codes as _codes
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Conflict, Invalid
from plant_common.numbering import DATE_FORMATS
from plant_common.screen.auth import GroupAuthInput, ScreenAuth, merge_screen_auth
from plant_common.security import Cipher
from plant_common.system import cfg
from plant_common.web import Principal

from ..og.models import OgBizUnit, OgDept, OgEmp
from .models import (
    SyAccountChangeLog, SyAuthChangeLog, SyCode, SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq, SyFunc,
    SyGradeClearance, SyGroupFuncAuth, SyGroupMenuAuth, SyLoginLog, SyLoginPolicy, SyProgExcept, SyProgram,
    SyProgUseLog, SySession, SyUser, SyUserGroup, SyUserGroupMember,
)

Who = int | Principal | None
GRADE_MAJOR = "1508"
SYSTEM_NAMES = {"gwadmin": "설치 관리자", "SYSTEM": "시스템", "SYSTEM-ERP": "시스템(ERP)"}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# 지금 요청의 로그인한 사람. `login.GwSessionAuth.principal`이 채운다(요청마다 따로).
_CURRENT_PRINCIPAL: ContextVar[Principal | None] = ContextVar("gw_current_principal", default=None)


def current_principal() -> Principal | None:
    return _CURRENT_PRINCIPAL.get()


# ================================================================ 코드 (7.9절)


def code(major_cd: str, name: str, *, session: Session | None = None) -> str:
    """대분류와 소분류 이름 → 코드값. 없으면 LookupError(설계서와 seed가 어긋난 것)."""
    return _codes.code(major_cd, name, session=session)


def code_name(code_cd: str | None, *, session: Session | None = None) -> str | None:
    return _codes.code_name(code_cd, session=session)


def code_list(major_cd: str, *, session: Session | None = None) -> list[dict]:
    """사용 중인 소분류를 순서대로. `[{code, name, sort_order, attr1..attr5}]`(추가 열 포함, 7.9절)."""
    s = _s(session)
    q = (select(SyCode).where(SyCode.major_cd == major_cd, SyCode.use_yn == True)  # noqa: E712
         .order_by(SyCode.sort_order, SyCode.code_cd))
    return [{"code": c.code_cd, "name": c.code_name, "sort_order": c.sort_order,
             "attr1": c.attr1, "attr2": c.attr2, "attr3": c.attr3, "attr4": c.attr4, "attr5": c.attr5}
            for c in s.scalars(q)]


def _grade_code(g: Any, session: Session | None = None) -> str | None:
    """등급 값 → 1508 코드. 코드·이름·수준(1~4) 어느 것이든 받는다."""
    if g is None or g == "":
        return None
    if isinstance(g, int):
        for c in code_list(GRADE_MAJOR, session=session):
            if c["attr1"] and int(c["attr1"]) == g:
                return c["code"]
        raise Invalid(f"등급 수준 {g}이 없습니다.")
    g = str(g).strip()
    if len(g) == 7 and g.isdigit():
        return g
    return code(GRADE_MAJOR, g, session=session)


def grade_level(code_cd: Any, *, session: Session | None = None) -> int:
    """등급 → 수준 1~4(1508의 추가 열 `수준`). 비어 있으면 0."""
    cd = _grade_code(code_cd, session)
    if cd is None:
        return 0
    row = _s(session).get(SyCode, cd)
    if row is None or row.major_cd != GRADE_MAJOR or not row.attr1:
        raise Invalid(f"등급 코드가 아닙니다: {code_cd}")
    return int(row.attr1)


def grade_max(a: Any, b: Any, *, session: Session | None = None) -> str | None:
    """두 등급 중 높은 쪽의 코드. 한쪽이 비면 다른 쪽."""
    ca, cb = _grade_code(a, session), _grade_code(b, session)
    if ca is None:
        return cb
    if cb is None:
        return ca
    return ca if grade_level(ca, session=session) >= grade_level(cb, session=session) else cb


# ================================================================ 설정 (3.4절)

_ENC_PREFIX = "enc:"
_REDACTED = ["(비밀)", "변경됨"]


def _cipher() -> Cipher:
    return Cipher(cfg().enc_key or "")


def env(key: str, default: str | None = None, *, session: Session | None = None) -> str | None:
    """환경설정 값(글). 없거나 비면 `default`. `secret` 항목은 풀어서 준다."""
    row = _s(session).scalars(select(SyEnv).where(SyEnv.env_key == key)).first()
    if row is None or row.env_value in (None, ""):
        return default
    v = row.env_value
    if row.value_type == "secret" and v.startswith(_ENC_PREFIX):
        return _cipher().decrypt(v[len(_ENC_PREFIX):].encode("ascii")).decode("utf-8")
    return v


def env_int(key: str, default: int, *, session: Session | None = None) -> int:
    v = env(key, None, session=session)
    try:
        return int(v) if v is not None else default
    except ValueError:
        return default


def env_bool(key: str, default: bool = False, *, session: Session | None = None) -> bool:
    """체크 항목. 값 `1`·`true`·`Y`가 참."""
    v = env(key, None, session=session)
    if v is None:
        return default
    return v.strip() in ("1", "true", "True", "Y", "y")


def env_code(key: str, default: str | None = None, *, session: Session | None = None) -> str | None:
    """코드 항목(예 `att.block_download_grade`) → 코드값 7자리."""
    return env(key, default, session=session)


def env_set(key: str, value: str | None, *, session: Session | None = None) -> SyEnv:
    """환경설정 값을 바꾼다(01-15 화면이 부른다). `secret`은 암호화해 저장하고 변경 기록에는 "변경됨"만 남는다(7.16절).
    숫자·체크 형식은 검사한다. 없는 키는 LookupError."""
    s = _s(session)
    row = s.scalars(select(SyEnv).where(SyEnv.env_key == key)).first()
    if row is None:
        raise LookupError(f"환경설정 '{key}'이 없습니다.")
    v = "" if value is None else str(value)
    if row.value_type == "number" and v != "":
        try:
            int(v)
        except ValueError:
            raise Invalid(f"'{row.env_name}'은(는) 숫자여야 합니다.") from None
    if row.value_type == "check" and v not in ("", "0", "1"):
        raise Invalid(f"'{row.env_name}'은(는) 0 또는 1이어야 합니다.")
    if row.value_type == "secret" and v != "":
        v = _ENC_PREFIX + _cipher().encrypt(v.encode("utf-8")).decode("ascii")
    row.env_value = v
    s.flush()
    return row


def install_secret_redaction(session_factory) -> None:
    """`secret` 환경설정의 변경 기록에서 값을 지운다(6.5·7.16절). 공용 변경 기록(`db/hooks.py`)이 쓴 직후에 돌도록
    그 훅 뒤에 건다(`create_app`이 부른다). 같은 세션 공장에 두 번 걸지 않는다."""
    if getattr(session_factory, "_gw_secret_redaction", False):
        return
    session_factory._gw_secret_redaction = True  # type: ignore[attr-defined]

    def _after_flush(session: Session, _ctx) -> None:
        keys = {str(o.env_seq) for o in (*session.new, *session.dirty, *session.deleted)
                if isinstance(o, SyEnv) and o.value_type == "secret" and o.env_seq is not None}
        if not keys:
            return
        conn = session.connection()
        tbl = SyDataChangeLog.__table__
        rows = conn.execute(select(tbl.c.log_seq, tbl.c.changes).where(tbl.c.table_name == "sy_env",
                                                                     tbl.c.row_key.in_(keys))).all()
        for log_seq, changes in rows:
            data = json.loads(changes or "{}")
            if "env_value" in data and data["env_value"] != _REDACTED:
                data["env_value"] = list(_REDACTED)
                conn.execute(update(tbl).where(tbl.c.log_seq == log_seq)
                             .values(changes=json.dumps(data, ensure_ascii=False)))

    event.listen(session_factory, "after_flush", _after_flush)


# ================================================================ 채번 (7.10절)

_TOKEN = re.compile(r"\((A|B|P)\)")
_PARENT_OK = re.compile(r"^[A-Z0-9\-]{1,10}$")


def _render(rule: SyExtKeyRule, base_date: date | datetime | None, parent: str | None) -> tuple[str, str]:
    """(줄기, `(B)` 자리에 `\\x00`이 남은 문자열). 7.10절 2~4단계."""

    def repl(m: re.Match) -> str:
        t = m.group(1)
        if t == "A":
            fmt = DATE_FORMATS.get(rule.date_kind or "없음")
            if fmt is None:
                raise Invalid(f"채번 규칙 '{rule.rule_name}'의 년월일구분 '{rule.date_kind}'을 알 수 없습니다.")
            if fmt and base_date is None:
                raise Invalid(f"채번 규칙 '{rule.rule_name}'에는 기준일이 필요합니다.")
            return base_date.strftime(fmt) if fmt else ""
        if t == "B":
            return "\x00"
        if parent is None or not str(parent).strip():  # (P)
            raise Invalid(f"채번 규칙 '{rule.rule_name}'에는 부모 번호({rule.parent_desc or '(P)'})가 필요합니다.")
        p = str(parent).strip()
        if not _PARENT_OK.match(p):
            raise Invalid(f"부모 번호 '{p}'는 영문 대문자·숫자·-만 10자 이내여야 합니다.")
        return p

    filled = _TOKEN.sub(repl, rule.pattern)
    return filled.replace("\x00", ""), filled


def next_no(rule_cd: str, base_date: date | datetime | None = None, parent: str | None = None, *,
            session: Session | None = None) -> str | None:
    """7.10절. 번호를 하나 낸다. 부른 문서의 저장과 같은 트랜잭션에서 커밋된다.

    공용 `plant_common.numbering.next_no`를 쓰지 않는 이유: 그룹웨어 `sy_ext_key_seq`에는 `unit_key`가 없고, `(A)`의
    `date_kind`가 코드가 아니라 글이며, `(P)` 부모 번호가 있다(`tests/sy/test_system.py`의 xfail 참고).

    - 자동생성여부가 꺼진 규칙은 `None`: 부른 쪽이 사람이 넣은 번호의 중복만 검사한다(1단계).
    - `(P)`는 영문 대문자·숫자·`-` 10자 이내, 없으면 Invalid(3단계). 일련번호는 줄기(`(B)`만 비운 문자열)마다 따로 센다(4단계).
    - 자릿수나 `max_len`을 넘으면 Conflict(5단계). `(B)`가 없는 규칙은 줄기가 번호이고 이미 낸 번호면 Conflict.
    - 현재값은 UPDATE로 먼저 올린다. UPDATE가 행에 쓰기 잠금을 걸어 SQL Server와 SQLite 모두에서 두 요청이 같은 번호를
      받지 않는다(`with_for_update()`는 SQL Server에서 잠금 문구를 만들지 않는다).
    """
    s = _s(session)
    rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).first()
    if rule is None:
        raise LookupError(f"채번 규칙 '{rule_cd}'이 없습니다.")
    if not rule.auto_yn:
        return None
    if base_date is None and "(A)" in rule.pattern and rule.date_kind not in (None, "없음"):
        base_date = clock.today()
    stem, filled = _render(rule, base_date, parent)
    key = (SyExtKeySeq.rule_seq == rule.rule_seq, SyExtKeySeq.stem == stem)
    now = clock.now()
    has_serial = "(B)" in rule.pattern and int(rule.serial_len or 0) > 0
    if not has_serial:
        if s.scalars(select(SyExtKeySeq).where(*key)).first() is not None:
            raise Conflict(f"번호 {stem}은(는) 이미 있습니다({rule.rule_name}).")
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem=stem, last_serial=1, updated_at=now))
        s.flush()
        number = stem
    else:
        s.flush()
        res = s.execute(update(SyExtKeySeq).where(*key)
                        .values(last_serial=SyExtKeySeq.last_serial + 1, updated_at=now)
                        .execution_options(synchronize_session=False))
        if res.rowcount:
            serial = s.scalar(select(SyExtKeySeq.last_serial).where(*key))
        else:
            serial = 1
            _insert_seq(s, rule.rule_seq, stem, now)
        length = int(rule.serial_len)
        if len(str(serial)) > length:
            raise Conflict(f"채번 규칙 '{rule.rule_name}'의 일련번호 {length}자리를 넘었습니다.")
        obj = s.get(SyExtKeySeq, (rule.rule_seq, stem))
        if obj is not None:
            s.refresh(obj)
        number = filled.replace("\x00", str(serial).zfill(length))
    if rule.max_len and len(number) > int(rule.max_len):
        raise Conflict(f"채번 규칙 '{rule.rule_name}'의 번호 {number}이(가) 최대 길이 {rule.max_len}자를 넘었습니다.")
    return number


def _insert_seq(s: Session, rule_seq: int, stem: str, now: datetime) -> None:
    row = SyExtKeySeq(rule_seq=rule_seq, stem=stem, last_serial=1, updated_at=now)
    if s.get_bind().dialect.name == "sqlite":  # SQLite는 쓰기 트랜잭션이 DB 하나를 잠가 동시 삽입이 없다
        s.add(row)
        s.flush()
        return
    try:
        with s.begin_nested():
            s.add(row)
    except IntegrityError:  # 같은 줄기의 첫 번호를 다른 요청이 먼저 넣었다 → 그 행을 올린다
        s.execute(update(SyExtKeySeq).where(SyExtKeySeq.rule_seq == rule_seq, SyExtKeySeq.stem == stem)
                  .values(last_serial=SyExtKeySeq.last_serial + 1, updated_at=now))
        raise Conflict("번호를 동시에 받는 요청이 있었습니다. 다시 저장하십시오.") from None


# ================================================================ 계정·그룹 (7.1·7.3절)


def login_policy(s: Session) -> SyLoginPolicy:
    p = s.get(SyLoginPolicy, 1)
    return p if p is not None else SyLoginPolicy(
        policy_seq=1, pw_min_len=9, pw_repeat_limit=3, req_digit=True, req_upper=False, req_lower=True,
        req_special=True, pw_valid_days=90, fail_limit=5, reuse_limit=3, session_timeout_min=30, lock_screen_min=15,
        dormant_days=90, mfa_use=True, mfa_target="admin", mfa_methods="", mfa_code_len=6, mfa_code_valid_min=5,
        mfa_fail_limit=5)  # 행이 없을 때의 기본값 = 5.11절 seed


def status_blocks_login(u: SyUser) -> str | None:
    """7.3절 3번의 사용자상태 부분. 로그인할 수 없으면 로그인결과 이름(`잠김`·`사용불가상태`), 가능하면 None."""
    st = code_name(u.user_status)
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


def emp_is_active(e: OgEmp | None) -> bool:
    """재직구분이 `재직`인 사원(수신 때 ERP가 지운 행은 아니다)."""
    return e is not None and not e.erp_deleted and code_name(e.work_status) == "재직"


def emp_is_internal(e: OgEmp | None) -> bool:
    return e is not None and code_name(e.emp_kind) == "내부사원"


def user_can_login(s: Session, u: SyUser | None) -> bool:
    """로그인 가능한 계정: `can_login`, 상태 영구사용 또는 기간 안의 기간사용, 사원이 있으면 재직(7.3절 1·3)."""
    if u is None or not u.can_login or status_blocks_login(u) is not None:
        return False
    if u.emp_seq is not None and not emp_is_active(s.get(OgEmp, u.emp_seq)):
        return False
    return True


def system_user(kind: str, *, session: Session | None = None) -> int:
    """`SYSTEM`·`SYSTEM-ERP`의 user_seq(배치·수신이 만든 행의 작성자)."""
    s = _s(session)
    if kind not in ("SYSTEM", "SYSTEM-ERP"):
        raise ValueError(f"시스템 계정 종류는 SYSTEM·SYSTEM-ERP입니다: {kind}")
    seq = s.scalar(select(SyUser.user_seq).where(SyUser.user_id == kind))
    if seq is None:
        raise LookupError(f"시스템 계정 {kind}이 없습니다(seed).")
    return seq


def emp_no_of_user(user_seq: int, *, session: Session | None = None) -> str | None:
    """사용자 → 사번(이번 단계에 필요한 최소의 사람·조직 처리. `emp_of_user`는 조직 수신 단계가 만든다)."""
    s = _s(session)
    return s.scalar(select(OgEmp.emp_no).join(SyUser, SyUser.emp_seq == OgEmp.emp_seq).where(SyUser.user_seq == user_seq))


def member_groups(s: Session, u: SyUser) -> list[SyUserGroup]:
    """계정이 든 그룹: 구성원 행이 있는 그룹 + `GENERAL`(계정이 있는 재직 내부사원이면 자동, 3.5절)."""
    groups = list(s.scalars(select(SyUserGroup).join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
                            .where(SyUserGroupMember.user_seq == u.user_seq).order_by(SyUserGroup.sort_order)))
    have = {g.group_seq for g in groups}
    if u.emp_seq is not None and user_can_login(s, u) and emp_is_internal(s.get(OgEmp, u.emp_seq)):
        for g in s.scalars(select(SyUserGroup).where(SyUserGroup.is_auto == True)):  # noqa: E712
            if g.group_seq not in have:
                groups.append(g)
    return sorted(groups, key=lambda g: (g.sort_order, g.group_seq))


def effective_groups(s: Session, u: SyUser, mfa_done: bool) -> list[SyUserGroup]:
    """권한 계산에 쓰는 그룹(7.1절 7번): 2단계 인증 필수 그룹은 이 세션이 인증을 마치지 않았으면 뺀다."""
    return [g for g in member_groups(s, u) if mfa_done or not g.mfa_required]


def _who(s: Session, who: Who, mfa_done: bool | None = None) -> tuple[SyUser | None, bool]:
    if isinstance(who, Principal):
        u = s.get(SyUser, who.user_seq)
        mfa = bool(who.extra.get("mfa_done", True))
    else:
        u = s.get(SyUser, who) if who is not None else None
        cp = current_principal()
        mfa = bool(cp.extra.get("mfa_done", True)) if cp is not None and who is not None and cp.user_seq == who else True
    return u, (mfa if mfa_done is None else mfa_done)


def in_group(user: Who, group_cd: str, *, mfa_done: bool | None = None, session: Session | None = None) -> bool:
    """구성원이면 참. 그룹이 2단계 인증 필수이면 이 요청의 세션이 인증을 마쳤어야 한다(7.1절 7번)."""
    s = _s(session)
    u, mfa = _who(s, user, mfa_done)
    if u is None or not user_can_login(s, u):
        return False
    return any(g.group_cd == group_cd for g in effective_groups(s, u, mfa))


def group_members(group_cd: str, *, session: Session | None = None) -> list[int]:
    """그룹 구성원의 로그인 가능한 계정 [user_seq]. `GENERAL`은 계정이 있는 재직 내부사원 모두."""
    s = _s(session)
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        return []
    q = (select(SyUser).where(SyUser.emp_seq.is_not(None)) if g.is_auto else
         select(SyUser).join(SyUserGroupMember, SyUserGroupMember.user_seq == SyUser.user_seq)
         .where(SyUserGroupMember.group_seq == g.group_seq))
    out = []
    for u in s.scalars(q.order_by(SyUser.user_seq)):
        if u.user_seq in out or not user_can_login(s, u):
            continue
        if g.is_auto and not emp_is_internal(s.get(OgEmp, u.emp_seq)):
            continue
        out.append(u.user_seq)
    return out


# ================================================================ 화면 권한·기능 권한 (7.1절)


def program_by_id(s: Session, program_id: str) -> SyProgram | None:
    return s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()


def _bits(row) -> tuple[bool, bool, bool, bool, bool]:
    # 그룹웨어에는 금액 권한이 없다. 다섯째 값은 늘 거짓이고 판정 끝에서 참으로 바뀐다(amount_auth_yn=False)
    return (bool(row.can_rw), bool(row.can_read), bool(row.can_excel), bool(row.can_print), False)


def screen_auth(s: Session, user: Principal, program_id: str) -> ScreenAuth:
    """7.1절 화면 권한 판정. 계산은 공용 `merge_screen_auth`에 값을 모아 넘긴다.

    1 세션 확인은 호출 전(`SessionAuth`)에 끝났다. 2 `all_staff` → 3 `is_super` → 4 사용자 예외 → 5·6 그룹 예외/묶음 권한의 OR
    (읽고쓰기가 참이면 읽기도 참) → 7 2단계 인증을 마치지 않은 세션은 관리 그룹의 권한을 뺀다.
    """
    prog = program_by_id(s, program_id)
    u = s.get(SyUser, user.user_seq)
    if u is None or not user_can_login(s, u):
        return ScreenAuth(source="계정 사용 불가")
    if prog is None or not prog.use_yn:
        return ScreenAuth.full("설치 관리자") if u.is_super else ScreenAuth(source="등록되지 않은 화면")
    if prog.all_staff:  # 2
        e = s.get(OgEmp, u.emp_seq) if u.emp_seq else None
        if emp_is_internal(e) and emp_is_active(e):
            return ScreenAuth(True, True, True, True, True, "전 직원")
        return ScreenAuth(source="사원 아님")
    if u.is_super:  # 3
        return ScreenAuth.full("설치 관리자")
    ue = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == prog.program_seq,
                                              SyProgExcept.user_seq == u.user_seq)).first()  # 4
    groups = []
    mfa = bool(user.extra.get("mfa_done", True))
    for g in effective_groups(s, u, mfa):  # 5, 7
        ge = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == prog.program_seq,
                                                  SyProgExcept.group_seq == g.group_seq)).first()
        details = []
        if prog.proc_menu_seq is not None:
            gm = s.get(SyGroupMenuAuth, (g.group_seq, prog.proc_menu_seq))
            if gm is not None:
                details = [_bits(gm)]
        groups.append(GroupAuthInput(g.group_cd, _bits(ge) if ge else None, details))
    return merge_screen_auth(is_admin=False, user_except=_bits(ue) if ue else None, groups=groups,  # 6
                             is_ext=False, ext_access=True, amount_auth_yn=False)


def has_func(user: Who, func_cd: str, *, mfa_done: bool | None = None, session: Session | None = None) -> bool:
    """7.1절 기능 권한. `is_super`이거나, 2단계 인증 조건을 거친 그룹 중 하나에 `sy_group_func_auth` 행이 있으면 참.
    기능의 `use_yn`이 꺼져 있으면 화면 권한만으로 판정하므로 참. 등록되지 않은 기능은 거짓."""
    s = _s(session)
    u, mfa = _who(s, user, mfa_done)
    if u is None or not user_can_login(s, u):
        return False
    if u.is_super:
        return True
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        return False
    if not f.use_yn:
        return True
    gseqs = [g.group_seq for g in effective_groups(s, u, mfa)]
    if not gseqs:
        return False
    return s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq,
                                                   SyGroupFuncAuth.group_seq.in_(gseqs))).first() is not None


# ================================================================ 등급 자격 (7.2절)


def _as_date(at: date | datetime | None) -> date:
    if at is None:
        return clock.today()
    return at.date() if isinstance(at, datetime) else at


def grade_cleared(emp_no: str, sec_grade: Any, at: date | datetime | None = None, *,
                  session: Session | None = None) -> dict:
    """7.2절. `{ok, reason}`. 사원 아님·외부직원·재직 아님·계정 중지 → 거짓, `공개`·`사내`·`대외비`는 참,
    `통제기술`은 `sy_grade_clearance`에 회수되지 않은 유효 행이 있어야 참(`등급 자격 없음`). 캐시하지 않는다."""
    s = _s(session)

    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason}

    e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first() if emp_no else None
    if e is None or e.erp_deleted:
        return no("사원 아님")
    if not emp_is_internal(e):
        return no("외부직원")
    if not emp_is_active(e):
        return no("재직 아님")
    u = s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).first()
    if u is None or not user_can_login(s, u):
        return no("계정 중지")
    grade = _grade_code(sec_grade, s)
    if grade is None or grade_level(grade, session=s) <= 3:
        return {"ok": True, "reason": None}
    day = _as_date(at)
    row = s.scalars(select(SyGradeClearance).where(
        SyGradeClearance.emp_seq == e.emp_seq, SyGradeClearance.sec_grade == grade, SyGradeClearance.revoked_at.is_(None),
        SyGradeClearance.valid_from <= day, SyGradeClearance.valid_to >= day)).first()
    return {"ok": True, "reason": None} if row is not None else no("등급 자격 없음")


# ================================================================ 로그인 돌아가기 (7.3절, 4.4절)


def auth_safe_next(nxt: str | None, *, session: Session | None = None) -> str | None:
    """돌아갈 주소로 써도 되는 경로만 돌려준다. `/`로 시작하고, `//`·`/\\`·`\\`·`#`·제어 문자가 없고, 스킴·호스트가 없고,
    `acct.login_next_prefixes`의 머리 중 하나에 드는 경로만(open redirect 방지). 아니면 None.
    머리 `/me`는 `/me`·`/me/…`·`/me?…`에만 맞는다(`/message`는 아니다). 머리가 `/`로 끝나면 그 아래 모두."""
    if not isinstance(nxt, str) or not nxt or not nxt.startswith("/"):
        return None
    for text in (nxt, unquote(nxt)):
        if text.startswith("//") or text.startswith("/\\") or "\\" in text or "#" in text:
            return None
        if any(ord(c) < 32 or ord(c) == 127 for c in text):
            return None
    u = urlparse(nxt)
    if u.scheme or u.netloc:
        return None
    prefixes = [p.strip() for p in (env("acct.login_next_prefixes", "", session=session) or "").split(",") if p.strip()]
    for p in prefixes:
        if p.endswith("/"):
            if nxt.startswith(p):
                return nxt
        elif nxt == p or (nxt.startswith(p) and nxt[len(p)] in "/?"):
            return nxt
    return None


def auth_login_url(next_path: str | None, *, session: Session | None = None) -> str:
    """`/login?next={URL 인코딩한 경로}`. `auth_safe_next`를 통과하지 못하면 `/login`."""
    safe = auth_safe_next(next_path, session=session)
    return f"/login?next={quote(safe, safe='')}" if safe else "/login"


# ================================================================ 기록 (7.16절)


def account_log(s: Session, work_kind: str, target_seq: int, detail: dict | None = None, *, target_kind: str = "사용자",
                actor_user_seq: int | None = None) -> None:
    """계정 변경 기록(1506 이름). 비밀번호·토큰·키는 `detail`에 넣지 않는다."""
    ctx = ctxmod.current()
    s.add(SyAccountChangeLog(work_at=clock.now(), actor_user_seq=actor_user_seq if actor_user_seq is not None else ctx.user_seq,
                             work_kind=code("1506", work_kind, session=s), target_kind=target_kind, target_seq=target_seq,
                             program_seq=ctx.program_seq, client_ip=ctx.client_ip or "",
                             detail=json.dumps(detail or {}, ensure_ascii=False, default=str)))


def auth_log(s: Session, work_kind: str, auth_set_kind: str, *, group_seq=None, target_user_seq=None, target_emp_seq=None,
             proc_menu_seq=None, program_seq=None, func_seq=None, sec_grade=None, values: tuple | None = None,
             detail: dict | None = None) -> None:
    """권한 변경 기록. `work_kind` 추가·수정·삭제, `auth_set_kind`는 1507 이름. `values`는 변경 후 (읽고쓰기, 읽기, 엑셀, 출력)."""
    ctx = ctxmod.current()
    rw, rd, xl, pr = values if values else (None,) * 4
    s.add(SyAuthChangeLog(work_at=clock.now(), actor_user_seq=ctx.user_seq or 0, work_kind=work_kind,
                          auth_set_kind=code("1507", auth_set_kind, session=s), group_seq=group_seq,
                          target_user_seq=target_user_seq, target_emp_seq=target_emp_seq, proc_menu_seq=proc_menu_seq,
                          program_seq=program_seq, func_seq=func_seq, sec_grade=sec_grade, can_rw=rw, can_read=rd,
                          can_excel=xl, can_print=pr, detail=json.dumps(detail or {}, ensure_ascii=False, default=str),
                          client_ip=ctx.client_ip or ""))


def prog_use_log(s: Session, *, program_seq: int, action: str, user_seq: int, row_count: int = 0,
                 params_summary: str = "") -> None:
    """프로그램 사용 기록(7.16절). `action`은 1511 이름(열기·조회·저장·삭제·엑셀·출력·처리). 개인 정보는 넣지 않는다."""
    ctx = ctxmod.current()
    s.add(SyProgUseLog(used_at=clock.now(), user_seq=user_seq, program_seq=program_seq,
                       action=code("1511", action, session=s), row_count=row_count,
                       params_summary=(params_summary or "")[:500], client_ip=ctx.client_ip or ""))


# 7.3절 4번의 `SY-ACCOUNT-LOCKED` 알림을 부르는 자리. 알림 엔진(nt, `nt_put`)이 생기면 `ACCOUNT_LOCKED_LISTENERS`에 더한다.
ACCOUNT_LOCKED_LISTENERS: list = []


def notify_account_locked(s: Session, u: SyUser) -> None:
    for fn in ACCOUNT_LOCKED_LISTENERS:
        fn(s, u)


def end_user_sessions(s: Session, user_seq: int, kind: str, *, keep_hash: str | None = None) -> int:
    """그 사람의 열린 세션을 모두 끝낸다(7.3절: 세션 끊기·비밀번호 설정·퇴직·휴직·상태 변경). `kind`는 1504 이름.
    로그인 기록의 로그아웃 일시·구분도 채운다. 끝낸 세션 수."""
    now = clock.now()
    cd = code("1504", kind, session=s)
    q = select(SySession.session_hash).where(SySession.user_seq == user_seq, SySession.ended_at.is_(None))
    if keep_hash:
        q = q.where(SySession.session_hash != keep_hash)
    hashes = list(s.scalars(q))
    if hashes:
        s.execute(update(SySession).where(SySession.session_hash.in_(hashes)).values(ended_at=now, end_kind=cd))
        s.execute(update(SyLoginLog).where(SyLoginLog.session_hash.in_(hashes), SyLoginLog.logout_at.is_(None))
                  .values(logout_at=now, logout_kind=cd))
    return len(hashes)


def user_dept(s: Session, e: OgEmp | None) -> tuple[OgDept | None, OgBizUnit | None]:
    dept = s.scalars(select(OgDept).where(OgDept.dept_cd == e.dept_cd)).first() if e and e.dept_cd else None
    bu = s.scalars(select(OgBizUnit).where(OgBizUnit.biz_unit_cd == dept.biz_unit_cd)).first() if dept else None
    return dept, bu


# ================================================================ 공용 화면 라우터에 넘기는 판정


class GwAuthProvider:
    """공용 `ScreenApi`가 부르는 그룹웨어의 권한 판정(`plant_common.screen.auth.AuthProvider`)."""

    def screen_auth(self, s: Session, user: Principal, program_id: str) -> ScreenAuth:
        return screen_auth(s, user, program_id)

    def action_allowed(self, s: Session, user: Principal, action_cd: str) -> bool:
        # 화면 버튼의 `Action(action_cd=…)` = 기능코드(`sy_func.func_cd`, 7.1절 기능 권한)
        return has_func(user, action_cd, session=s)

    def program_seq(self, s: Session, program_id: str) -> int | None:
        p = program_by_id(s, program_id)
        return p.program_seq if p else None

    def on_screen_event(self, s: Session, user: Principal, program_id: str, action: str, row_count: int) -> None:
        seq = ctxmod.current().program_seq or self.program_seq(s, program_id)
        if seq is None:
            return
        prog_use_log(s, program_seq=seq, action=action, user_seq=user.user_seq, row_count=row_count)
