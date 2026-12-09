"""번호 채번 (ERP 개요 4.8절, ERP 01 7.5절).

```python
no = next_no("HR_ORDER", order_date)                 # 202612040001
no = next_no("PJT_NO", base_date, d=pjt_type_seq)    # HRS-261204-001 ((D) 단위 = 프로젝트유형)
```

- 구성정의의 `(A)`는 기준일을 `(A)년월일구분` 형식으로 쓴 문자, `(B)`는 일련번호, `(C)(D)(E)`는 단위 코드값의
  이니셜(`sy_code_initial`)이다. 그 밖의 글자는 고정 문자다.
- 일련번호는 (규칙, 줄기, 단위 키)마다 따로 간다. 줄기 = `(B)`만 비운 문자열, 단위 키 = 규칙에 정의한
  (C)(D)(E) 단위의 코드값을 `|`로 이은 것(구성정의에 쓰지 않아도 정의했으면 들어간다).
- 현재값 행을 갱신 잠금으로 읽고 문서 저장과 같은 트랜잭션에서 올린다.
- `자동생성여부`가 꺼진 규칙은 `None`을 돌려준다. 부른 쪽이 사람이 넣은 번호의 중복만 검사한다.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock
from .codes import code_name
from .db.engine import current_session
from .errors import Conflict, Invalid
from .system import cfg

_TOKEN = re.compile(r"\(([A-E])\)")
_FIXED_OK = re.compile(r"^[A-Za-z0-9\-_]*$")

DATE_FORMATS = {
    "YYYYMMDD": "%Y%m%d",
    "YYMMDD": "%y%m%d",
    "YYYYMM": "%Y%m",
    "YYMM": "%y%m",
    "YYYY": "%Y",
    "YY": "%y",
    "없음": "",
}


def validate_pattern(pattern: str, *, defined_units: dict[str, str | None]) -> list[str]:
    """업무별외부키생성정의등록 저장 때의 검사(5.32절). 오류 문구 목록을 돌려준다."""
    errs = []
    tokens = _TOKEN.findall(pattern or "")
    if tokens.count("B") != 1:
        errs.append("구성정의에 (B) 일련번호가 정확히 한 번 있어야 합니다.")
    for t in ("C", "D", "E"):
        if t in tokens and not defined_units.get(t):
            errs.append(f"구성정의에 쓴 ({t})의 단위가 정해지지 않았습니다.")
    fixed = _TOKEN.sub("", pattern or "")
    if not _FIXED_OK.match(fixed):
        errs.append("고정 문자는 영문·숫자·-·_만 쓸 수 있습니다.")
    return errs


def format_date(base: date | datetime, kind_name: str) -> str:
    fmt = DATE_FORMATS.get(kind_name)
    if fmt is None:
        raise Invalid(f"년월일구분 '{kind_name}'을 알 수 없습니다.")
    return base.strftime(fmt) if fmt else ""


def _initial(session: Session, kind_cd: str, ref: int | None, token: str) -> str:
    if ref is None:
        raise Invalid(f"채번 단위 ({token})의 코드값이 없습니다.")
    b = cfg().b("code_initial")
    row = session.scalars(
        select(b.model).where(b.col("kind") == kind_cd).where(b.col("ref_seq") == ref)
    ).first()
    if row is None or not b.get(row, "initial"):
        raise Invalid(f"코드별이니셜등록에 {code_name(kind_cd) or kind_cd}의 이니셜이 없습니다.")
    return b.get(row, "initial")


def render(rule, base_date: date | datetime, units: dict[str, int | None], session: Session) -> tuple[str, str, str]:
    """(줄기, 단위 키, 자리표시 (B)가 남은 문자열)을 만든다."""
    rb = cfg().b("ext_key_rule")
    pattern: str = rb.get(rule, "pattern")
    kind_name = code_name(rb.get(rule, "date_kind")) or "없음"
    defined = {t: rb.get(rule, f"init_{t.lower()}") for t in ("C", "D", "E")}

    def repl(m: re.Match) -> str:
        t = m.group(1)
        if t == "A":
            return format_date(base_date, kind_name)
        if t == "B":
            return "\x00"
        kind_cd = defined.get(t)
        if not kind_cd:
            raise Invalid(f"구성정의의 ({t}) 단위가 정해지지 않았습니다.")
        return _initial(session, kind_cd, units.get(t), t)

    filled = _TOKEN.sub(repl, pattern)
    stem = filled.replace("\x00", "")
    unit_key = "|".join(
        str(units.get(t) if units.get(t) is not None else "") for t in ("C", "D", "E") if defined.get(t)
    )
    # 정의했지만 구성에 쓰지 않은 단위도 단위 키에 들어간다(7.5절 4).
    return stem, unit_key, filled


def next_no(
    rule_cd: str,
    base_date: date | datetime | None = None,
    c: int | None = None,
    d: int | None = None,
    e: int | None = None,
    *,
    session: Session | None = None,
) -> str | None:
    s = session or current_session()
    rb = cfg().b("ext_key_rule")
    sb = cfg().b("ext_key_seq")
    rule = s.scalars(select(rb.model).where(rb.col("rule_cd") == rule_cd)).first()
    if rule is None:
        raise LookupError(f"채번 규칙 '{rule_cd}'이 없습니다.")
    if not rb.get(rule, "auto_yn"):
        return None
    base = base_date or clock.today()
    stem, unit_key, filled = render(rule, base, {"C": c, "D": d, "E": e}, s)
    rule_seq = rb.get(rule, "rule_seq")
    cur = s.scalars(
        select(sb.model)
        .where(sb.col("rule_seq") == rule_seq)
        .where(sb.col("stem") == stem)
        .where(sb.col("unit_key") == unit_key)
        .with_for_update()
    ).first()
    serial = (sb.get(cur, "last_serial") if cur is not None else 0) + 1
    length = int(rb.get(rule, "serial_len") or 4)
    if len(str(serial)) > length:
        raise Conflict(f"채번 규칙 '{rb.get(rule, 'rule_name') or rule_cd}'의 일련번호 {length}자리를 넘었습니다.")
    if cur is None:
        cur = sb.new(rule_seq=rule_seq, stem=stem, unit_key=unit_key, last_serial=serial, updated_at=clock.now())
        s.add(cur)
    else:
        sb.set(cur, "last_serial", serial)
        sb.set(cur, "updated_at", clock.now())
    s.flush()
    return filled.replace("\x00", str(serial).zfill(length))


def preview(rule_cd: str, base_date: date | None = None, units: dict[str, int | None] | None = None, *, session: Session | None = None) -> str:
    """견본번호(5.32절): 현재값을 올리지 않고 다음 번호 모양만 만든다."""
    s = session or current_session()
    rb = cfg().b("ext_key_rule")
    rule = s.scalars(select(rb.model).where(rb.col("rule_cd") == rule_cd)).first()
    if rule is None:
        raise LookupError(rule_cd)
    _, _, filled = render(rule, base_date or clock.today(), units or {}, s)
    return filled.replace("\x00", "1".zfill(int(rb.get(rule, "serial_len") or 4)))
