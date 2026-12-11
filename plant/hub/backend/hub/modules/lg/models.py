"""LLM 게이트웨이(lg) 테이블 — AI 01 4.2~4.5절, 8절.

- `lg_switch`: 전체 차단 스위치(화면 값). 실제로 켜져 있는지는 `hub.toml`의 `lg.enabled`와 이 값이 **둘 다** 켬일 때다.
  파일에서 끄면 화면에서 켤 수 없다(파일이 더 센 쪽).
- `lg_breaker`: 회로 차단기(공급자마다 한 줄). 창 통계는 감사 기록 `LLM호출`에서 센다(결과 `성공`·`공급자실패`).
- `lg_quota`: 한도 사용량. 에이전트는 날짜(`D2027-01-19`), 직원은 시간(`H2027-01-19T07`) 단위로 센다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Bit, Char, DT, Int, NStr, NText, Str

from ...db import Base


class LgSwitch(Base, CompanyMixin):
    __tablename__ = "lg_switch"
    switch_cd: Mapped[str] = mapped_column(Str(20), primary_key=True)  # "llm"
    enabled: Mapped[bool] = mapped_column(Bit, default=True)
    changed_by: Mapped[str | None] = mapped_column(Str(50))
    changed_at: Mapped[datetime | None] = mapped_column(DT)
    reason: Mapped[str | None] = mapped_column(NStr(200))


class LgBreaker(Base, CompanyMixin):
    __tablename__ = "lg_breaker"
    breaker_cd: Mapped[str] = mapped_column(Str(20), primary_key=True)  # 공급자 이름(stub·bedrock)
    state: Mapped[str] = mapped_column(NStr(6))  # 닫힘·열림·반닫힘
    changed_at: Mapped[datetime] = mapped_column(DT)
    open_until: Mapped[datetime | None] = mapped_column(DT)  # 열림이 끝나는 시각
    probe_at: Mapped[datetime | None] = mapped_column(DT)  # 반닫힘에서 시험 호출 하나를 집은 시각
    stats: Mapped[str | None] = mapped_column(NText)  # 마지막으로 본 창 통계(JSON)


class LgQuota(Base, CompanyMixin):
    __tablename__ = "lg_quota"
    __table_args__ = (UniqueConstraint("period", "subject_kind", "subject"),)
    quota_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    period: Mapped[str] = mapped_column(Str(20))  # D2027-01-19 · H2027-01-19T07
    subject_kind: Mapped[str] = mapped_column(Char(1))  # A 에이전트 · E 직원
    subject: Mapped[str] = mapped_column(Str(40))  # 에이전트 코드 · 사번
    calls: Mapped[int] = mapped_column(Int, default=0)
    in_tokens: Mapped[int] = mapped_column(Int, default=0)
    out_tokens: Mapped[int] = mapped_column(Int, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DT)
