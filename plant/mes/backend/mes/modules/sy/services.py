"""01 기본관리(sy)가 다른 문서에 주는 처리 — MES 01 9.5절 중 코드·채번·설정·권한.

02~06은 이 파일을 직접 부르지 않고 `from mes.core import …`로 가져온다(구현 안내 5절).

세션 규약(`mes/core.py` 머리말과 같다): 처리는 DB 세션을 위치 인자로 받지 않는다. 모두 키워드 인자 `session=`을 받고,
없으면 `plant_common.db.current_session()`(화면 API·`db.session()` 블록이 연 세션)을 쓴다. 공용 패키지의 `code()`·
`next_no()`·`env_value()`와 같은 방식이다. 커밋하지 않는다(부른 쪽의 트랜잭션에서 `flush`만).

작업자 인자: 권한 처리의 첫 인자 `worker_seq`에는 작업자 키(int) 대신 로그인한 사람(`Principal`)을 넘겨도 된다.
관리 화면에서는 `ctx.user`를 그대로 넘긴다. 설치 관리자(`mesadmin`, `is_super`)는 작업자가 없으므로 `Principal`로만
모든 권한을 받는다(7.1절 1번).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import codes as _codes
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Conflict, Invalid
from plant_common.screen.auth import GroupAuthInput, ScreenAuth, merge_screen_auth
from plant_common.settings import env_value
from plant_common.web import Principal

from ..md.models import MdPlant, MdWorker
from .models import (
    SyAccountChangeLog, SyAuthChangeLog, SyCode, SyDataAuth, SyExtKeyRule, SyExtKeySeq, SyFunc, SyGroupFuncAuth,
    SyGroupMenuAuth, SyLoginPolicy, SyProgExcept, SyProgram, SyProgUseLog, SyUser, SyUserGroup, SyUserGroupMember,
)

Who = int | Principal | None


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 코드 (7.6절)

GRADE_MAJOR = "1511"


def code(major_cd: str, name: str, *, session: Session | None = None) -> str:
    """대분류와 소분류 이름 → 코드값. 없으면 LookupError(설계서와 seed가 어긋난 것)."""
    return _codes.code(major_cd, name, session=session)


def code_name(code_cd: str | None, *, session: Session | None = None) -> str | None:
    return _codes.code_name(code_cd, session=session)


def code_list(major_cd: str, *, session: Session | None = None) -> list[dict]:
    """사용 중인 소분류를 순서대로. `[{code, name, sort_order, attr1..attr5}]`(추가 열 포함, 7.6절)."""
    s = _s(session)
    q = (select(SyCode).where(SyCode.major_cd == major_cd, SyCode.use_yn == True)  # noqa: E712
         .order_by(SyCode.sort_order, SyCode.code_cd))
    return [{"code": c.code_cd, "name": c.code_name, "sort_order": c.sort_order,
             "attr1": c.attr1, "attr2": c.attr2, "attr3": c.attr3, "attr4": c.attr4, "attr5": c.attr5}
            for c in s.scalars(q)]


def _grade_code(g: Any, session: Session | None = None) -> str | None:
    """등급 값 → 1511 코드. 코드·이름·수준(1~4) 어느 것이든 받는다."""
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
    """등급 → 수준 1~4(1511의 추가 열 `수준`). 비어 있으면 0."""
    cd = _grade_code(code_cd, session)
    if cd is None:
        return 0
    s = _s(session)
    row = s.get(SyCode, cd)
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


def env(key: str, default: str | None = None, *, session: Session | None = None) -> str | None:
    """환경설정 값(글). 없거나 비면 `default`."""
    return env_value(key, default, session=session)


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
    """코드 항목(예 `doc.default_max_grade`) → 코드값 7자리."""
    return env(key, default, session=session)


# ================================================================ 채번 (7.7절)

_TOKEN = re.compile(r"\((A|B|C|P)\)")
_PARENT_OK = re.compile(r"^[A-Za-z0-9\-]{1,40}$")
DATE_FORMATS = {"YYYYMMDD": "%Y%m%d", "YYMMDD": "%y%m%d", "YYYY": "%Y", "없음": ""}


def _render(rule: SyExtKeyRule, base_date: date | datetime | None, parent: str | None, plant_seq: int | None,
            s: Session) -> tuple[str, str, str]:
    """(줄기, 단위 키, `(B)` 자리에 `\\x00`이 남은 문자열). 7.7절 2~5단계."""
    plant: MdPlant | None = None

    def repl(m: re.Match) -> str:
        nonlocal plant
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
        if t == "C":  # 3. 공장 약호
            if plant_seq is None:
                raise Invalid(f"채번 규칙 '{rule.rule_name}'에는 공장이 필요합니다.")
            plant = s.get(MdPlant, plant_seq)
            if plant is None:
                raise Invalid(f"채번 규칙 '{rule.rule_name}': 없는 공장입니다.")
            return plant.plant_abbr
        # 4. (P) 부모 번호
        if parent is None or not str(parent).strip():
            raise Invalid(f"채번 규칙 '{rule.rule_name}'에는 부모 번호({rule.parent_desc or '(P)'})가 필요합니다.")
        p = str(parent).strip()
        if not _PARENT_OK.match(p):
            raise Invalid(f"부모 번호 '{p}'는 영문·숫자·-만 40자 이내여야 합니다.")
        return p

    filled = _TOKEN.sub(repl, rule.pattern)
    unit_key = plant.biz_unit_cd if (plant is not None and "(C)" in rule.pattern) else ""
    return filled.replace("\x00", ""), unit_key, filled


def next_no(rule_cd: str, base_date: date | datetime | None = None, parent: str | None = None,
            plant_seq: int | None = None, *, session: Session | None = None) -> str | None:
    """7.7절. 번호를 하나 낸다. 문서 저장과 같은 트랜잭션에서 커밋된다.

    - 자동생성여부가 꺼진 규칙은 `None`: 부른 쪽이 사람이 넣은 번호의 중복만 검사한다(1단계).
    - `(B)`가 없는 규칙(ITP·데이터북)은 줄기가 번호이고, 이미 낸 번호면 Conflict(409).
    - 자릿수를 넘으면 Conflict.
    - 현재값은 UPDATE로 먼저 올린다. UPDATE가 행에 쓰기 잠금을 걸어 SQL Server와 SQLite 모두에서 두 요청이 같은 번호를
      받지 않는다(SQLAlchemy의 `with_for_update()`는 SQL Server에서 아무 잠금 문구도 만들지 않는다).
    """
    s = _s(session)
    rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).first()
    if rule is None:
        raise LookupError(f"채번 규칙 '{rule_cd}'이 없습니다.")
    if not rule.auto_yn:
        return None
    if base_date is None and "(A)" in rule.pattern:
        base_date = clock.today()
    stem, unit_key, filled = _render(rule, base_date, parent, plant_seq, s)
    key = (SyExtKeySeq.rule_seq == rule.rule_seq, SyExtKeySeq.stem == stem, SyExtKeySeq.unit_key == unit_key)
    has_serial = "(B)" in rule.pattern and int(rule.serial_len or 0) > 0
    now = clock.now()
    if not has_serial:  # 6. (B) 없는 규칙
        if s.scalars(select(SyExtKeySeq).where(*key)).first() is not None:
            raise Conflict(f"번호 {stem}은(는) 이미 있습니다({rule.rule_name}).")
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem=stem, unit_key=unit_key, last_serial=1, updated_at=now))
        s.flush()
        return stem
    s.flush()
    res = s.execute(update(SyExtKeySeq).where(*key)
                    .values(last_serial=SyExtKeySeq.last_serial + 1, updated_at=now)
                    .execution_options(synchronize_session=False))
    if res.rowcount:
        serial = s.scalar(select(SyExtKeySeq.last_serial).where(*key))
    else:
        serial = 1
        _insert_seq(s, rule.rule_seq, stem, unit_key, now)
    length = int(rule.serial_len)
    if len(str(serial)) > length:
        raise Conflict(f"채번 규칙 '{rule.rule_name}'의 일련번호 {length}자리를 넘었습니다.")
    obj = s.get(SyExtKeySeq, (rule.rule_seq, stem, unit_key))
    if obj is not None:
        s.refresh(obj)
    return filled.replace("\x00", str(serial).zfill(length))


def _insert_seq(s: Session, rule_seq: int, stem: str, unit_key: str, now: datetime) -> None:
    row = SyExtKeySeq(rule_seq=rule_seq, stem=stem, unit_key=unit_key, last_serial=1, updated_at=now)
    if s.get_bind().dialect.name == "sqlite":  # SQLite는 쓰기 트랜잭션이 DB 하나를 잠가 동시 삽입이 없다
        s.add(row)
        s.flush()
        return
    try:
        with s.begin_nested():
            s.add(row)
    except IntegrityError:  # 같은 줄기의 첫 번호를 다른 요청이 먼저 넣었다 → 그 행을 올린다
        s.execute(update(SyExtKeySeq).where(SyExtKeySeq.rule_seq == rule_seq, SyExtKeySeq.stem == stem,
                                            SyExtKeySeq.unit_key == unit_key)
                  .values(last_serial=SyExtKeySeq.last_serial + 1, updated_at=now))
        raise Conflict("번호를 동시에 받는 요청이 있었습니다. 다시 저장하십시오.") from None


# ================================================================ 권한 공통

GROUP_SYSADMIN = "SYSADMIN"
GROUP_AUDIT = "AUDIT"


def worker_seq_of(who: Who) -> int | None:
    if isinstance(who, Principal):
        return who.emp_seq
    return who


def is_super(who: Who) -> bool:
    return isinstance(who, Principal) and bool(who.is_admin)


def is_ext_worker(w: MdWorker | None) -> bool:
    """외부직원: ERP 내/외부사원유형(2001) `외부사원`."""
    return bool(w) and code_name(w.emp_kind) == "외부사원"


def effective_groups(worker_seq: int | None, *, session: Session | None = None) -> list[SyUserGroup]:
    """작업자가 속한 그룹. 외부직원이면 `외부직원 허용`이 꺼진 그룹을 뺀다(7.1절 2번)."""
    if worker_seq is None:
        return []
    s = _s(session)
    w = s.get(MdWorker, worker_seq)
    q = (select(SyUserGroup).join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
         .where(SyUserGroupMember.worker_seq == worker_seq).order_by(SyUserGroup.sort_order))
    groups = list(s.scalars(q))
    if is_ext_worker(w):
        groups = [g for g in groups if g.allow_ext]
    return groups


def program_by_id(s: Session, program_id: str) -> SyProgram | None:
    return s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()


def _bits(row) -> tuple[bool, bool, bool, bool, bool]:
    # MES에는 금액 권한이 없다(5.9절). 다섯째 값(금액)은 늘 거짓이고 판정 끝에서 참으로 바뀐다(amount_auth_yn=False).
    return (bool(row.can_rw), bool(row.can_read), bool(row.can_excel), bool(row.can_print), False)


# 프로세스 메뉴가 없어도 로그인한 누구나 쓰는 관리 화면(화면 ID). 새로 더하려면 설계서 7.1절과 12절을 먼저 고친다
OPEN_NO_MENU_SCREENS = frozenset({"01-23"})


def screen_auth(s: Session, user: Principal, program_id: str) -> ScreenAuth:
    """7.1절 화면 권한 판정. 계산은 공용 `merge_screen_auth`에 값을 모아 넘긴다.

    MES의 차이: 구성원이 작업자 단위, 외부직원은 `외부직원 허용` 그룹만, 예외 표가 하나(`sy_prog_except`), 금액 권한 없음.
    """
    prog = program_by_id(s, program_id)
    if prog is None or not prog.use_yn:
        return ScreenAuth.full("설치 관리자") if user.is_admin else ScreenAuth(source="등록되지 않은 화면")
    if user.is_admin:  # 1
        return ScreenAuth.full("설치 관리자")
    wseq = user.emp_seq
    w = s.get(MdWorker, wseq) if wseq else None
    ext = is_ext_worker(w)
    if ext and not prog.ext_access:  # 2
        return ScreenAuth(source="외부접근 불가")
    ue = None
    if wseq is not None:  # 3
        ue = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == prog.program_seq,
                                                  SyProgExcept.worker_seq == wseq)).first()
    if ue is None and prog.proc_menu_seq is None and prog.program_id in OPEN_NO_MENU_SCREENS:
        # 메뉴 밖 관리 화면 중 허용 목록(01-23 알림함)만: 로그인한 사람 누구나 자기 것을 본다(01 12절).
        # 그 밖의 메뉴 없는 화면은 아래 그룹 판정에서 메뉴 권한이 없어 잠긴다
        return ScreenAuth(True, True, False, False, True, "메뉴 밖 화면")
    groups = []
    for g in effective_groups(wseq, session=s):  # 4
        ge = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == prog.program_seq,
                                                  SyProgExcept.group_seq == g.group_seq)).first()
        details = []
        if prog.proc_menu_seq is not None:
            gm = s.get(SyGroupMenuAuth, (g.group_seq, prog.proc_menu_seq))
            if gm is not None:
                details = [_bits(gm)]
        groups.append(GroupAuthInput(g.group_cd, _bits(ge) if ge else None, details))
    return merge_screen_auth(is_admin=False, user_except=_bits(ue) if ue else None, groups=groups,  # 5
                             is_ext=ext, ext_access=bool(prog.ext_access), amount_auth_yn=False)


def has_func(worker_seq: Who, func_cd: str, *, session: Session | None = None) -> bool:
    """7.1절 기능 권한. 설치 관리자이거나, 그룹 제외를 거친 그룹 중 하나에 `sy_group_func_auth` 행이 있으면 참.
    기능의 사용여부가 꺼져 있으면 화면 권한만으로 판정하므로 참. 등록되지 않은 기능은 거짓."""
    if is_super(worker_seq):
        return True
    s = _s(session)
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        return False
    if not f.use_yn:
        return True
    gseqs = [g.group_seq for g in effective_groups(worker_seq_of(worker_seq), session=s)]
    if not gseqs:
        return False
    q = select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq, SyGroupFuncAuth.group_seq.in_(gseqs))
    return s.scalars(q).first() is not None


# ================================================================ 데이터 권한 (7.2절)


def _all_plants(s: Session) -> list[int]:
    return list(s.scalars(select(MdPlant.plant_seq).where(MdPlant.use_yn == True).order_by(MdPlant.plant_seq)))  # noqa: E712


def _kind(name: str, s: Session) -> str:
    return code("1527", name, session=s)


def data_scope(worker_seq: Who, kind: str, *, session: Session | None = None) -> Any:
    """7.2절. `kind`: `공장` → `{"read": [plant_seq], "write": [plant_seq]}`, `등급` → 열람 상한 등급 코드.

    공장: 1 작업자 행이 있으면 그 행들만 → 2 없으면 그룹 행을 합침(공장 NULL = 모든 공장) → 3 둘 다 없으면 작업자의 공장 읽기만.
    설치 관리자는 모든 공장 읽기·쓰기다(01 12절).
    """
    s = _s(session)
    if kind in ("등급", "grade"):
        return grade_ceiling(worker_seq, session=s)
    if kind not in ("공장", "plant"):
        raise ValueError(f"데이터권한종류를 알 수 없습니다: {kind}")
    if is_super(worker_seq):
        allp = _all_plants(s)
        return {"read": allp, "write": list(allp)}
    wseq = worker_seq_of(worker_seq)
    if wseq is None:
        return {"read": [], "write": []}
    pk = _kind("공장", s)
    rows = list(s.scalars(select(SyDataAuth).where(SyDataAuth.auth_kind == pk, SyDataAuth.worker_seq == wseq)))
    if not rows:
        gseqs = [g.group_seq for g in effective_groups(wseq, session=s)]
        if gseqs:
            rows = list(s.scalars(select(SyDataAuth).where(SyDataAuth.auth_kind == pk,
                                                           SyDataAuth.group_seq.in_(gseqs))))
    if not rows:
        w = s.get(MdWorker, wseq)
        return {"read": [w.plant_seq] if w and w.plant_seq else [], "write": []}
    allp = _all_plants(s) if any(r.plant_seq is None for r in rows) else []
    read: set[int] = set()
    write: set[int] = set()
    for r in rows:
        targets = [r.plant_seq] if r.plant_seq is not None else allp
        if r.can_read or r.can_write:
            read.update(targets)
        if r.can_write:
            write.update(targets)
    return {"read": sorted(read), "write": sorted(write)}


def grade_ceiling(worker_seq: Who, *, session: Session | None = None) -> str:
    """7.2절 등급 상한(1511 코드). 1 작업자 행 → 2 그룹 행 중 가장 높은 값 → 3 기본(내부 대외비, 외부 사내)
    → 4 외부직원은 `doc.ext_max_grade`를 넘지 않는다. 설치 관리자는 통제기술(01 12절)."""
    s = _s(session)
    if is_super(worker_seq):
        return code(GRADE_MAJOR, "통제기술", session=s)
    wseq = worker_seq_of(worker_seq)
    w = s.get(MdWorker, wseq) if wseq else None
    ext = is_ext_worker(w)
    ext_max = env_code("doc.ext_max_grade", None, session=s) or code(GRADE_MAJOR, "사내", session=s)
    gk = _kind("등급", s)
    val: str | None = None
    if wseq is not None:
        row = s.scalars(select(SyDataAuth).where(SyDataAuth.auth_kind == gk, SyDataAuth.worker_seq == wseq,
                                                 SyDataAuth.max_grade.is_not(None))).first()
        if row is not None:  # 1
            val = row.max_grade
        else:  # 2
            gseqs = [g.group_seq for g in effective_groups(wseq, session=s)]
            if gseqs:
                for r in s.scalars(select(SyDataAuth).where(SyDataAuth.auth_kind == gk, SyDataAuth.group_seq.in_(gseqs),
                                                            SyDataAuth.max_grade.is_not(None))):
                    val = grade_max(val, r.max_grade, session=s)
    if val is None:  # 3
        val = ext_max if ext else (env_code("doc.default_max_grade", None, session=s)
                                   or code(GRADE_MAJOR, "대외비", session=s))
    if ext and grade_level(val, session=s) > grade_level(ext_max, session=s):  # 4
        val = ext_max
    return val


@dataclass
class DocView:
    """`can_view_doc`의 결과. `print`가 참이어도 관리 화면에서는 그 화면의 출력 권한이 있어야 인쇄한다."""

    result: str  # 허용 · 발췌본 · 거부
    watermark: bool = False
    download: bool = False
    print: bool = False
    reason: str | None = None

    def to_json(self) -> dict:
        return {"result": self.result, "watermark": self.watermark, "download": self.download, "print": self.print,
                "reason": self.reason}


def _name_of(v: Any, major: str, s: Session) -> str | None:
    if v is None:
        return None
    v = str(v)
    if len(v) == 7 and v.isdigit() and v.startswith(major):
        return code_name(v, session=s)
    return v


def can_view_doc(worker_seq: Who, sec_grade: Any, channel: str, doc_kind: str | None = None,
                 extract_grade: Any = None, *, session: Session | None = None) -> DocView:
    """7.2절 문서 열람 판정. 표를 위에서부터 보고 처음 맞는 줄이 결과다.

    `channel`: 1514 `관리화면`·`POP`(코드나 이름). `doc_kind`: 1509 이름이나 코드. 등급은 코드·이름·수준 어느 것이든.
    등급이 비었거나 알 수 없는 코드면 가장 높은 등급(`통제기술`)으로 판정한다.
    """
    s = _s(session)
    ch = _name_of(channel, "1514", s)
    pop = ch == "POP"
    kind = _name_of(doc_kind, "1509", s)
    try:
        lv = grade_level(sec_grade, session=s)
    except (Invalid, LookupError):
        lv = 0
    if lv == 0:  # 등급이 비었거나 알 수 없으면 가장 높은 등급으로 본다(닫는 쪽, 7.2절)
        lv = max((int(c["attr1"]) for c in code_list(GRADE_MAJOR, session=s) if c["attr1"]), default=4)
    if lv == 1:  # 공개
        return DocView("허용", watermark=False, download=not pop, print=not pop)
    ceiling = grade_level(grade_ceiling(worker_seq, session=s), session=s)
    if lv <= ceiling:
        if pop:
            return DocView("허용", watermark=True)
        block = grade_level(env_code("att.block_download_grade", None, session=s) or code(GRADE_MAJOR, "대외비", session=s),
                            session=s)
        if lv < block:
            return DocView("허용", watermark=False, download=True, print=True)
        return DocView("허용", watermark=True)
    if (pop and kind == "작업표준서" and extract_grade not in (None, "")
            and grade_level(extract_grade, session=s) <= ceiling):
        return DocView("발췌본", watermark=True, reason="반장 확인")
    return DocView("거부", reason="열람 등급 초과")


# ================================================================ 계정 (9.5절)


def system_user(kind: str, *, session: Session | None = None) -> int:
    """`SYSTEM`·`SYSTEM-ERP`의 user_seq(배치·수신이 만든 행의 작성자)."""
    s = _s(session)
    if kind not in ("SYSTEM", "SYSTEM-ERP"):
        raise ValueError(f"시스템 계정 종류는 SYSTEM·SYSTEM-ERP입니다: {kind}")
    seq = s.scalar(select(SyUser.user_seq).where(SyUser.user_id == kind))
    if seq is None:
        raise LookupError(f"시스템 계정 {kind}이 없습니다(seed).")
    return seq


def user_can_login(u: SyUser, *, session: Session | None = None) -> bool:
    """로그인 가능한 계정: 삭제 아님, `can_login`, 상태 영구사용 또는 기간 안의 기간사용(7.3절 1·2)."""
    if u is None or u.is_deleted or not u.can_login:
        return False
    return status_blocks_login(u) is None


def status_blocks_login(u: SyUser) -> str | None:
    """7.3절 2번의 사용자상태 부분. 로그인할 수 없으면 로그인결과 이름(`잠김`·`사용불가상태`)."""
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


def user_of_worker(worker_seq: int, *, session: Session | None = None) -> int | None:
    """작업자의 관리 화면 계정(삭제되지 않은 것). 없으면 None."""
    s = _s(session)
    return s.scalar(select(SyUser.user_seq).where(SyUser.worker_seq == worker_seq, SyUser.is_deleted == False)  # noqa: E712
                    .order_by(SyUser.user_seq))


def group_members(group_cd: str, plant_seq: int | None = None, *, session: Session | None = None) -> list[int]:
    """그룹 구성원의 로그인 가능한 계정 [user_seq]. `plant_seq`를 주면 그 공장을 읽을 수 있는 사람만(7.2절)."""
    s = _s(session)
    q = (select(SyUser).join(SyUserGroupMember, SyUserGroupMember.worker_seq == SyUser.worker_seq)
         .join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroup.group_cd == group_cd).order_by(SyUser.user_seq))
    out = []
    for u in s.scalars(q):
        if not user_can_login(u, session=s) or u.user_seq in out:
            continue
        if plant_seq is not None and plant_seq not in data_scope(u.worker_seq, "공장", session=s)["read"]:
            continue
        out.append(u.user_seq)
    return out


# ================================================================ 기록 (7.15절)


def login_policy(s: Session) -> SyLoginPolicy:
    p = s.get(SyLoginPolicy, 1)
    return p if p is not None else SyLoginPolicy(policy_seq=1)  # 모델 기본값 = 5.11절 seed


def account_log(s: Session, work_kind: str, target_kind: str, target_seq: int, detail: dict | None = None, *,
                actor_worker_seq: int | None = None) -> None:
    """계정 변경 기록(1530 이름). 비밀번호·PIN·키는 `detail`에 넣지 않는다."""
    ctx = ctxmod.current()
    s.add(SyAccountChangeLog(work_at=clock.now(), actor_user_seq=ctx.user_seq, actor_worker_seq=actor_worker_seq,
                             work_kind=code("1530", work_kind, session=s), target_kind=target_kind,
                             target_seq=target_seq, program_seq=ctx.program_seq, client_ip=ctx.client_ip or "",
                             detail=json.dumps(detail or {}, ensure_ascii=False, default=str)))


def auth_log(s: Session, work_kind: str, auth_set_kind: str, *, group_seq=None, target_worker_seq=None,
             proc_menu_seq=None, program_seq=None, func_seq=None, values: tuple | None = None,
             detail: dict | None = None) -> None:
    """권한 변경 기록. `work_kind` 추가·수정·삭제, `auth_set_kind`는 1531 이름."""
    ctx = ctxmod.current()
    rw, rd, xl, pr = values if values else (None,) * 4
    s.add(SyAuthChangeLog(work_at=clock.now(), actor_user_seq=ctx.user_seq or 0, work_kind=work_kind,
                          auth_set_kind=code("1531", auth_set_kind, session=s), group_seq=group_seq,
                          target_worker_seq=target_worker_seq, proc_menu_seq=proc_menu_seq, program_seq=program_seq,
                          func_seq=func_seq, can_rw=rw, can_read=rd, can_excel=xl, can_print=pr,
                          detail=json.dumps(detail or {}, ensure_ascii=False, default=str), client_ip=ctx.client_ip or ""))


def prog_use_log(s: Session, *, program_seq: int, action: str, user_seq: int | None = None,
                 worker_seq: int | None = None, term_seq: int | None = None, channel: str = "관리화면",
                 row_count: int = 0, params_summary: str = "") -> None:
    """프로그램 사용 기록(7.15절). `action`은 1529 이름(열기·조회·저장·삭제·엑셀·출력·처리)."""
    ctx = ctxmod.current()
    s.add(SyProgUseLog(used_at=clock.now(), channel=code("1514", channel, session=s), user_seq=user_seq,
                       worker_seq=worker_seq, term_seq=term_seq, program_seq=program_seq,
                       action=code("1529", action, session=s), row_count=row_count,
                       params_summary=(params_summary or "")[:500], client_ip=ctx.client_ip or ""))


# ================================================================ 공용 화면 라우터에 넘기는 판정


class MesAuthProvider:
    """공용 `ScreenApi`가 부르는 MES의 권한 판정(`plant_common.screen.auth.AuthProvider`)."""

    def screen_auth(self, s: Session, user: Principal, program_id: str) -> ScreenAuth:
        return screen_auth(s, user, program_id)

    def action_allowed(self, s: Session, user: Principal, action_cd: str) -> bool:
        # 화면 버튼의 `Action(action_cd=…)` = MES 기능코드(`sy_func.func_cd`, 7.1절 기능 권한)
        return has_func(user, action_cd, session=s)

    def program_seq(self, s: Session, program_id: str) -> int | None:
        p = program_by_id(s, program_id)
        return p.program_seq if p else None

    def on_screen_event(self, s: Session, user: Principal, program_id: str, action: str, row_count: int) -> None:
        seq = ctxmod.current().program_seq or self.program_seq(s, program_id)
        if seq is None:
            return
        prog_use_log(s, program_seq=seq, action=action, user_seq=user.user_seq, worker_seq=user.emp_seq,
                     row_count=row_count)
