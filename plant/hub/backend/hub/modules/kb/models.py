"""지식 검색(kb) 테이블 — AI 16 6절.

- `kb_release`: 자료 묶음(kb-pack) 하나가 한 줄. 상태 `대기`(실음) → `적용`(실은 사람과 다른 IT-OPS가 적용, 한 번에 하나) → `지난`.
  옛 ATT&CK 번호 → 새 번호(`redirects.json`)도 판에 함께 둔다.
- `kb_doc`: 카드 한 장이 한 줄. `text`는 모델에 보일 글(1,000자 이하), `index_text`는 찾기에만 쓰는 글이다.
  지난 판의 카드는 그 판을 쓴 조사 기록이 남아 있는 동안 지우지 않는다(지우는 작업은 두지 않았다).
- 뜻 검색의 `kb_vector`, 2단계의 `kb_edge`는 만들지 않았다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Char, DT, Int, NStr, NText, Str

from ...db import Base

ST_PENDING, ST_ACTIVE, ST_PAST = "대기", "적용", "지난"


class KbRelease(Base, CompanyMixin):
    __tablename__ = "kb_release"
    release_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64), unique=True)
    sources: Mapped[str] = mapped_column(NText)  # JSON [{key, name, version, license}]
    redirects: Mapped[str] = mapped_column(NText)  # JSON {옛 번호: 새 번호}
    card_count: Mapped[int] = mapped_column(Int)
    status: Mapped[str] = mapped_column(NStr(10), index=True)
    loaded_by: Mapped[str] = mapped_column(NStr(50))
    loaded_at: Mapped[datetime] = mapped_column(DT)
    applied_by: Mapped[str | None] = mapped_column(NStr(50))
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    past_at: Mapped[datetime | None] = mapped_column(DT)


class KbDoc(Base, CompanyMixin):
    __tablename__ = "kb_doc"
    __table_args__ = (Index("ix_kb_doc_release_doc", "pack_hash", "doc_id", unique=True),)
    kb_doc_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64))  # 판
    doc_id: Mapped[str] = mapped_column(Str(100))  # 번호(T1110, ms-sql/…:03)
    area: Mapped[str] = mapped_column(NStr(10))  # 보안·운영
    title: Mapped[str] = mapped_column(NStr(500))
    text: Mapped[str] = mapped_column(NText)
    index_text: Mapped[str] = mapped_column(NText)
    source: Mapped[str] = mapped_column(Str(40))  # 원본 key(attack·ms-sql…)
    url: Mapped[str | None] = mapped_column(Str(500))
    license: Mapped[str | None] = mapped_column(NStr(100))
