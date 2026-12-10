"""06 데이터북 화면(06-08~06-10)이 함께 쓰는 도우미. 공장 칸·데이터 권한은 01 기준정보 화면의 것(`md/screens/_common.py`, 8.3절)을 그대로 쓴다.

**쓰기 경로(저장·처리 버튼)는 서버가 본다**: ① 기능 권한(`DB.*`) ② 데이터북의 공장이 쓰기 공장 ③ 데이터북 등급이 열람 상한 이하(7.16절). 키로 데이터북을 찾을 때
`doc_book`이 공장·등급을 한꺼번에 본다. 시트 행 키(수록 항목·제출 기록)는 항상 그 데이터북의 것인지 대조한다(`common.item_of_book`·`submit_of_book`).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from plant_common.errors import FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import F, ScreenContext

from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, read_plants
from ...md.screens._doc_common import user_labels
from ...sy.services import code_name, grade_ceiling, grade_level, has_func
from ..models import DbBook, DbSubmit

__all__ = ["F", "plant_cond", "read_plants", "need_read_plant", "need_write_plant", "user_labels", "doc_book", "need_grade", "need_func_ctx", "cond_plant",
           "submit_of_book", "fe", "dt_text"]


def fe(block: str, field: str, msg: str) -> FieldError:
    return FieldError(block, None, field, msg)


def cond_plant(ctx: ScreenContext, cond: dict) -> int:
    p = cond.get("plant_seq")
    if p in (None, ""):
        raise Invalid("공장을 고르십시오.", [fe("cond", "plant_seq", "필수 항목입니다.")])
    need_read_plant(ctx, int(p))
    return int(p)


def need_grade(ctx: ScreenContext, grade: Any, what: str = "이 데이터북") -> None:
    """등급이 사용자의 열람 상한보다 높으면 403(7.16절·8.3절)."""
    s = ctx.session
    if grade_level(grade, session=s) > grade_level(grade_ceiling(ctx.user, session=s), session=s):
        raise Forbidden(f"{what}의 등급이 열람 상한을 넘습니다.")


def need_func_ctx(ctx: ScreenContext, func_cd: str, what: str) -> None:
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def doc_book(ctx: ScreenContext, key: dict | None, *, write: bool, what: str = "처리") -> DbBook:
    """키(`book_seq`)로 데이터북을 찾고 공장(읽기·쓰기)과 등급을 본다."""
    s = ctx.session
    seq = (key or {}).get("book_seq")
    b = s.get(DbBook, int(seq)) if seq not in (None, "") else None
    if b is None:
        raise NotFound("데이터북을 먼저 고르십시오.")
    if write:
        need_write_plant(ctx, b.plant_seq, what)
    else:
        need_read_plant(ctx, b.plant_seq)
    need_grade(ctx, b.sec_grade)
    return b


def submit_of_book(s: Session, book_seq: int, submit_seq: Any) -> DbSubmit:
    """제출 기록 키로 행을 찾을 때 그 데이터북의 것인지 대조한다(아니면 404)."""
    sub = s.get(DbSubmit, int(submit_seq)) if submit_seq not in (None, "") else None
    if sub is None or sub.book_seq != book_seq:
        raise NotFound("제출 기록이 없습니다. 다시 조회하십시오.")
    return sub


def dt_text(v: Any) -> str | None:
    return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "strftime") else (str(v) if v else None)
