"""연동(if) 테이블. 공용 연동 기능(`plant_common.integration`)이 바인딩으로 쓴다. 칸은 ERP 01 6.9절과 같다.

허브의 연동 계정은 셋으로 나뉜다(AI 02 1절).

| 계정 | 방향 | 서명 키 암호화 |
|---|---|---|
| `hub-to-{erp,pms,mes,gw}` | 보냄(읽기 IF-AI-01~03) | `HUB_ENC_KEY` |
| `hubx-to-{erp,pms,mes,gw}` | 보냄(실행 IF-AI-11·12) | **`HUB_EXEC_ENC_KEY`**(`ifm/keys.py`) |
| `backup-to-hub`, `ops-to-hub` | 받음(IF-AI-21~24) | `HUB_ENC_KEY` |
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CompanyMixin, CreatedMixin
from plant_common.db.types import BigId, Bin, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base


class IfAccount(Base, CompanyMixin, AuditMixin):
    __tablename__ = "if_account"
    __change_log__ = True
    __change_log_exclude__ = {"key_hash", "key_enc", "prev_key_enc", "last_used_at"}
    acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    peer_system: Mapped[str] = mapped_column(Code)  # 1024
    direction: Mapped[str] = mapped_column(Code)  # 1025
    account_id: Mapped[str] = mapped_column(Str(50), unique=True)
    key_hash: Mapped[str | None] = mapped_column(Str(200))
    key_enc: Mapped[bytes | None] = mapped_column(Bin(512))
    prev_key_enc: Mapped[bytes | None] = mapped_column(Bin(512))
    prev_valid_until: Mapped[datetime | None] = mapped_column(DT)
    key_hint: Mapped[str | None] = mapped_column(Char(4))
    # 서명 키를 묶은 암호화 키: 일반(HUB_ENC_KEY) · 실행(HUB_EXEC_ENC_KEY). 실행은 hubx-to-* 다섯뿐이다(01 5.3절)
    key_wrap: Mapped[str] = mapped_column(NStr(4), default="일반")
    base_url: Mapped[str | None] = mapped_column(Str(200))
    allowed_if: Mapped[str | None] = mapped_column(Str(200))
    valid_from: Mapped[date | None] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    issued_by: Mapped[int | None] = mapped_column(Int)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_used_at: Mapped[datetime | None] = mapped_column(DT)


class IfOutbox(Base, CompanyMixin):
    """허브는 대기열로 보내지 않는다(IF-AI 읽기는 동기 GET, 실행은 승인 뒤 한 번). 공용 수신이 보류를 쓸 때를 위해 둔다."""

    __tablename__ = "if_outbox"
    __table_args__ = (Index("ix_if_outbox_state_next", "state", "next_try_at"),)
    outbox_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(Code)
    if_no: Mapped[str] = mapped_column(Str(12))
    peer_system: Mapped[str | None] = mapped_column(Code)
    if_key: Mapped[str] = mapped_column(NStr(100))
    src_table: Mapped[str | None] = mapped_column(Str(50))
    src_seq: Mapped[int | None] = mapped_column(Int)
    payload: Mapped[str | None] = mapped_column(NText)
    sec_grade: Mapped[int | None] = mapped_column(Int)
    state: Mapped[str] = mapped_column(Code)
    hold_reason: Mapped[str | None] = mapped_column(NStr(200))
    hold_route: Mapped[str | None] = mapped_column(NStr(400))
    hold_account: Mapped[str | None] = mapped_column(Str(50))
    try_count: Mapped[int] = mapped_column(SmallInt, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(DT)
    last_try_at: Mapped[datetime | None] = mapped_column(DT)
    done_at: Mapped[datetime | None] = mapped_column(DT)
    last_error: Mapped[str | None] = mapped_column(NStr(1000))
    job_run_seq: Mapped[int | None] = mapped_column(BigId)
    created_at: Mapped[datetime | None] = mapped_column(DT)
    created_by: Mapped[int | None] = mapped_column(Int)


class IfLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "if_log"
    __table_args__ = (Index("ix_if_log_account_request", "account_id", "request_id"),
                      Index("ix_if_log_started", "started_at"))
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(Code)
    if_no: Mapped[str] = mapped_column(Str(12))
    peer_system: Mapped[str | None] = mapped_column(Code)
    if_key: Mapped[str | None] = mapped_column(NStr(100))
    request_id: Mapped[str | None] = mapped_column(Char(36))
    account_id: Mapped[str | None] = mapped_column(Str(50))
    outbox_seq: Mapped[int | None] = mapped_column(BigId)
    job_run_seq: Mapped[int | None] = mapped_column(BigId)
    started_at: Mapped[datetime | None] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    elapsed_ms: Mapped[int | None] = mapped_column(Int)
    http_status: Mapped[int | None] = mapped_column(SmallInt)
    agent_result: Mapped[str | None] = mapped_column(NStr(4))
    agent_detail: Mapped[str | None] = mapped_column(NStr(1000))
    hub_result: Mapped[str | None] = mapped_column(NStr(4))
    hub_detail: Mapped[str | None] = mapped_column(NStr(1000))
    warn_detail: Mapped[str | None] = mapped_column(NStr(1000))
    body: Mapped[str | None] = mapped_column(NText)
    body_is_summary: Mapped[bool] = mapped_column(Bit, default=False)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
