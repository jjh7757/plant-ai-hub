"""03 자재(mt) 관리 화면(03-06·03-07·03-08·03-11)이 같이 쓰는 도우미.

- 데이터 권한(03 8.3절): 조회는 읽기 공장만, 처리는 쓰기 공장만. 목록은 등급이 조회자의 열람 상한을 넘는 행을 뺀다(`Scope.grades`).
  합계에는 세고 `보이지 않는 행 n건`은 머리 `hidden_rows`로 알린다.
- 이름 칸: 작업자 이름(`worker_names`), 코드 이름은 화면 틀이 `code` 칸에서 채운다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import ScreenContext

from ...md.models import MdWorker
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, read_plants, truth  # noqa: F401
from ...sy import services as _sy
from ..tag_services import MtReject, to_http


@dataclass
class Scope:
    plants: list[int]
    grades: list[str]  # 열람 상한 이하의 등급 코드
    level: int


def scope_of(ctx: ScreenContext) -> Scope:
    s = ctx.session
    plants = list(_sy.data_scope(ctx.user, "공장", session=s)["read"])
    level = _sy.grade_level(_sy.grade_ceiling(ctx.user, session=s), session=s)
    grades = [c["code"] for c in _sy.code_list("1511", session=s) if c["attr1"] and int(c["attr1"]) <= level]
    return Scope(plants=plants, grades=grades, level=level)


def my_worker(ctx: ScreenContext) -> int | None:
    """관리 화면에서 처리하는 사람의 작업자 키(설치 관리자는 None)."""
    return ctx.user.emp_seq


def worker_names(s: Session, seqs: set[int | None]) -> dict[int, str]:
    ids = {x for x in seqs if x}
    if not ids:
        return {}
    return {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(MdWorker.worker_seq.in_(ids)))}


def like(v: Any) -> str:
    return f"%{str(v).strip()}%"


def run(fn, *a, **kw):
    """`MtReject`를 HTTP 오류로 바꿔 던진다."""
    try:
        return fn(*a, **kw)
    except MtReject as e:
        raise to_http(e) from None


def need_rows(rows: list[dict], key: str, what: str = "행") -> list[int]:
    ids = [int(r[key]) for r in rows if r.get(key) not in (None, "")]
    if not ids:
        raise Invalid(f"{what}을(를) 먼저 고르십시오.")
    return ids


def need_grade(ctx: ScreenContext, sec_grade: str | None, what: str = "이 자료") -> None:
    """대상의 등급이 사용자의 열람 상한을 넘으면 403(03 8.3절: 조회뿐 아니라 처리도 등급을 서버가 건다)."""
    if _sy.grade_level(sec_grade, session=ctx.session) > scope_of(ctx).level:
        raise Forbidden(f"{what}의 등급이 열람 상한을 넘습니다.")


def need_func(ctx: ScreenContext, func_cd: str, what: str) -> None:
    if not _sy.has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한이 없습니다.")
