"""화면 값의 변환 (화면 정의 규격 1.2절 표).

- 받을 때(`parse_value`): JSON 값 → 파이썬 값. 소수는 문자열로 받아 `Decimal`로, 날짜는 `date`로.
- 보낼 때(`to_json_value`): `Decimal` → 문자열, `date` → `YYYY-MM-DD`, `datetime` → `YYYY-MM-DDTHH:MM:SS`.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

from ..codes import code_name, codes_of


def codes_of_major(major: str) -> list[str]:
    return [c["code"] for c in codes_of(major)]
from .model import Field

SCALE = {"qty": 5, "price": 4, "rate": 2}
_YYYYMM = re.compile(r"^\d{4}(0[1-9]|1[0-2])$")


class ValueError_(Exception):
    pass


def parse_value(f: Field, raw: Any) -> Any:
    if f.type_from:
        # 행마다 종류가 다른 칸(규격 2.6절): 값은 늘 문자열. check는 "1"/"0"
        if raw is None:
            return None
        if isinstance(raw, bool):
            return "1" if raw else "0"
        return str(raw)
    if raw is None or (isinstance(raw, str) and raw.strip() == "" and f.type not in ("textarea", "password")):
        return False if f.type == "check" else None
    t = f.type
    try:
        if t in ("text", "textarea", "password"):
            return str(raw)
        if t == "multi":
            items = raw if isinstance(raw, (list, tuple)) else str(raw).split(",")
            items = [str(x).strip() for x in items if str(x).strip()]
            allowed = None
            if f.options:
                allowed = {str(o.value) for o in f.options}
            elif f.major:
                allowed = {c for c in (codes_of_major(f.major))}
            if allowed is not None:
                bad = [x for x in items if x not in allowed]
                if bad:
                    raise ValueError_(f"고를 수 없는 값입니다: {', '.join(bad)}")
            return ",".join(dict.fromkeys(items))
        if t == "select":
            return raw
        if t == "int":
            if isinstance(raw, bool):
                raise ValueError_("정수가 아닙니다.")
            return int(str(raw).replace(",", ""))
        if t in SCALE:
            d = Decimal(str(raw).replace(",", ""))
            if not d.is_finite():
                raise ValueError_("숫자가 아닙니다.")
            if -d.as_tuple().exponent > SCALE[t]:
                raise ValueError_(f"소수 {SCALE[t]}자리까지만 넣을 수 있습니다.")
            return d
        if t == "amount":
            d = Decimal(str(raw).replace(",", ""))
            if d != d.to_integral_value():
                raise ValueError_("원화 금액은 정수입니다.")
            return int(d)
        if t == "date":
            return raw if isinstance(raw, date) else date.fromisoformat(str(raw)[:10])
        if t == "yyyymm":
            s = str(raw).replace("-", "")
            if not _YYYYMM.match(s):
                raise ValueError_("연월은 YYYYMM 형식입니다.")
            return s
        if t == "datetime":
            return raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
        if t == "check":
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("1", "true", "y", "yes")
        if t == "code":
            s = str(raw).strip()
            if len(s) != 7 or not s.isdigit():
                raise ValueError_("코드값이 아닙니다.")
            if f.major and not s.startswith(f.major):
                raise ValueError_("이 항목의 코드가 아닙니다.")
            if code_name(s) is None:
                raise ValueError_("없는 코드입니다.")
            return s
        if t == "help":
            return int(raw)
    except ValueError_:
        raise
    except (ValueError, TypeError, InvalidOperation):
        raise ValueError_("값의 형식이 맞지 않습니다.") from None
    return raw


def to_json_value(v: Any) -> Any:
    if isinstance(v, Decimal):
        s = format(v, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.strftime("%H:%M")
    if isinstance(v, bytes):
        return None
    if isinstance(v, dict):
        return {k: to_json_value(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [to_json_value(x) for x in v]
    return v


def row_to_dict(obj: Any, names: list[str]) -> dict:
    return {n: getattr(obj, n, None) for n in names}
