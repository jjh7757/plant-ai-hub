"""01 기본관리(og)가 02~04에 주는 사람·조직 처리와 IF-GW-01의 행 반영 (그룹웨어 01 7.4~7.7절, 9.1절 "사람·조직").

세션 규약(`gw/core.py` 머리말과 같다): 처리는 DB 세션을 위치 인자로 받지 않는다. 키워드 인자 `session=`을 받고, 없으면
`plant_common.db.current_session()`을 쓴다. 커밋하지 않는다.

## 구성

1. 읽는 처리(9.1절 표): `emp_get`, `user_of_emp`, `emp_of_user`, `emp_label`, `emp_search`, `emp_can_join_line`, `emp_can_draft`,
   `dept_get`, `dept_tree`, `dept_members`, `dept_head`, `dept_chain`, `emp_by_duty`, `og_status_changes`, `@og_listener`.
2. 행 반영(7.5절): `apply_biz_unit`·`apply_dept`·`apply_emp`(+ 묶음 이름으로 고르는 `apply_row`). 수신 처리(`og_receive`)가 행마다 부른다.
   한 행의 결과(`ApplyResult`: 반영·건너뜀·보류·오류와 사유·경고)와 커밋 뒤에 부를 사건(`events`)을 돌려준다.
   사원 행 안에서 7.4절 계정 자동 생성과 7.6절 퇴직·휴직·복직·부서이동·직책변경 처리를 같은 트랜잭션으로 한다.
3. 커밋 뒤: `fire_og_events(events)` — 첫 비밀번호 설정 링크 보내기와 `@og_listener` 처리 호출(02·03이 등록).

## 알림

알림 엔진(nt)이 아직 없다. 알림을 넣을 자리는 모두 `_notify(rule_cd, …)` 한 곳으로 모았다. 지금은 `set_notifier`로 받는 함수가
없으면 아무것도 하지 않는다. 자리 목록은 이 파일에서 `_notify(`를 찾으면 된다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import codes as _codes
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.db import current_session

from ..sy.models import (
    SyCode, SyCodeMajor, SyDataChangeLog, SyGradeClearance, SyPwSetupToken, SyUser, SyUserGroup, SyUserGroupMember,
)
from ..sy.services import (
    account_log, auth_log, code, code_name, emp_is_active, emp_is_internal, end_user_sessions, env, env_bool,
    group_members, grade_cleared, system_user,
)
from .models import OgBizUnit, OgDept, OgEmp

log = logging.getLogger("gw.og")

ADMIN_GROUPS = ("APPRADMIN", "SYSADMIN", "AUDIT")  # 관리 그룹(7.6절 부서이동의 권한검토 대상)
BUNDLE_NAMES = {"biz-units": "사업단위", "depts": "부서", "employees": "사원"}  # 주소의 묶음 -> 1526 소분류 이름
APPLIED, SKIPPED, HELD, FAILED = "반영", "건너뜀", "보류", "오류"
STATUS_LOG = "재직구분변경"  # 데이터 변경 기록의 작업 구분(`og_status_changes`가 읽는다)
EVENT_KINDS = ("퇴직", "휴직", "복직", "부서이동", "직책변경")
# 사원 행의 코드 항목 -> (OgEmp 칸, ERP 대분류). 7.5절 "코드"
CODE_ITEMS = {"grade": ("grade_cd", "2004"), "duty": ("duty_cd", "2005"), "job": ("job_cd", "2006"),
              "work_status": ("work_status", "2003"), "employ_type": ("employ_type", "2002"),
              "emp_kind": ("emp_kind", "2001")}
MAJOR_NAMES = {"2001": "내/외부사원유형", "2002": "고용형태", "2003": "재직구분", "2004": "직급", "2005": "직책", "2006": "직무"}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 알림 자리 (7.4·7.6·7.5절)

_NOTIFIER: Callable[..., Any] | None = None


def set_notifier(fn: Callable[..., Any] | None) -> None:
    """알림 엔진(nt)이 생기면 `nt_put`을 감싼 함수를 걸어 준다. 시험은 이것으로 부르는 자리를 확인한다."""
    global _NOTIFIER
    _NOTIFIER = fn


def _notify(rule_cd: str, *, session: Session, recipients: list[tuple[int, str]] | None = None,
            target: dict | None = None, params: dict | None = None, dedup_key: str | None = None) -> None:
    """알림 한 건을 넣을 자리. `recipients`는 [(user_seq, 수신역할 이름)]. 알림 엔진이 없으면 아무것도 하지 않는다."""
    if _NOTIFIER is not None:
        _NOTIFIER(rule_cd, session=session, recipients=recipients or [], target=target or {}, params=params or {},
                  dedup_key=dedup_key)


def _admins(s: Session, *groups: tuple[str, str]) -> list[tuple[int, str]]:
    """[(그룹코드, 수신역할 이름)] -> [(user_seq, 역할)]. 한 사람이 여러 그룹이면 한 번만."""
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for g, role in groups:
        for u in group_members(g, session=s):
            if u not in seen:
                seen.add(u)
                out.append((u, role))
    return out


# ================================================================ 리스너 (7.6절, 9.1절 `@og_listener`)

_LISTENERS: list[tuple[frozenset[str], Callable[..., Any]]] = []


def og_listener(kinds: str | Iterable[str]):
    """IF-GW-01 수신 커밋 뒤에 `(emp_no, before, after)`로 불릴 처리를 등록한다(02 `al_on_org_change`, 03 `ap_on_org_change`).

    `kinds`는 `퇴직`·`휴직`·`복직`·`부서이동`·`직책변경` 중 하나 또는 여럿. `before`는 바뀌기 전 사원 값(처음 받은 사원은 사건이 없다),
    `after`는 바뀐 뒤 값이고 `after["kind"]`에 사건 종류가 들어 있다. 값은 `{emp_no, work_status(이름), dept_cd, work_dept_cd,
    grade_cd, duty_cd, email}`다.
    """
    ks = frozenset([kinds] if isinstance(kinds, str) else kinds)
    bad = ks - set(EVENT_KINDS)
    if bad:
        raise ValueError(f"사건 종류가 아닙니다: {sorted(bad)}")

    def deco(fn):
        _LISTENERS.append((ks, fn))
        return fn

    return deco


# ================================================================ 조직 읽기 도우미

def _root_name(s: Session) -> str:
    return env("og.root_name", "전사", session=s) or "전사"


def _dept_ended(d: OgDept) -> bool:
    return bool(d.end_date is not None and d.end_date < clock.today())


def _dept_active(d: OgDept) -> bool:
    """종료일이 지나지 않았고 사용 중이며 ERP가 지우지 않은 부서."""
    return not d.erp_deleted and bool(d.use_yn) and not _dept_ended(d)


def _all_depts(s: Session) -> dict[str, OgDept]:
    return {d.dept_cd: d for d in s.scalars(select(OgDept))}


def _sorted_codes(depts: dict[str, OgDept], codes: Iterable[str]) -> list[str]:
    return sorted(codes, key=lambda c: (depts[c].sort_order, c))


def _children(depts: dict[str, OgDept], among: set[str]) -> dict[str | None, list[str]]:
    """`among` 안의 부서를 부모별로. 부모가 `among`에 없으면(상위부서 없음 포함) 맨 위(None)."""
    kids: dict[str | None, list[str]] = {}
    for c in among:
        up = depts[c].up_dept_cd
        kids.setdefault(up if up in among else None, []).append(c)
    for k in kids:
        kids[k] = _sorted_codes(depts, kids[k])
    return kids


def _preorder(depts: dict[str, OgDept], among: set[str]) -> list[tuple[str, int]]:
    """[(부서코드, level)] 트리 순서(형제는 순서, 같으면 부서코드). 맨 위 부서의 level은 1(`전사`가 0)."""
    kids = _children(depts, among)
    out: list[tuple[str, int]] = []
    seen: set[str] = set()

    def walk(parent: str | None, level: int) -> None:
        for c in kids.get(parent, []):
            if c in seen:  # 상위부서가 서로 가리키는 잘못된 자료에서 무한 반복을 막는다
                continue
            seen.add(c)
            out.append((c, level))
            walk(c, level + 1)

    walk(None, 1)
    # 순환에 빠진 부서는 맨 위로 보낸다(잘못된 자료가 있어도 사라지지 않게)
    for c in _sorted_codes(depts, among - seen):
        seen.add(c)
        out.append((c, 1))
    return out


def _dept_order(s: Session) -> dict[str, int]:
    """모든 부서의 트리 순서 번호(사람을 부서 순서로 세울 때)."""
    depts = _all_depts(s)
    return {c: i for i, (c, _lv) in enumerate(_preorder(depts, set(depts)))}


def _shown_depts(depts: dict[str, OgDept]) -> set[str]:
    """조직도에 보이는 부서(7.7절 "트리"): 종료·삭제·사용 안 함·`조직도에서 숨김`이 아니고, 상위부서가 있으면 그 상위부서도 보이는 부서.
    숨기거나 종료한 부서 아래의 부서는 함께 빠진다(상위부서 코드가 아예 없는 부서만 맨 위로 올라온다)."""
    cand = {c for c, d in depts.items() if _dept_active(d) and not d.gw_hide_yn}
    memo: dict[str, bool] = {}

    def ok(c: str, trail: frozenset[str] = frozenset()) -> bool:
        if c in memo:
            return memo[c]
        if c not in cand or c in trail:
            return False
        up = depts[c].up_dept_cd
        r = True if (up is None or up not in depts) else ok(up, trail | {c})
        memo[c] = r
        return r

    return {c for c in cand if ok(c)}


def _descendants(depts: dict[str, OgDept], dept_cd: str, *, among: set[str] | None = None) -> set[str]:
    """자기와 아래 부서 전부. `among`을 주면 그 안의 부서만 따라 내려간다."""
    kids: dict[str, list[str]] = {}
    for c, d in depts.items():
        if d.up_dept_cd and (among is None or c in among):
            kids.setdefault(d.up_dept_cd, []).append(c)
    out = {dept_cd}
    stack = [dept_cd]
    while stack:
        for k in kids.get(stack.pop(), []):
            if k not in out:
                out.add(k)
                stack.append(k)
    return out


def _duty_rank(e: OgEmp) -> int:
    """직책이 높은 사람이 큰 수(2005 소분류 순서의 역순, 7.7절 "검색"). 직책이 없으면 0."""
    return int(e.duty_cd[4:]) if e.duty_cd and e.duty_cd[4:].isdigit() else 0


def _emp_sorter(order: dict[str, int]):
    def key(e: OgEmp):
        return (order.get(e.dept_cd or e.work_dept_cd or "", 1_000_000), -_duty_rank(e), e.emp_name, e.emp_no)

    return key


def _emp(s: Session, emp_no: str | None) -> OgEmp | None:
    return s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first() if emp_no else None


def _dept(s: Session, dept_cd: str | None) -> OgDept | None:
    return s.scalars(select(OgDept).where(OgDept.dept_cd == dept_cd)).first() if dept_cd else None


def _cv(cd: str | None) -> dict | None:
    return {"cd": cd, "name": code_name(cd)} if cd else None


def _user_of(s: Session, e: OgEmp) -> SyUser | None:
    return s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).first()


def is_external(e: OgEmp) -> bool:
    return code_name(e.emp_kind) == "외부사원"


def is_visible(e: OgEmp, s: Session | None = None) -> bool:
    """조직도·검색에 보이는 사람(7.7절): 재직·휴직 사원과 (`og.show_external`이 켜져 있으면) 외부직원. 퇴직·ERP가 지운 사원은 아니다."""
    if e.erp_deleted or code_name(e.work_status) not in ("재직", "휴직"):
        return False
    if is_external(e):
        return env_bool("og.show_external", True, session=s)
    return True


# ================================================================ 9.1절 "사람·조직": 사람

def emp_get(emp_no: str, *, session: Session | None = None) -> dict | None:
    """사원 한 사람. 퇴직자도 돌려준다(03이 결재선 칸에 그때의 부서·직급·직책을 남긴다). 사원이 없으면 None.

    `{emp_no, name, name_en, email, office_tel, dept_cd, dept_name, work_dept_cd, grade(cd, name), duty(cd, name), job(cd, name),
    work_status, employ_type, is_external, ext_company_name, user_seq, account_status}` + 더한 칸 `work_dept_name`, `emp_kind`,
    `erp_deleted`. `work_status`·`employ_type`·`emp_kind`·`account_status`는 이름 문자열이다.
    """
    s = _s(session)
    e = _emp(s, emp_no)
    return _emp_dict(s, e) if e is not None else None


def _emp_dict(s: Session, e: OgEmp) -> dict:
    d, w, u = _dept(s, e.dept_cd), _dept(s, e.work_dept_cd), _user_of(s, e)
    return {"emp_no": e.emp_no, "name": e.emp_name, "name_en": e.emp_name_en, "email": e.email, "office_tel": e.office_tel,
            "dept_cd": e.dept_cd, "dept_name": d.dept_name if d else None, "work_dept_cd": e.work_dept_cd,
            "work_dept_name": w.dept_name if w else None, "grade": _cv(e.grade_cd), "duty": _cv(e.duty_cd),
            "job": _cv(e.job_cd), "work_status": code_name(e.work_status), "employ_type": code_name(e.employ_type),
            "emp_kind": code_name(e.emp_kind), "is_external": is_external(e), "ext_company_name": e.ext_company_name,
            "user_seq": u.user_seq if u else None, "account_status": code_name(u.user_status) if u else None,
            "erp_deleted": bool(e.erp_deleted)}


def user_of_emp(emp_no: str, *, session: Session | None = None) -> int | None:
    """사번 -> user_seq. 계정이 없으면 None."""
    s = _s(session)
    e = _emp(s, emp_no)
    u = _user_of(s, e) if e is not None else None
    return u.user_seq if u else None


def emp_of_user(user_seq: int, *, session: Session | None = None) -> str | None:
    """user_seq -> 사번. 시스템 계정은 None."""
    s = _s(session)
    return s.scalar(select(OgEmp.emp_no).join(SyUser, SyUser.emp_seq == OgEmp.emp_seq).where(SyUser.user_seq == user_seq))


def emp_label(emp_no: str, style: str = "short", *, session: Session | None = None) -> str:
    """표시 이름(7.7절). `short` = `김도윤 대리`, `full` = `김도윤 대리(팀원)`, `dept` = `김도윤 대리 / PM팀`.
    직급이 없으면(외부직원) 이름만. 사원이 없으면 받은 사번을 그대로 돌려준다(설계서가 비운 부분)."""
    if style not in ("short", "full", "dept"):
        raise ValueError(f"style은 short·full·dept입니다: {style}")
    s = _s(session)
    e = _emp(s, emp_no)
    if e is None:
        return emp_no
    return _label(s, e, style)


def _label(s: Session, e: OgEmp, style: str) -> str:
    grade = code_name(e.grade_cd)
    base = f"{e.emp_name} {grade}" if grade else e.emp_name
    if style == "full":
        duty = code_name(e.duty_cd)
        return f"{base}({duty})" if grade and duty else base
    if style == "dept":
        d = _dept(s, e.dept_cd) or _dept(s, e.work_dept_cd)
        return f"{base} / {d.dept_name}" if d else base
    return base


def _account_state(s: Session, e: OgEmp, at: date | datetime | None) -> str | None:
    """결재선·기안에 넣을 수 있는 계정인가. 안 되면 reason(`계정 없음`·`계정 중지`), 되면 None.
    `기간사용`은 `at`(없으면 오늘)이 사용 기간 안이어야 한다(8.4절 "계약 기간 안")."""
    u = _user_of(s, e)
    if u is None:
        return "계정 없음"
    if not u.can_login:
        return "계정 중지"
    st = code_name(u.user_status)
    if st == "영구사용":
        return None
    if st == "기간사용":
        day = at.date() if isinstance(at, datetime) else (at or clock.today())
        if (u.use_from and day < u.use_from) or (u.use_to and day > u.use_to):
            return "계정 중지"
        return None
    return "계정 중지"


def emp_can_join_line(emp_no: str, at: date | datetime | None = None, sec_grade: Any = None, *,
                      session: Session | None = None) -> dict:
    """결재선·수신·열람에 넣을 수 있나(7.7절). `{ok, reason}`, reason: `외부직원`·`재직 아님`·`계정 없음`·`계정 중지`·`등급 자격 없음`
    (사원이 없으면 `사원 아님`, 7.2절과 같다). `sec_grade`가 있으면 `grade_cleared`까지 본다."""
    s = _s(session)
    r = _can_draft(s, emp_no, at)
    if not r["ok"] or sec_grade in (None, ""):
        return r
    g = grade_cleared(emp_no, sec_grade, at, session=s)
    return {"ok": True, "reason": None} if g["ok"] else {"ok": False, "reason": g["reason"]}


def emp_can_draft(emp_no: str, at: date | datetime | None = None, *, session: Session | None = None) -> dict:
    """기안할 수 있나(7.7절). `emp_can_join_line`과 같되 등급은 보지 않는다. 04가 IF-GW-02에서 422의 근거로 쓴다."""
    return _can_draft(_s(session), emp_no, at)


def _can_draft(s: Session, emp_no: str, at: date | datetime | None) -> dict:
    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason}

    e = _emp(s, emp_no)
    if e is None or e.erp_deleted:
        return no("사원 아님")
    if not emp_is_internal(e):
        return no("외부직원")
    if not emp_is_active(e):
        return no("재직 아님")
    reason = _account_state(s, e, at)
    return no(reason) if reason else {"ok": True, "reason": None}


def emp_search(keyword: str, dept_cd: str | None = None, include_sub: bool = True, for_line: bool = False, limit: int = 50,
               *, session: Session | None = None) -> list[dict]:
    """사원 검색(7.7절). 이름·영문성명·부서명은 글자가 들어 있으면, 사번·이메일은 앞부분이 같으면 찾는다(두 글자 이상, 아니면 빈 목록).
    `for_line`이면 `emp_can_join_line`이 참인 사람만. 결과는 부서 순서 -> 직책이 높은 순 -> 이름 순, 각 항목은 `emp_get` 모양."""
    s = _s(session)
    return [_emp_dict(s, e) for e in _search(s, keyword, dept_cd, include_sub, for_line, limit)]


def _search(s: Session, keyword: str, dept_cd: str | None, include_sub: bool, for_line: bool, limit: int) -> list[OgEmp]:
    kw = (keyword or "").strip()
    if len(kw) < 2:
        return []
    dept_names = select(OgDept.dept_cd).where(OgDept.dept_name.contains(kw, autoescape=True))
    q = select(OgEmp).where(
        OgEmp.erp_deleted == False,  # noqa: E712
        or_(OgEmp.emp_name.contains(kw, autoescape=True), OgEmp.emp_name_en.contains(kw, autoescape=True),
            OgEmp.emp_no.startswith(kw, autoescape=True), OgEmp.email.startswith(kw, autoescape=True),
            OgEmp.dept_cd.in_(dept_names), OgEmp.work_dept_cd.in_(dept_names)))
    scope: set[str] | None = None
    if dept_cd:
        depts = _all_depts(s)
        scope = _descendants(depts, dept_cd) if include_sub else {dept_cd}
        q = q.where(or_(OgEmp.dept_cd.in_(scope), OgEmp.work_dept_cd.in_(scope)))
    order = _dept_order(s)
    rows = sorted((e for e in s.scalars(q) if is_visible(e, s)), key=_emp_sorter(order))
    if for_line:
        rows = [e for e in rows if emp_can_join_line(e.emp_no, session=s)["ok"]]
    return rows[:max(0, limit)]


# ================================================================ 9.1절 "사람·조직": 부서

def _head_of(s: Session, d: OgDept, *, warn: bool = False) -> str | None:
    """부서장 사번. 그 사원이 없거나 재직이 아니면 None(7.7절 "부서장")."""
    if not d.head_emp_no:
        return None
    h = _emp(s, d.head_emp_no)
    if h is None or not emp_is_active(h):
        if warn:
            log.warning("부서장이 없거나 재직이 아닙니다: 부서 %s, 부서장 %s", d.dept_cd, d.head_emp_no)
        return None
    return h.emp_no


def dept_get(dept_cd: str, *, session: Session | None = None) -> dict | None:
    """`{dept_cd, dept_name, up_dept_cd, biz_unit_cd, head_emp_no, sort_order, active, path}`. `path`는 `전사`부터 이 부서까지의 이름 목록.
    `head_emp_no`는 재직 중인 부서장만(아니면 None). 부서가 없으면 None."""
    s = _s(session)
    d = _dept(s, dept_cd)
    if d is None:
        return None
    depts = _all_depts(s)
    path: list[str] = []
    cur, seen = d, set()
    while cur is not None and cur.dept_cd not in seen:
        seen.add(cur.dept_cd)
        path.append(cur.dept_name)
        cur = depts.get(cur.up_dept_cd) if cur.up_dept_cd else None
    return {"dept_cd": d.dept_cd, "dept_name": d.dept_name, "up_dept_cd": d.up_dept_cd, "biz_unit_cd": d.biz_unit_cd,
            "head_emp_no": _head_of(s, d), "sort_order": d.sort_order, "active": _dept_active(d),
            "path": [_root_name(s)] + path[::-1]}


def dept_tree(biz_unit_cd: str | None = None, with_counts: bool = True, *, session: Session | None = None) -> list[dict]:
    """조직도 트리(7.7절). `[{dept_cd, dept_name, up_dept_cd, level, sort_order, member_count}]`를 트리 순서(위에서 아래로)로.
    종료일이 지난 부서·ERP가 지운 부서·`조직도에서 숨김` 부서(와 그 아래 부서)는 뺀다. `biz_unit_cd`를 주면 그 사업단위의 부서만
    (부모가 다른 사업단위면 맨 위로 올린다). `member_count`는 그 부서를 소속으로 가진 재직 내부사원 수(아래 부서는 세지 않는다)."""
    s = _s(session)
    depts = _all_depts(s)
    shown = _shown_depts(depts)
    if biz_unit_cd:
        shown = {c for c in shown if depts[c].biz_unit_cd == biz_unit_cd}
    counts = _own_counts(s) if with_counts else {}
    return [{"dept_cd": c, "dept_name": depts[c].dept_name, "up_dept_cd": depts[c].up_dept_cd, "level": lv,
             "sort_order": depts[c].sort_order, "member_count": counts.get(c, 0) if with_counts else None}
            for c, lv in _preorder(depts, shown)]


def _own_counts(s: Session) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in s.scalars(select(OgEmp).where(OgEmp.dept_cd.is_not(None), OgEmp.erp_deleted == False)):  # noqa: E712
        if emp_is_active(e) and emp_is_internal(e):
            out[e.dept_cd] = out.get(e.dept_cd, 0) + 1
    return out


def dept_members(dept_cd: str, include_sub: bool = False, include_work: bool = False, *,
                 session: Session | None = None) -> list[str]:
    """그 부서 소속 재직 내부사원의 사번(부서 순서·직책이 높은 순·이름 순). `include_sub`는 아래 부서까지(숨긴 부서 포함),
    `include_work`는 근무부서가 그 부서인 사람도(외부직원은 어느 쪽이든 넣지 않는다 — 수신·열람에 넣을 수 없으므로)."""
    s = _s(session)
    scope = _descendants(_all_depts(s), dept_cd) if include_sub else {dept_cd}
    cond = OgEmp.dept_cd.in_(scope)
    if include_work:
        cond = or_(cond, OgEmp.work_dept_cd.in_(scope))
    rows = [e for e in s.scalars(select(OgEmp).where(cond, OgEmp.erp_deleted == False))  # noqa: E712
            if emp_is_active(e) and emp_is_internal(e)]
    return [e.emp_no for e in sorted(rows, key=_emp_sorter(_dept_order(s)))]


def dept_head(dept_cd: str, *, session: Session | None = None) -> str | None:
    """부서장 사번. 부서장이 비었거나 사원이 없거나 재직이 아니면 None이고 경고를 남긴다(7.7절)."""
    s = _s(session)
    d = _dept(s, dept_cd)
    return _head_of(s, d, warn=True) if d is not None else None


def dept_chain(dept_cd: str, *, session: Session | None = None) -> list[dict]:
    """자기 부서부터 맨 위 부서까지 `[{dept_cd, dept_name, head_emp_no, level}]`. `level`은 맨 위 부서가 1(`dept_tree`와 같다).
    종료·숨긴 부서도 따라 올라간다(결재는 소속 부서를 따르므로 어느 부서든 받는다, 7.7절)."""
    s = _s(session)
    depts = _all_depts(s)
    chain: list[OgDept] = []
    cur = depts.get(dept_cd)
    while cur is not None and cur not in chain:
        chain.append(cur)
        cur = depts.get(cur.up_dept_cd) if cur.up_dept_cd else None
    n = len(chain)
    return [{"dept_cd": d.dept_cd, "dept_name": d.dept_name, "head_emp_no": _head_of(s, d), "level": n - i}
            for i, d in enumerate(chain)]


def emp_by_duty(dept_cd: str | None, duty: str, up: bool = False, *, session: Session | None = None) -> list[str]:
    """그 부서 소속 재직 내부사원 중 직책이 `duty`(이름 또는 2005 코드)인 사람의 사번. `up`이면 찾을 때까지 상위 부서로 올라간다.
    `dept_cd`가 None이면 전사. 직책 이름이 2005에 없으면 빈 목록."""
    s = _s(session)
    duty_cd = duty if (len(duty) == 7 and duty.isdigit()) else _duty_code(duty)
    if duty_cd is None:
        return []
    q = select(OgEmp).where(OgEmp.duty_cd == duty_cd, OgEmp.erp_deleted == False)  # noqa: E712
    order = _dept_order(s)

    def pick(rows: Iterable[OgEmp]) -> list[str]:
        return [e.emp_no for e in sorted((e for e in rows if emp_is_active(e) and emp_is_internal(e)), key=_emp_sorter(order))]

    if dept_cd is None:
        return pick(s.scalars(q))
    for step in dept_chain(dept_cd, session=s):
        found = pick(s.scalars(q.where(OgEmp.dept_cd == step["dept_cd"])))
        if found or not up:
            return found
    return []


def _duty_code(name: str) -> str | None:
    try:
        return code("2005", name)
    except LookupError:
        return None


# ================================================================ 9.1절: 놓친 퇴직·휴직 읽기

def og_status_changes(since: datetime | date, *, session: Session | None = None) -> list[dict]:
    """`since` 이후 재직구분이 바뀐 사원 `[{emp_no, from_status, to_status, changed_at}]`(오래된 것부터). 03 `AP.DAILY`가 알림을 놓친 건을 찾는다.
    사원 수신본에는 바뀌기 전 값을 둘 칸이 없어서 반영 때 데이터 변경 기록(`og_emp`, `재직구분변경`)에 남기고 거기서 읽는다."""
    s = _s(session)
    if not isinstance(since, datetime):
        since = datetime.combine(since, datetime.min.time())
    q = (select(SyDataChangeLog).where(SyDataChangeLog.table_name == "og_emp", SyDataChangeLog.work_kind == STATUS_LOG,
                                       SyDataChangeLog.created_at >= since).order_by(SyDataChangeLog.log_seq))
    out = []
    for r in s.scalars(q):
        frm, to = (json.loads(r.changes or "{}").get("work_status") or [None, None])
        out.append({"emp_no": r.row_key, "from_status": frm, "to_status": to, "changed_at": r.created_at})
    return out


# ================================================================ IF-GW-01 행 반영 (7.4~7.6절)

@dataclass
class ApplyResult:
    """행 하나를 반영한 결과. `status`는 반영·건너뜀·보류·오류. 수신 처리(`og_receive`)가 묶음의 응답 건수를 세고, 보류 행은 `reason`으로
    `hold_inbound`를 부르며, 반영한 행은 `release_reason`으로 `release_hold`를 부른다(커밋 뒤)."""

    bundle: str  # 사업단위·부서·사원
    key: str | None
    status: str
    reason: str | None = None
    warnings: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)  # 커밋 뒤 `fire_og_events`에 넘긴다
    created: bool = False  # 새 행
    account_created: bool = False  # 사원: 계정을 새로 만들었다

    @property
    def release_reason(self) -> str | None:
        """반영한 행이 풀어 줄 보류 사유(`기준정보 대기 {묶음} {키}`, 7.5절)."""
        return f"기준정보 대기 {self.bundle} {self.key}" if self.status == APPLIED and self.key else None


class _Bad(Exception):
    """형식이 틀린 행. `apply_*`가 받아 `오류` 결과로 바꾼다."""


def _txt(row: dict, key: str, *, maxlen: int, required: bool = False, label: str | None = None) -> str | None:
    v = row.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise _Bad(f"{label or key}이(가) 없습니다.")
        return None
    if not isinstance(v, (str, int)):
        raise _Bad(f"{label or key} 형식이 틀립니다.")
    v = str(v).strip()
    if len(v) > maxlen:
        raise _Bad(f"{label or key}이(가) {maxlen}자를 넘습니다.")
    return v


def _when(v: Any, label: str, *, required: bool = False) -> datetime | None:
    if v in (None, ""):
        if required:
            raise _Bad(f"{label}이(가) 없습니다.")
        return None
    try:
        t = v if isinstance(v, datetime) else datetime.fromisoformat(str(v)) if not isinstance(v, date) else datetime.combine(v, datetime.min.time())
    except ValueError:
        raise _Bad(f"{label} 형식이 틀립니다: {v}") from None
    return t.astimezone(clock.KST).replace(tzinfo=None) if t.tzinfo else t


def _day(v: Any, label: str, *, required: bool = False) -> date | None:
    if v in (None, ""):
        if required:
            raise _Bad(f"{label}이(가) 없습니다.")
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise _Bad(f"{label} 형식이 틀립니다: {v}") from None


def _flag(v: Any, default: bool = True) -> bool:
    return default if v is None else bool(v)


def _req_id(request_id: str | None) -> str | None:
    rid = str(request_id) if request_id else None
    if rid is not None and len(rid) > 36:
        raise _Bad("요청ID가 36자를 넘습니다.")
    return rid


def _prelude(bundle: str, key_name: str, key_label: str, row: dict, request_id: str | None, maxlen: int):
    """행 공통 검사. (키, changed_at, deleted)."""
    if not isinstance(row, dict):
        raise _Bad("행이 객체가 아닙니다.")
    key = _txt(row, key_name, maxlen=maxlen, required=True, label=key_label)
    changed = _when(row.get("changed_at"), "changed_at", required=True)
    _req_id(request_id)
    return key, changed, bool(row.get("deleted"))


def _stale(stored: datetime | None, changed: datetime) -> bool:
    """7.5절 "순서": 행의 `changed_at` ≤ 저장된 `erp_changed_at`이면 건너뛴다."""
    return stored is not None and changed <= stored


def apply_row(bundle: str, row: dict, request_id: str | None, *, session: Session | None = None) -> ApplyResult:
    """묶음 이름(`biz-units`·`depts`·`employees` 또는 `사업단위`·`부서`·`사원`)으로 고른 `apply_*`."""
    name = BUNDLE_NAMES.get(bundle, bundle)
    fn = {"사업단위": apply_biz_unit, "부서": apply_dept, "사원": apply_emp}.get(name)
    if fn is None:
        raise ValueError(f"조직 묶음이 아닙니다: {bundle}")
    return fn(row, request_id, session=session)


def _fail(bundle: str, key: str | None, why: str) -> ApplyResult:
    return ApplyResult(bundle, key, FAILED, why)


def apply_biz_unit(row: dict, request_id: str | None, *, session: Session | None = None) -> ApplyResult:
    """사업단위 한 행(7.5절). 입력 키: `biz_unit_cd`, `biz_unit_name`, `use_yn`, `changed_at`, `deleted`(ERP 본문 그대로)."""
    s = _s(session)
    key = row.get("biz_unit_cd") if isinstance(row, dict) else None
    try:
        key, changed, deleted = _prelude("사업단위", "biz_unit_cd", "사업단위코드", row, request_id, 10)
        name = None if deleted else _txt(row, "biz_unit_name", maxlen=50, required=True, label="사업단위명")
    except _Bad as e:
        return _fail("사업단위", str(key) if key else None, str(e))
    cur = s.scalars(select(OgBizUnit).where(OgBizUnit.biz_unit_cd == key)).first()
    if deleted:
        return _apply_delete("사업단위", key, cur, changed, request_id, s)
    if cur is not None and _stale(cur.erp_changed_at, changed):
        return ApplyResult("사업단위", key, SKIPPED, "순서가 지난 행(changed_at)")
    created = cur is None
    if created:
        cur = OgBizUnit(biz_unit_cd=key)
        s.add(cur)
    cur.biz_unit_name = name
    cur.use_yn = _flag(row.get("use_yn"))
    _stamp(cur, changed, request_id)
    s.flush()
    return ApplyResult("사업단위", key, APPLIED, created=created)


def _stamp(obj, changed: datetime, request_id: str | None) -> None:
    obj.erp_changed_at = changed
    obj.if_request_id = request_id
    obj.erp_deleted = False


def _apply_delete(bundle: str, key: str, cur, changed: datetime, request_id: str | None, s: Session) -> ApplyResult:
    """7.5절 "삭제": 지우지 않고 `erp_deleted`를 켠다. 없는 행이면 건너뛴다."""
    if cur is None:
        return ApplyResult(bundle, key, SKIPPED, "없는 행의 삭제")
    if _stale(cur.erp_changed_at, changed):
        return ApplyResult(bundle, key, SKIPPED, "순서가 지난 행(changed_at)")
    cur.erp_deleted = True
    cur.erp_changed_at = changed
    cur.if_request_id = request_id
    s.flush()
    return ApplyResult(bundle, key, APPLIED)


def apply_dept(row: dict, request_id: str | None, *, session: Session | None = None) -> ApplyResult:
    """부서 한 행(7.5절). 입력 키: `dept_cd`, `dept_name`, `up_dept_cd`, `biz_unit_cd`, `sort_order`, `head_emp_no`, `begin_date`
    (설계서 9.4절은 시작일이라 `start_date`도 받는다), `end_date`, `use_yn`, `changed_at`, `deleted`. 사업단위가 없으면 보류."""
    s = _s(session)
    key = row.get("dept_cd") if isinstance(row, dict) else None
    try:
        key, changed, deleted = _prelude("부서", "dept_cd", "부서코드", row, request_id, 10)
        if not deleted:
            name = _txt(row, "dept_name", maxlen=50, required=True, label="부서명")
            up = _txt(row, "up_dept_cd", maxlen=10, label="상위부서코드")
            bu = _txt(row, "biz_unit_cd", maxlen=10, required=True, label="사업단위코드")
            head = _txt(row, "head_emp_no", maxlen=20, label="부서장 사원번호")
            begin = _day(row.get("begin_date") if row.get("begin_date") not in (None, "") else row.get("start_date"),
                         "시작일", required=True)
            end = _day(row.get("end_date"), "종료일")
            order = int(row.get("sort_order") or 0)
    except (_Bad, ValueError, TypeError) as e:
        return _fail("부서", str(key) if key else None, str(e))
    cur = _dept(s, key)
    if deleted:
        return _apply_delete("부서", key, cur, changed, request_id, s)
    if cur is not None and _stale(cur.erp_changed_at, changed):
        return ApplyResult("부서", key, SKIPPED, "순서가 지난 행(changed_at)")
    if s.scalars(select(OgBizUnit.biz_unit_seq).where(OgBizUnit.biz_unit_cd == bu)).first() is None:
        return ApplyResult("부서", key, HELD, f"기준정보 대기 사업단위 {bu}")
    created = cur is None
    if created:
        cur = OgDept(dept_cd=key, gw_hide_yn=False)  # 그룹웨어 칸은 처음 받을 때만 0, 이후 덮어쓰지 않는다
        s.add(cur)
    cur.dept_name, cur.up_dept_cd, cur.biz_unit_cd, cur.head_emp_no = name, up, bu, head
    cur.start_date, cur.end_date, cur.sort_order, cur.use_yn = begin, end, order, _flag(row.get("use_yn"))
    _stamp(cur, changed, request_id)
    s.flush()
    res = ApplyResult("부서", key, APPLIED, created=created)
    if up and _dept(s, up) is None:
        res.warnings.append(f"상위부서 없음 {key} → {up}(전사 바로 아래에 보입니다)")
    if head and _emp(s, head) is None:
        res.warnings.append(f"부서장 사원 없음 {key} → {head}")
    if not _dept_active(cur):
        n = _active_members_of(s, key)
        if n:
            res.warnings.append(f"종료된 부서 {key}에 재직 사원 {n}명이 남아 있습니다")
    return res


def _active_members_of(s: Session, dept_cd: str) -> int:
    rows = s.scalars(select(OgEmp).where(or_(OgEmp.dept_cd == dept_cd, OgEmp.work_dept_cd == dept_cd), OgEmp.erp_deleted == False))  # noqa: E712
    return sum(1 for e in rows if emp_is_active(e))


# ---------------------------------------------------------------- 사원

def _ensure_code(s: Session, item: Any, expect_major: str, label: str, changed: datetime, request_id: str | None,
                 *, required: bool = False) -> str | None:
    """사원 행의 코드 항목 `{code, name}` -> `sy_code`의 ERP 행(없으면 만들고, 이름이 다르면 고친다, 7.5절 "코드")."""
    if item in (None, "", {}):
        if required:
            raise _Bad(f"{label}이(가) 없습니다.")
        return None
    cd, name = (item.get("code"), item.get("name")) if isinstance(item, dict) else (item, None)
    cd = str(cd).strip() if cd is not None else ""
    if len(cd) != 7 or not cd.isdigit():
        raise _Bad(f"{label}의 코드 형식이 틀립니다: {cd or '(빈 값)'}")
    major = cd[:4]
    if major != expect_major:
        raise _Bad(f"{label}의 코드가 대분류 {expect_major}가 아닙니다: {cd}")
    name = str(name).strip() if name else None
    m = s.get(SyCodeMajor, major)
    if m is not None and m.code_owner != "ERP":
        raise _Bad(f"{label}의 대분류 {major}는 그룹웨어 대분류와 겹칩니다.")
    if m is None:
        s.add(SyCodeMajor(major_cd=major, major_name=MAJOR_NAMES.get(major, f"ERP {major}"), code_owner="ERP", owner_doc="01",
                          is_fixed=False, sort_order=int(major), erp_changed_at=changed))
    row = s.get(SyCode, cd)
    if row is None:
        if not name:
            raise _Bad(f"{label} {cd}의 이름이 없습니다.")
        s.add(SyCode(code_cd=cd, major_cd=major, code_name=name, sort_order=int(cd[4:]), use_yn=True, erp_changed_at=changed,
                     if_request_id=request_id))
        s.flush()
        _codes.invalidate()
    elif name and row.code_name != name:
        row.code_name, row.erp_changed_at, row.if_request_id = name, changed, request_id
        s.flush()
        _codes.invalidate()
    return cd


def _snap(e: OgEmp) -> dict:
    return {"emp_no": e.emp_no, "work_status": code_name(e.work_status), "dept_cd": e.dept_cd, "work_dept_cd": e.work_dept_cd,
            "grade_cd": e.grade_cd, "duty_cd": e.duty_cd, "email": e.email}


def apply_emp(row: dict, request_id: str | None, *, session: Session | None = None) -> ApplyResult:
    """사원(외부직원 포함) 한 행(7.5절). 입력 키는 ERP `hr/org_sync.py`의 IF-GW-01 사원 행 그대로:
    `emp_no`, `emp_name`, `emp_name_en`, `email`, `office_tel`, `dept_cd`, `work_dept_cd`, `grade`·`duty`·`job`·`work_status`·
    `employ_type`·`emp_kind`(각 `{code, name}`), `join_date`, `retire_date`, `cust_name`(소속업체명. 설계서 9.4절 이름이 없어
    `ext_company_name`도 받는다), `changed_at`, `deleted`.

    같은 트랜잭션에서 하는 일: 순서 거르기 -> 부모(부서) 찾기 -> 코드 저장 -> 사원 저장 -> 계정 자동 생성(7.4절) -> 퇴직·휴직·복직·
    부서이동 처리(7.6절). 커밋 뒤에 할 일은 `result.events`를 `fire_og_events`에 넘긴다."""
    s = _s(session)
    key = row.get("emp_no") if isinstance(row, dict) else None
    try:
        key, changed, deleted = _prelude("사원", "emp_no", "사원번호", row, request_id, 20)
        if not deleted:
            v = _parse_emp(row)
    except _Bad as e:
        return _fail("사원", str(key) if key else None, str(e))
    cur = _emp(s, key)
    if deleted:
        if cur is None:
            return ApplyResult("사원", key, SKIPPED, "없는 행의 삭제")
        if _stale(cur.erp_changed_at, changed):
            return ApplyResult("사원", key, SKIPPED, "순서가 지난 행(changed_at)")
        before = _snap(cur)
        cur.erp_deleted, cur.erp_changed_at, cur.if_request_id = True, changed, request_id
        s.flush()
        res = ApplyResult("사원", key, APPLIED)
        if not before["work_status"] == "퇴직":  # 이미 퇴직으로 막은 계정이면 다시 하지 않는다(멱등)
            _retire_account(s, cur, res, "ERP 삭제")
            res.events.append(_event("퇴직", before, _snap(cur)))
        return res
    if cur is not None and _stale(cur.erp_changed_at, changed):
        return ApplyResult("사원", key, SKIPPED, "순서가 지난 행(changed_at)")
    parent = v["dept_cd"] or v["work_dept_cd"]
    if parent and _dept(s, parent) is None:  # 7.5절 묶음별 처리: 부서(부서코드, 비어 있으면 근무부서코드)
        return ApplyResult("사원", key, HELD, f"기준정보 대기 부서 {parent}")
    try:
        codes_ = {attr: _ensure_code(s, row.get(item), major, item, changed, request_id,
                                     required=item in ("work_status", "employ_type", "emp_kind"))
                  for item, (attr, major) in CODE_ITEMS.items()}
    except _Bad as e:
        return _fail("사원", key, str(e))
    created = cur is None
    before = None if created else _snap(cur)
    if created:
        cur = OgEmp(emp_no=key)
        s.add(cur)
    old_status = cur.work_status
    cur.emp_name, cur.emp_name_en, cur.email, cur.office_tel = v["emp_name"], v["emp_name_en"], v["email"], v["office_tel"]
    cur.dept_cd, cur.work_dept_cd = v["dept_cd"], v["work_dept_cd"]
    for attr, cd in codes_.items():
        setattr(cur, attr, cd)
    cur.join_date, cur.retire_date, cur.ext_company_name = v["join_date"], v["retire_date"], v["ext_company_name"]
    if created or old_status != cur.work_status:
        cur.status_changed_at = clock.now() if not created else None
    _stamp(cur, changed, request_id)
    s.flush()
    res = ApplyResult("사원", key, APPLIED, created=created)
    after = _snap(cur)
    if before and before["email"] and before["email"] != cur.email:
        res.warnings.append(f"이메일이 바뀌었습니다 {key}(2단계 인증 주소가 바뀝니다)")
    _account_after_save(s, cur, before, after, res)
    return res


def _parse_emp(row: dict) -> dict:
    v = {"emp_name": _txt(row, "emp_name", maxlen=50, required=True, label="성명"),
         "emp_name_en": _txt(row, "emp_name_en", maxlen=100, label="영문성명"),
         "email": _txt(row, "email", maxlen=100, label="이메일"),
         "office_tel": _txt(row, "office_tel", maxlen=30, label="사내전화"),
         "dept_cd": _txt(row, "dept_cd", maxlen=10, label="부서코드"),
         "work_dept_cd": _txt(row, "work_dept_cd", maxlen=10, label="근무부서코드"),
         "join_date": _day(row.get("join_date"), "입사일"), "retire_date": _day(row.get("retire_date"), "퇴사일")}
    v["ext_company_name"] = (_txt(row, "cust_name", maxlen=100, label="소속업체명")
                             or _txt(row, "ext_company_name", maxlen=100, label="소속업체명"))
    return v


def _event(kind: str, before: dict | None, after: dict) -> dict:
    return {"kind": kind, "emp_no": after["emp_no"], "before": before, "after": {**after, "kind": kind}}


def _erp_ctx(s: Session):
    """계정·권한 기록의 작업자를 `SYSTEM-ERP`로 한다(7.4·7.6절)."""
    return ctxmod.use(user_seq=system_user("SYSTEM-ERP", session=s), actor_kind="if", actor_label="연동:erp-to-gw")


def _account_after_save(s: Session, e: OgEmp, before: dict | None, after: dict, res: ApplyResult) -> None:
    """7.4절 자동 생성 + 7.6절 바뀐 것 처리. 사원 행을 저장한 같은 트랜잭션."""
    st_b = before["work_status"] if before else None
    st_a = after["work_status"]
    with _erp_ctx(s):
        u = _user_of(s, e)
        if u is None:
            _auto_create_account(s, e, res)
        if before is not None and st_b != st_a:
            log_change("og_emp", e.emp_no, STATUS_LOG, {"work_status": [st_b, st_a]}, session=s)
            u = _user_of(s, e)
            if st_a == "퇴직":
                _retire_account(s, e, res, "퇴직")
                res.events.append(_event("퇴직", before, after))
            elif st_a == "휴직":
                if u is not None:
                    _stop_account(s, u, "휴직")
                    _invalidate_setup_links(s, u)
                res.events.append(_event("휴직", before, after))
            elif st_a == "재직" and st_b == "휴직":
                if u is not None:
                    _resume_account(s, u, res)
                res.events.append(_event("복직", before, after))
            elif st_a == "재직":  # 퇴직 -> 재직: 퇴직 처리는 되돌릴 수 없다(4.3절)
                res.warnings.append(f"퇴직자가 재직으로 돌아왔습니다 {e.emp_no}(계정은 되돌리지 않습니다. 01-07에서 처리하십시오)")
        if before is not None and st_a == "재직":
            if before["dept_cd"] != after["dept_cd"]:
                _mark_auth_review(s, e, before, after)
                res.events.append(_event("부서이동", before, after))
            if before["duty_cd"] != after["duty_cd"]:
                res.events.append(_event("직책변경", before, after))


def _auto_create_account(s: Session, e: OgEmp, res: ApplyResult) -> None:
    """7.4절 "자동 생성"."""
    if not (env_bool("acct.auto_create", True, session=s) and emp_is_internal(e) and code_name(e.work_status) == "재직"):
        return
    if s.scalars(select(SyUser).where(SyUser.user_id == e.emp_no)).first() is not None:
        res.warnings.append(f"사용자ID 겹침 {e.emp_no}")
        return
    term = code_name(e.employ_type) == "기간제"
    if term and e.retire_date is None:
        res.warnings.append(f"기간제 사원의 퇴사일이 없어 사용종료일을 비웁니다 {e.emp_no}")
    u = SyUser(user_id=e.emp_no, emp_seq=e.emp_seq, user_status=code("1501", "기간사용" if term else "영구사용", session=s),
               pw_type=code("1502", "미설정", session=s), fail_count=0, created_kind="자동", is_super=False, is_system=False,
               can_login=True, use_to=e.retire_date if term else None)
    s.add(u)
    s.flush()
    res.account_created = True
    account_log(s, "생성", u.user_seq, {"user_id": u.user_id, "status": code_name(u.user_status), "created_kind": "자동"},
                actor_user_seq=system_user("SYSTEM-ERP", session=s))
    if e.email:  # 커밋 뒤 설정 링크(첫설정). `fire_og_events`가 보낸다
        res.events.append({"kind": "계정생성", "emp_no": e.emp_no, "user_seq": u.user_seq, "before": None,
                           "after": {"emp_no": e.emp_no, "email": e.email}})
    else:
        _notify("SY-ACCOUNT-NOMAIL", session=s, recipients=_admins(s, ("SYSADMIN", "시스템관리자")),
                target={"ref_table": "sy_user", "ref_seq": u.user_seq, "sec_grade": None},
                params={"emp_no": e.emp_no, "emp_name": e.emp_name}, dedup_key=f"{u.user_seq}")


def _stop_account(s: Session, u: SyUser, why: str) -> None:
    """계정 영구중지. 앞 상태를 `prev_status`에(이미 영구중지면 앞 상태를 덮어쓰지 않는다). 세션을 모두 끝낸다."""
    cur = code_name(u.user_status)
    if cur != "영구중지":
        u.prev_status = u.user_status
        u.user_status = code("1501", "영구중지", session=s)
        account_log(s, "상태변경", u.user_seq, {"status": [cur, "영구중지"], "why": why},
                    actor_user_seq=system_user("SYSTEM-ERP", session=s))
    end_user_sessions(s, u.user_seq, "퇴직·휴직")
    s.flush()


def _invalidate_setup_links(s: Session, u: SyUser) -> int:
    """쓰지 않은 설정 링크를 무효로 만든다(만료 시각을 지난 때로)."""
    now = clock.now()
    n = 0
    for t in s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == u.user_seq, SyPwSetupToken.used_at.is_(None),
                                                    SyPwSetupToken.expires_at > now)):
        t.expires_at = now - timedelta(seconds=1)
        n += 1
    return n


def _retire_account(s: Session, e: OgEmp, res: ApplyResult, why: str) -> None:
    """7.6절 "-> 퇴직": 계정 영구중지, 세션 종료, 설정 링크 무효, 모든 그룹에서 빼기, 등급 자격 회수."""
    u = _user_of(s, e)
    if u is None:
        return
    with _erp_ctx(s):
        _stop_account(s, u, why)
        _invalidate_setup_links(s, u)
        erp = system_user("SYSTEM-ERP", session=s)
        for m in list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq))):
            g = s.get(SyUserGroup, m.group_seq)
            auth_log(s, "삭제", "그룹구성원", group_seq=m.group_seq, target_user_seq=u.user_seq, target_emp_seq=e.emp_seq,
                     detail={"group_cd": g.group_cd if g else None, "why": why})
            s.delete(m)
        now = clock.now()
        for c in list(s.scalars(select(SyGradeClearance).where(SyGradeClearance.emp_seq == e.emp_seq,
                                                              SyGradeClearance.revoked_at.is_(None)))):
            c.revoked_at, c.revoked_by, c.revoke_reason = now, erp, f"{why}로 회수"
            auth_log(s, "삭제", "등급자격", target_emp_seq=e.emp_seq, sec_grade=c.sec_grade, detail={"why": why})
        if u.auth_review_yn:
            u.auth_review_yn = False
        s.flush()


def _resume_account(s: Session, u: SyUser, res: ApplyResult) -> None:
    """7.6절 "휴직 -> 재직": 계정을 `prev_status`로 되돌린다."""
    if code_name(u.user_status) != "영구중지":
        return
    if u.prev_status is None:
        res.warnings.append(f"복직한 사원의 계정 앞 상태가 없어 그대로 둡니다 {u.user_id}(01-07에서 처리하십시오)")
        return
    before = code_name(u.user_status)
    u.user_status, u.prev_status = u.prev_status, None
    account_log(s, "상태변경", u.user_seq, {"status": [before, code_name(u.user_status)], "why": "복직"},
                actor_user_seq=system_user("SYSTEM-ERP", session=s))
    s.flush()


def _mark_auth_review(s: Session, e: OgEmp, before: dict, after: dict) -> None:
    """7.6절 "부서가 바뀜": 관리 그룹 구성원이면 권한검토 표시와 알림. 그룹을 자동으로 바꾸지 않는다."""
    u = _user_of(s, e)
    if u is None:
        return
    in_admin = s.scalars(select(SyUserGroupMember).join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
                         .where(SyUserGroupMember.user_seq == u.user_seq, SyUserGroup.group_cd.in_(ADMIN_GROUPS))).first()
    if in_admin is None:
        return

    def nm(cd):
        d = _dept(s, cd)
        return d.dept_name if d else (cd or "없음")

    u.auth_review_yn = True
    u.auth_review_reason = f"부서이동 {nm(before['dept_cd'])} → {nm(after['dept_cd'])} {clock.today().isoformat()}"
    s.flush()
    _notify("SY-AUTH-REVIEW", session=s, recipients=_admins(s, ("SYSADMIN", "시스템관리자"), ("AUDIT", "보안감사")),
            target={"ref_table": "sy_user", "ref_seq": u.user_seq, "sec_grade": None},
            params={"emp_no": e.emp_no, "emp_name": e.emp_name, "reason": u.auth_review_reason},
            dedup_key=f"{u.user_seq}:{clock.today().isoformat()}")


# ================================================================ 커밋 뒤 (7.4·7.6절, 4.2절 ⑧)

def fire_og_events(events: Iterable[dict], *, session: Session | None = None) -> dict:
    """수신 커밋 **뒤에** 부른다. 새 트랜잭션(세션)에서 부르고, 거기서 쓴 행은 부른 쪽이 커밋한다.

    - `계정생성`: 이메일이 있는 새 계정에 첫 비밀번호 설정 링크(`첫설정`)를 메일로 보낸다(7.4절).
    - `퇴직`·`휴직`: 결재선에 걸린 진행 문서 알림(`SY-LEAVER-LINES`) 자리(03 `ap_open_lines_of`가 아직 없다).
    - 그 밖과 위 둘: 사건 종류에 맞게 등록된 `@og_listener`를 `(emp_no, before, after)`로 부른다. 처리 하나가 실패해도 나머지는 부르고
      실패는 돌려주는 `errors`에 담는다(수신은 이미 커밋됐다).

    반환 `{listeners, setup_links, errors}`."""
    s = _s(session)
    out = {"listeners": 0, "setup_links": 0, "errors": []}
    for ev in events:
        kind = ev["kind"]
        try:
            if kind == "계정생성":
                out["setup_links"] += _send_first_link(s, ev)
                continue
            if kind in ("퇴직", "휴직"):
                _notify("SY-LEAVER-LINES", session=s, recipients=_admins(s, ("APPRADMIN", "결재관리자")),
                        target={"ref_table": "og_emp", "ref_seq": None, "sec_grade": None},
                        params={"emp_no": ev["emp_no"], "kind": kind}, dedup_key=f"{ev['emp_no']}:{kind}")
        except Exception as exc:  # 한 사건의 실패가 다른 사건을 막지 않는다
            log.exception("조직 사건 처리 실패 %s %s", kind, ev.get("emp_no"))
            out["errors"].append(f"{kind} {ev.get('emp_no')}: {exc}")
        for kinds, fn in list(_LISTENERS):
            if kind not in kinds:
                continue
            try:
                fn(ev["emp_no"], ev["before"], ev["after"])
                out["listeners"] += 1
            except Exception as exc:
                log.exception("@og_listener 실패 %s %s", getattr(fn, "__name__", fn), ev.get("emp_no"))
                out["errors"].append(f"{getattr(fn, '__name__', fn)} {kind} {ev.get('emp_no')}: {exc}")
    return out


def _send_first_link(s: Session, ev: dict) -> int:
    from ..sy.login import send_setup_link  # 지연 import: 로그인 모듈이 무거워 순환을 피한다

    u = s.get(SyUser, ev["user_seq"])
    to = ev["after"].get("email")
    if u is None or not to or code_name(u.user_status) == "영구중지" or code_name(u.pw_type) != "미설정":
        return 0
    # `SY-ACCOUNT-NEW`(설정 링크 메일): `send_setup_link`가 알림 엔진의 `send_secret_mail`로 바로 보내고 `nt_mail`에는 링크를 가려 남긴다(7.4절)
    send_setup_link(s, u, to, purpose="첫설정", request_ip="")
    return 1
