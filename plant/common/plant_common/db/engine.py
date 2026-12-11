"""엔진과 세션.

- `Database(url)`: 엔진과 세션 공장. SQLite면 외래 키를 켜고, 메모리 DB는 연결 하나를 같이 쓴다.
- `db.session()`: 블록이 정상으로 끝나면 커밋, 예외면 롤백. 블록 안에서는 `current_session()`이 그 세션을 돌려준다.
- `current_session()`: `code()`, `next_no()`, `enqueue()`처럼 세션을 인자로 받지 않는 공용 기능이 쓰는 지금 세션.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from . import mssql_compat  # noqa: F401  (SQL Server용 IS 비교 보정)

_current: ContextVar[Session | None] = ContextVar("plant_current_session", default=None)


def current_session() -> Session:
    s = _current.get()
    if s is None:
        raise RuntimeError("지금 열린 DB 세션이 없습니다. db.session() 블록이나 화면 API 안에서 부르십시오.")
    return s


def has_current_session() -> bool:
    return _current.get() is not None


@contextmanager
def bind_session(s: Session) -> Iterator[Session]:
    """이미 연 세션을 `current_session()`으로 쓰게 한다(커밋은 하지 않는다)."""
    token = _current.set(s)
    try:
        yield s
    finally:
        _current.reset(token)


class Database:
    def __init__(self, url: str, *, echo: bool = False):
        self.url = url
        # hide_parameters: SQLAlchemy 오류 문구에 SQL 값이 들어가 기록·로그로 새지 않게 한다
        kwargs: dict = {"echo": echo, "future": True, "hide_parameters": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if url in ("sqlite://", "sqlite:///:memory:") or ":memory:" in url:
                kwargs["poolclass"] = StaticPool
        self.engine: Engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=True)
        from .hooks import install_hooks

        install_hooks(self.SessionLocal)

    @property
    def is_sqlite(self) -> bool:
        return self.url.startswith("sqlite")

    def new_session(self) -> Session:
        return self.SessionLocal()

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self.SessionLocal()
        token = _current.set(s)
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise
        finally:
            _current.reset(token)
            s.close()

    def create_all(self, base) -> None:
        base.metadata.create_all(self.engine)

    def drop_all(self, base) -> None:
        base.metadata.drop_all(self.engine)

    def dispose(self) -> None:
        self.engine.dispose()


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()
