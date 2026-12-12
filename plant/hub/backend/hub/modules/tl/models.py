"""도구 경로(tl) 테이블 — AI 01 4.1절, 8절."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CompanyMixin
from plant_common.db.types import Bit, Char, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base


class TlTool(Base, CompanyMixin, AuditMixin):
    __tablename__ = "tl_tool"
    tool_cd: Mapped[str] = mapped_column(Str(40), primary_key=True)
    description: Mapped[str] = mapped_column(NStr(300))
    arg_schema: Mapped[str] = mapped_column(NText)  # JSON
    need_delegation: Mapped[bool] = mapped_column(Bit, default=False)
    source: Mapped[str] = mapped_column(NStr(100))  # 부르는 곳
    result_grade: Mapped[str | None] = mapped_column(NStr(20))  # 사내 · 항목마다
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class TlItem(Base, CompanyMixin):
    """자료 보관함(24시간). 원값은 암호화하고, 에이전트에게 준 값(가명 토큰·생략 뒤)을 따로 둔다.
    제외된 항목도 남긴다: 순서 3의 에이전트 글 거르기가 "그 실행에서 제외된 값"과 대조한다(01 4.2절 ⑤)."""

    __tablename__ = "tl_item"
    __table_args__ = (Index("ix_tl_item_scope", "scope"), Index("ix_tl_item_expires", "expires_at"))
    item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    ref: Mapped[str] = mapped_column(Str(24), unique=True)
    scope: Mapped[str] = mapped_column(Str(80))  # 실행·대화 단위: `run:{agent}:{run_id}` · `conv:{번호}`
    agent_cd: Mapped[str] = mapped_column(Str(40))
    tool_cd: Mapped[str] = mapped_column(Str(40))
    source_system: Mapped[str | None] = mapped_column(Str(10))
    section: Mapped[str | None] = mapped_column(Str(40))
    raw_enc: Mapped[str] = mapped_column(NText)  # 원값 JSON(칸 종류별), HUB_ENC_KEY로 암호화
    agent_view: Mapped[str | None] = mapped_column(NText)  # 에이전트에게 준 값(JSON). 제외면 없음
    field_kinds: Mapped[str | None] = mapped_column(NText)
    grade: Mapped[int] = mapped_column(SmallInt)  # 판정에 쓴 등급(모르면 3)
    # 등급을 읽지 못해 3으로 본 항목. 사내 모델 경로에서도 본문을 채우지 않는다(실제로는 통제기술일 수 있다, 04 2절)
    grade_unknown: Mapped[bool] = mapped_column(Bit, default=False)
    origin: Mapped[int] = mapped_column(SmallInt)  # 판정에 쓴 출처(모르면 2)
    route: Mapped[str] = mapped_column(NStr(10))  # 보냄·메타데이터만·제외
    exclude_reason: Mapped[str | None] = mapped_column(NStr(20))  # 발주처 제공·라이선서 제공·통제기술
    suspect: Mapped[bool] = mapped_column(Bit, default=False)
    created_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT)


class TlAlias(Base, CompanyMixin):
    """가명 대응표(01 4.1절). 실행·대화 단위로 같은 사람은 같은 토큰. 수명은 자료 보관함과 같다(24시간)."""

    __tablename__ = "tl_alias"
    __table_args__ = (UniqueConstraint("scope", "kind", "value_hash"), UniqueConstraint("scope", "token"),
                      Index("ix_tl_alias_expires", "expires_at"))
    alias_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(Str(80))
    token: Mapped[str] = mapped_column(Str(10))  # P001 · C001
    kind: Mapped[str] = mapped_column(Char(1))  # P 사람 · C 거래처
    value_hash: Mapped[str] = mapped_column(Char(64))  # 같은 사람 찾기(사번이 있으면 사번 기준)
    value_enc: Mapped[str] = mapped_column(NText)  # 되돌릴 값(사람이면 사번, 아니면 원값). HUB_ENC_KEY
    created_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT)
