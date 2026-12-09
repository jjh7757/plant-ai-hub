"""로그인한 사람."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Principal:
    user_seq: int
    user_id: str
    user_name: str | None = None
    company_seq: int = 1
    emp_seq: int | None = None
    emp_no: str | None = None
    biz_unit_seq: int | None = None
    dept_seq: int | None = None
    is_admin: bool = False
    is_ext: bool = False  # 외부사원
    group_seqs: tuple[int, ...] = ()
    must_change_password: bool = False
    session_id: str | None = None  # 세션 토큰의 SHA-256
    csrf_token: str | None = None
    extra: dict = field(default_factory=dict)
