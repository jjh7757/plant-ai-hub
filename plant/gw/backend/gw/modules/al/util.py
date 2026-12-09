"""결재선 처리의 공용 도우미 (세션·날짜·코드·표시·수신자). 설계서에 없는 내부 도우미만 둔다."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import NotFound

from ..fm.models import FmForm
from ..og.services import emp_get, emp_label, user_of_emp
from ..sy.services import code, code_name, group_members

LINE_MAJOR, WHO_MAJOR, MISS_MAJOR = "2506", "2507", "2508"
ABS_REASON, ABS_STATUS, ABS_SETKIND = "2509", "2510", "2511"
REG_STATUS, CHECK_KIND, CHECK_STATUS = "2512", "2513", "2514"


def S(session: Session | None) -> Session:
    return session if session is not None else current_session()


def day_of(d: date | datetime | None) -> date:
    if d is None:
        return clock.today()
    return d.date() if isinstance(d, datetime) else d


def C(major: str, name: str, s: Session) -> str:
    return code(major, name, session=s)


def N(cd: str | None, s: Session) -> str | None:
    return code_name(cd, session=s)


def kind_name(v: Any, s: Session) -> str | None:
    """구분 값 → 이름. 이름이든 7자리 코드든 받는다."""
    if v is None:
        return None
    v = str(v)
    return code_name(v, session=s) if len(v) == 7 and v.isdigit() else v


def dec(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v))


def form_of(s: Session, ref: int | str) -> FmForm:
    """양식 행. `form_seq`(int) 또는 `form_cd`(str). 없으면 NotFound."""
    q = select(FmForm).where(FmForm.form_seq == ref) if isinstance(ref, int) else select(FmForm).where(FmForm.form_cd == ref)
    f = s.scalars(q).first()
    if f is None:
        raise NotFound(f"양식이 없습니다: {ref}")
    return f


def uid_of(user: Any) -> int | None:
    """`user_seq`(int) 또는 로그인한 사람(`Principal`) → user_seq."""
    if user is None or isinstance(user, int):
        return user
    return getattr(user, "user_seq", None)


def admin_recipients(s: Session, *, audit: bool = False) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for u in group_members("APPRADMIN", session=s):
        seen.add(u)
        out.append((u, "결재관리자"))
    if audit:
        for u in group_members("AUDIT", session=s):
            if u not in seen:
                seen.add(u)
                out.append((u, "보안감사"))
    return out


def emp_recipient(s: Session, emp_no: str | None, role: str) -> list[tuple[int, str]]:
    uid = user_of_emp(emp_no, session=s) if emp_no else None
    return [(uid, role)] if uid else []


def merge_recipients(*lists: list[tuple[int, str]]) -> list[tuple[int, str]]:
    out, seen = [], set()
    for lst in lists:
        for u, r in lst:
            if u not in seen:
                seen.add(u)
                out.append((u, r))
    return out


def label_of(s: Session, emp_no: str | None, style: str = "full") -> str | None:
    return emp_label(emp_no, style, session=s) if emp_no else None


def period_text(a: date, b: date) -> str:
    return f"{a.isoformat()} ~ {b.isoformat()}"


def won(n: Decimal | int) -> str:
    """금액을 `5천만 원`·`5억 원`·`1억 5천만 원`처럼(전결 구간 표시, 7.4절 `band_label`)."""
    n = int(n)
    eok, rest = divmod(n, 100_000_000)
    man, low = divmod(rest, 10_000)
    parts = []
    if eok:
        parts.append(f"{eok:,}억")
    if man:
        parts.append(f"{man // 1000}천만" if man % 1000 == 0 and man < 10_000 else f"{man:,}만")
    if low:
        parts.append(f"{low:,}")
    return (" ".join(parts) if parts else "0") + " 원"


def emp_dept(s: Session, emp_no: str) -> str | None:
    e = emp_get(emp_no, session=s)
    return e["dept_cd"] if e else None
