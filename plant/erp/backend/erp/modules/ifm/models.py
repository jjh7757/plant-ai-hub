"""연동(if) 테이블 — ERP 01 6.9절. `if`가 파이썬 예약어라 폴더 이름은 `ifm`, 주소 약칭은 `if`다."""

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
    base_url: Mapped[str | None] = mapped_column(Str(200))
    allowed_if: Mapped[str | None] = mapped_column(Str(200))
    valid_from: Mapped[date | None] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    issued_by: Mapped[int | None] = mapped_column(Int)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_used_at: Mapped[datetime | None] = mapped_column(DT)


class IfOutbox(Base, CompanyMixin):
    __tablename__ = "if_outbox"
    __table_args__ = (
        Index("ix_if_outbox_state_next", "state", "next_try_at"),
        Index("ix_if_outbox_if_key_state", "if_no", "if_key", "state"),
        Index("ix_if_outbox_dir_state_hold", "direction", "state", "hold_reason"),
    )
    outbox_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(Code)  # 1025
    if_no: Mapped[str] = mapped_column(Str(12))
    peer_system: Mapped[str | None] = mapped_column(Code)  # 1024
    if_key: Mapped[str] = mapped_column(NStr(100))
    src_table: Mapped[str | None] = mapped_column(Str(50))
    src_seq: Mapped[int | None] = mapped_column(Int)
    payload: Mapped[str | None] = mapped_column(NText)
    sec_grade: Mapped[int | None] = mapped_column(Int)
    state: Mapped[str] = mapped_column(Code)  # 1010
    hold_reason: Mapped[str | None] = mapped_column(NStr(200))
    # 받은 건을 보류할 때 받았던 주소(JSON `{"m","p","pp"}`). 다시 처리할 때 같은 처리로 돌려보낸다.
    hold_route: Mapped[str | None] = mapped_column(NStr(400))
    # 받은 건을 보류할 때 보낸 연동 계정 ID. 다시 처리할 때 그 계정이 아직 쓸 수 있는지 본다.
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
    """연동 기록. 설계서는 `peer_system`을 int로 적었지만 `if_outbox`와 같은 코드값(1024)으로 둔다.

    받은 호출의 (계정, 요청ID) 유일은 거절한 중복 요청도 기록해야 해서 유일 색인이 아닌 일반 색인으로 두고
    수신 장식자가 서명이 맞은 기록만 보고 판정한다.
    """

    __tablename__ = "if_log"
    __table_args__ = (Index("ix_if_log_account_request", "account_id", "request_id"),
                      Index("ix_if_log_started", "started_at"))
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(Code)  # 1025
    if_no: Mapped[str] = mapped_column(Str(12))
    peer_system: Mapped[str | None] = mapped_column(Code)  # 1024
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
    erp_result: Mapped[str | None] = mapped_column(NStr(4))
    erp_detail: Mapped[str | None] = mapped_column(NStr(1000))
    warn_detail: Mapped[str | None] = mapped_column(NStr(1000))
    body: Mapped[str | None] = mapped_column(NText)
    body_is_summary: Mapped[bool] = mapped_column(Bit, default=False)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
