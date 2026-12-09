"""02 조회·입력 화면(02-04~02-08)이 함께 쓰는 칸·도우미.

- 공장 칸과 데이터 권한 도우미는 01 기준정보 화면의 것을 그대로 쓴다(`md/screens/_common.py`): 조회조건의 공장이 읽기 공장이
  아니면 403, 저장하는 행의 공장이 쓰기 공장이 아니면 403(8.3절).
- 등급(8.3절): 목록·출력은 `Scope.grades`(열람 상한 이하)에 든 등급의 작업지시만 보인다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from plant_common.errors import Invalid
from plant_common.screen import F, ScreenContext

from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, plant_names, read_plants, truth, write_plants
from ..query_services import Scope, scope_of

__all__ = [
    "F", "need_read_plant", "need_write_plant", "plant_cond", "plant_names", "read_plants", "write_plants", "truth", "flag",
    "scope", "to_date", "WO_PLANT_HELP", "need_grade",
]

WO_PLANT_HELP = "공장"


def flag(cond: dict, name: str, default: bool = False) -> bool:
    """체크 조회조건. 요청에 없으면 `default`(화면 정의의 기본값과 같게 둔다)."""
    v = cond.get(name)
    if v is None or v == "":
        return default
    return truth(v)


def scope(ctx: ScreenContext) -> Scope:
    return scope_of(ctx.session, ctx.user)


def need_grade(ctx: ScreenContext, w) -> None:
    """8.3절: 등급이 열람 상한보다 높은 작업지시는 조회뿐 아니라 쓰기도 막는다(조회의 `key` 경로와 같은 판정·같은 문구)."""
    if w is None or w.sec_grade not in scope(ctx).grades:
        raise Invalid("없는 작업지시이거나 볼 수 없는 등급입니다. 다시 조회하십시오.")


def to_date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None
