"""요청 하나의 실행 문맥(누가, 어느 화면에서, 어느 법인으로).

작성자·수정자 칸, 변경 이력의 작업자·작업프로그램, `company_seq`의 기본값이 여기서 온다.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class RunContext:
    user_seq: int | None = None
    company_seq: int = 1
    program_seq: int | None = None
    program_id: str | None = None
    client_ip: str | None = None
    # 사람 사용자가 아닌 주체: "user" | "if" | "system"
    actor_kind: str = "system"
    actor_label: str | None = None


_ctx: ContextVar[RunContext] = ContextVar("plant_run_context", default=RunContext())


def current() -> RunContext:
    return _ctx.get()


@contextmanager
def use(ctx: RunContext | None = None, **changes):
    """이 블록 안의 문맥을 바꾼다. `use(user_seq=3)`처럼 일부만 바꿀 수 있다."""
    base = ctx if ctx is not None else _ctx.get()
    token = _ctx.set(replace(base, **changes) if changes else base)
    try:
        yield _ctx.get()
    finally:
        _ctx.reset(token)


def set_current(ctx: RunContext):
    """FastAPI 의존성처럼 블록을 쓸 수 없는 곳에서 문맥을 바꾼다. 돌려받은 토큰으로 되돌린다."""
    return _ctx.set(ctx)


def reset(token) -> None:
    _ctx.reset(token)
