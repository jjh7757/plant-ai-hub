"""환경설정 값 읽기 (ERP `sy_env`, PMS `sy_config` …; 바인딩 `env`의 key·value 칸)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db.engine import current_session, has_current_session
from .system import cfg


def env_value(key: str, default: str | None = None, *, session: Session | None = None) -> str | None:
    c = cfg()
    if not c.has("env"):
        return default
    b = c.b("env")
    own = None
    if session is None:
        if has_current_session():
            session = current_session()
        else:
            own = session = c.database.new_session()
    try:
        row = session.scalars(select(b.model).where(b.col("key") == key)).first()
        if row is None:
            return default
        v = b.get(row, "value")
        return default if v in (None, "") else v
    finally:
        if own is not None:
            own.close()


def env_int(key: str, default: int, *, session: Session | None = None) -> int:
    v = env_value(key, None, session=session)
    try:
        return int(v) if v is not None else default
    except ValueError:
        return default


def env_bool(key: str, default: bool, *, session: Session | None = None) -> bool:
    v = env_value(key, None, session=session)
    if v is None:
        return default
    return v.strip() in ("1", "true", "True", "Y", "y")


def logical_env_int(logical: str, default: int, *, session: Session | None = None) -> int:
    """공용 기능이 쓰는 환경설정(`SystemConfig.env_keys`의 논리 이름)."""
    return env_int(cfg().env_keys.get(logical, logical), default, session=session)


def logical_env_value(logical: str, default: str | None = None, *, session: Session | None = None) -> str | None:
    return env_value(cfg().env_keys.get(logical, logical), default, session=session)
