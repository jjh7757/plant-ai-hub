"""감사(au) 테이블 — AI 01 6절.

- `au_event`: 해시 사슬. 이 줄 해시 = SHA-256(앞 줄 해시 + 이 줄의 정규 JSON). 순번은 자동 증가가 아니라 쓰는 쪽이
  마지막 줄을 잠그고 +1 한다(빈 번호가 생기지 않아 지운 줄이 드러난다).
- SQL Server에서 런타임 로그인 `hub_app`은 두 표에 UPDATE·DELETE가 DENY다(`hub reset`이 건다, `cli.apply_db_permissions`).
  그래서 앵커를 가져간 사실도 `au_anchor`를 고치지 않고 사건 `앵커수거`로 남긴다.
- 사건·행위자 종류는 코드값이 아니라 이름으로 둔다: 감사 기록은 코드 표가 바뀌어도 그대로 읽혀야 하고, 정규 JSON에 든 값만으로
  검사가 끝나야 하기 때문이다(구현 공통 지시 4.3의 예외, 보고에 적음).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db.types import BigId, Char, DT, DT3, Int, NStr, NText, Str

from ...db import Base


class AuEvent(Base):
    __tablename__ = "au_event"
    __table_args__ = (Index("ix_au_event_at", "at"), Index("ix_au_event_event", "event"))
    seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=False)
    at: Mapped[datetime] = mapped_column(DT3)
    actor_kind: Mapped[str] = mapped_column(NStr(6))  # 사람·에이전트·허브·연동
    actor_id: Mapped[str | None] = mapped_column(Str(50))
    on_behalf: Mapped[str | None] = mapped_column(Str(20))  # 대신한 사번
    agent_cd: Mapped[str | None] = mapped_column(Str(40))
    event: Mapped[str] = mapped_column(NStr(10))
    target: Mapped[str | None] = mapped_column(NStr(200))
    args_hash: Mapped[str | None] = mapped_column(Char(64))  # 인자 요약(SHA-256)
    result: Mapped[str] = mapped_column(NStr(30))
    detail: Mapped[str | None] = mapped_column(NText)  # JSON. 비밀과 원문은 넣지 않는다
    prev_hash: Mapped[str] = mapped_column(Char(64))
    row_hash: Mapped[str] = mapped_column(Char(64))


class AuAnchor(Base):
    """매시 앵커. 백업 서버가 IF-AI-23으로 가져가 허브가 쓸 수 없는 곳에 둔다(01 6.2절)."""

    __tablename__ = "au_anchor"
    anchor_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=False)
    last_event_seq: Mapped[int] = mapped_column(BigId)
    last_hash: Mapped[str] = mapped_column(Char(64))
    event_count: Mapped[int] = mapped_column(BigId)
    anchored_at: Mapped[datetime] = mapped_column(DT)


class AuLlmBody(Base):
    """모델 호출 본문(가림 뒤), 90일. 본체는 순서 3(게이트웨이)이 채운다."""

    __tablename__ = "au_llm_body"
    body_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    event_seq: Mapped[int] = mapped_column(BigId, index=True)
    purpose: Mapped[str | None] = mapped_column(Str(40))
    prompt_enc: Mapped[str | None] = mapped_column(NText)
    response_enc: Mapped[str | None] = mapped_column(NText)
    body_hash: Mapped[str | None] = mapped_column(Char(64))
    created_at: Mapped[datetime] = mapped_column(DT)
