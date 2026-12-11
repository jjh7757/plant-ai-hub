"""브리핑(bf) 테이블 — AI 01 8절. 메일 발송과 가명 되돌림은 순서 4(아침 점검)가 채운다."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Bit, D, DT, Int, NStr, NText, Str

from ...db import Base


class BfBriefing(Base, CompanyMixin):
    __tablename__ = "bf_briefing"
    briefing_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    brief_date: Mapped[date] = mapped_column(D)
    run_id: Mapped[str] = mapped_column(Str(64))
    agent_cd: Mapped[str] = mapped_column(Str(40))
    body: Mapped[str] = mapped_column(NText)  # JSON sections[] (가명 토큰 그대로)
    model_note: Mapped[str | None] = mapped_column(NText)
    refs: Mapped[str | None] = mapped_column(NText)  # JSON
    model_used: Mapped[bool] = mapped_column(Bit, default=False)
    recipients: Mapped[str | None] = mapped_column(NText)
    send_result: Mapped[str | None] = mapped_column(NStr(20))  # 순서 4
    created_at: Mapped[datetime] = mapped_column(DT)
