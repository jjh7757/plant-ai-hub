"""IF-MES-03·04·05·06 수신이 같이 쓰는 본문 읽기 도우미. 본문이 틀리면 422 `invalid_body`(업무 거절이라 MES가 재시도하지 않는다, 연동 계약 6절)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from plant_common.errors import FieldError, Invalid


def seq_mark(s, kind: str, key: str):
    """그 키(`PdMesSeq`)의 마지막 통지 순번 줄, 없으면 `None`."""
    from sqlalchemy import select

    from ..models import PdMesSeq

    return s.scalars(select(PdMesSeq).where(PdMesSeq.seq_kind == kind, PdMesSeq.if_key == key)).first()


def remember_seq(s, kind: str, key: str, seq_no: int, *, canceled: bool) -> None:
    """키별 마지막 통지 순번을 남긴다(더 큰 순번만 덮어쓴다)."""
    from ..models import PdMesSeq

    mark = seq_mark(s, kind, key)
    if mark is None:
        s.add(PdMesSeq(seq_kind=kind, if_key=key, mes_seq_no=seq_no, is_canceled=canceled))
    elif seq_no > (mark.mes_seq_no or 0):
        mark.mes_seq_no, mark.is_canceled = seq_no, canceled
    s.flush()


def bad(key: str, msg: str) -> Invalid:
    return Invalid(f"본문이 올바르지 않습니다. {key}: {msg}", [FieldError(None, None, key, msg)], code="invalid_body")


def body_dict(p: Any) -> dict:
    if not isinstance(p, dict):
        raise Invalid("본문이 JSON 객체가 아닙니다.", code="invalid_body")
    return p


def text(d: dict, key: str, *, required: bool = False, maxlen: int | None = None) -> str | None:
    v = d.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise bad(key, "필수 항목입니다.")
        return None
    v = str(v).strip()
    if maxlen and len(v) > maxlen:
        raise bad(key, f"{maxlen}자를 넘습니다.")
    return v


def integer(d: dict, key: str, *, required: bool = False) -> int | None:
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise bad(key, "필수 항목입니다.")
        return None
    if isinstance(v, bool):
        raise bad(key, "정수가 아닙니다.")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise bad(key, "정수가 아닙니다.") from None


def decimal(d: dict, key: str, *, required: bool = False, default: Decimal | None = None) -> Decimal | None:
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise bad(key, "필수 항목입니다.")
        return default
    if isinstance(v, bool):
        raise bad(key, "숫자가 아닙니다.")
    try:
        out = Decimal(str(v))
    except InvalidOperation:
        raise bad(key, "숫자가 아닙니다.") from None
    if not out.is_finite():
        raise bad(key, "숫자가 아닙니다.")
    return out


def a_date(d: dict, key: str, *, required: bool = False) -> date | None:
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise bad(key, "필수 항목입니다.")
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise bad(key, "날짜(YYYY-MM-DD)가 아닙니다.") from None


def a_datetime(d: dict, key: str) -> datetime | None:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        return datetime.fromisoformat(str(v)).replace(tzinfo=None)
    except ValueError:
        raise bad(key, "일시(YYYY-MM-DDTHH:MM:SS)가 아닙니다.") from None


def flag(d: dict, key: str) -> bool:
    v = d.get(key)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "y")
    return bool(v)
