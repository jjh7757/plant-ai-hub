"""ex 공통 도우미: 세션, 해시·토큰, 등급·출처 변환, 칸 형식 변환 (그룹웨어 04 7.2·7.3절)."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.db.engine import current_session

# 4501 작성건상태. 이름으로 쓰고 저장은 `code("4501", 이름)`이다.
ST_DOING, ST_SUBMITTED, ST_EXPIRED, ST_CANCELED = "작성중", "상신됨", "만료", "취소"

# 연동 계약 3절·공통 지시 7항: ERP는 등급·출처를 정수로 보낸다(클수록 높다). 그룹웨어 코드 1508·1509의 이름과 짝이다.
GRADE_NAMES = ("공개", "사내", "대외비", "통제기술")
ORIGIN_NAMES = ("자사", "발주처 제공", "라이선서 제공")

# ERP 명세 열의 `type`(영어) → 02 칸형식 2504(한글). 한글이 오면 그대로 받는다(설계서 7.13 견본이 한글이다).
TYPE_MAP = {"text": "글", "int": "숫자", "qty": "숫자", "amount": "금액", "price": "금액", "date": "날짜"}
KOREAN_TYPES = {"글", "긴 글", "숫자", "금액", "날짜"}


def S(session: Session | None) -> Session:
    return session if session is not None else current_session()


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_token() -> str:
    """7.3절: 암호용 난수 32바이트 → base64url 43자."""
    return secrets.token_urlsafe(32)


def same(a: str | None, b: str | None) -> bool:
    """고정 시간 비교(7.3절 "대조")."""
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def iso_kst(dt: datetime | None) -> str | None:
    """ERP `_parse_dt`가 읽는 ISO 문자열(시간대 +09:00). 시각은 모두 한국 표준시라 시간대만 붙인다."""
    return dt.replace(tzinfo=clock.KST).isoformat() if dt else None


def to_dec(v: Any) -> Decimal | None:
    """숫자로 읽는다(숫자 문자열 포함). 읽을 수 없으면 None. 불리언은 숫자가 아니다."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        d = Decimal(str(v))
        return d if d.is_finite() else None
    if isinstance(v, str):
        try:
            d = Decimal(v.strip())
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def _by_level(names: tuple[str, ...], v: Any, major: str, s: Session, what: str) -> str:
    if isinstance(v, bool) or v is None or v == "":
        raise ValueError(f"{what}이(가) 없습니다.")
    text = str(v).strip()
    if text.isdigit() and len(text) < 7:  # 정수 1~N
        n = int(text)
        if not 1 <= n <= len(names):
            raise ValueError(f"{what} {n}은(는) 코드에 없습니다.")
        return code(major, names[n - 1], session=s)
    if text.isdigit() and len(text) == 7:  # 이미 코드값
        if not text.startswith(major):
            raise ValueError(f"{what} 코드가 아닙니다: {text}")
        return text
    if text not in names:
        raise ValueError(f"{what} '{text}'은(는) 코드에 없습니다.")
    return code(major, text, session=s)


def grade_code(v: Any, s: Session) -> str:
    """ERP 등급(정수 1~4 또는 이름) → 1508 코드. 코드에 없으면 ValueError."""
    return _by_level(GRADE_NAMES, v, "1508", s, "등급")


def origin_code(v: Any, s: Session) -> str:
    """ERP 출처(정수 1~3 또는 이름) → 1509 코드. 코드에 없으면 ValueError."""
    return _by_level(ORIGIN_NAMES, v, "1509", s, "출처")


def user_agent_family(ua: str | None) -> str | None:
    """브라우저 종류만 남긴다(전체 User-Agent 문자열은 남기지 않는다, 6.3절)."""
    u = (ua or "").lower()
    if not u:
        return None
    for key, name in (("edg/", "Edge"), ("firefox", "Firefox"), ("chrome", "Chrome"), ("safari", "Safari")):
        if key in u:
            return name
    return "기타"
