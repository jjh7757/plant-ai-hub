"""모델 칸을 짧게 적는 도우미. 설계서 6절의 표 한 줄 = 여기 한 줄.

- `pk(타입, auto=True)` 기본 키. 복합 키의 정수 칸은 `auto=False`(SQLAlchemy가 자동 증가로 오해하지 않게).
- `req(타입, default=…)` NOT NULL, `opt(타입)` NULL. 비트 칸은 `flag(기본값)`.
- 타입은 `plant_common.db.types`의 이름만 쓴다(방언 전용 타입 금지). 설계서의 `tinyint`는 `SmallInt`로 둔다.
"""

from __future__ import annotations

from sqlalchemy import DateTime
from sqlalchemy.dialects import mssql
from sqlalchemy.orm import declared_attr, mapped_column

from plant_common.db.types import Bit, Char, DT

# datetime2(3): 연동 기록의 시작·종료(밀리초, 01 6.9절 `if_log`). 공용 `clock.now_ms()`가 이 정밀도다.
DT3 = DateTime().with_variant(mssql.DATETIME2(3), "mssql")


def pk(type_, *, auto: bool = False):
    return mapped_column(type_, primary_key=True, autoincrement=auto)


def req(type_, *, default=None, unique: bool = False, index: bool = False):
    return mapped_column(type_, nullable=False, default=default, unique=unique, index=index)


def opt(type_, *, default=None):
    return mapped_column(type_, nullable=True, default=default)


def flag(default: bool = False):
    return mapped_column(Bit, nullable=False, default=default)


class ReceivedMixin:
    """수신본 테이블(`og_*`) 공통 칸(01 6.0절): 원천의 변경시각, 마지막 수신 요청ID, ERP가 지운 행."""

    @declared_attr
    def erp_changed_at(cls):
        return mapped_column(DT, nullable=True)

    @declared_attr
    def if_request_id(cls):
        return mapped_column(Char(36), nullable=True)

    @declared_attr
    def erp_deleted(cls):
        return mapped_column(Bit, nullable=False, default=False)
