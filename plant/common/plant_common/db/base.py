"""선언형 Base와 공통 컬럼 믹스인 (ERP 개요 4.3절).

시스템마다 Base를 하나 만든다(`Base = make_base()`). 모델은 믹스인을 상속해 공통 컬럼을 얻는다.

```python
class DaCust(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_cust"
    __change_log__ = True          # sy_data_change_log 자동 기록 (7.8절)
    cust_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
```

`company_seq`, `created_*`, `updated_*`는 저장할 때 실행 문맥(`plant_common.context`)에서 채운다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, MetaData
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from .types import DT

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def make_base() -> type[DeclarativeBase]:
    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=NAMING)

    return Base


class CompanyMixin:
    """법인. 표에 적지 않아도 모든 테이블에 있다(ERP 01 6.0절)."""

    @declared_attr
    def company_seq(cls) -> Mapped[int]:
        return mapped_column(Integer, nullable=False, default=1)


class BizUnitMixin:
    """사업단위. 사업단위에 속하는 테이블에만 둔다."""

    @declared_attr
    def biz_unit_seq(cls) -> Mapped[int | None]:
        return mapped_column(Integer, nullable=True)


class CreatedMixin:
    """쌓기만 하는 기록 테이블: `created_at`만."""

    @declared_attr
    def created_at(cls) -> Mapped[datetime | None]:
        return mapped_column(DT, nullable=True)


class CreatedByMixin(CreatedMixin):
    """구성원·권한 행처럼 만들고 지우기만 하는 테이블: `created_by`, `created_at`."""

    @declared_attr
    def created_by(cls) -> Mapped[int | None]:
        return mapped_column(Integer, nullable=True)


class AuditMixin(CreatedByMixin):
    """기준·업무 테이블: 작성·수정 사용자와 시각(화면의 최종작업자·최종작업일시)."""

    @declared_attr
    def updated_by(cls) -> Mapped[int | None]:
        return mapped_column(Integer, nullable=True)

    @declared_attr
    def updated_at(cls) -> Mapped[datetime | None]:
        return mapped_column(DT, nullable=True)
