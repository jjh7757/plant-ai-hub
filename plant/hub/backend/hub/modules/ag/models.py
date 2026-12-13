"""에이전트(ag) 테이블 — AI 01 3절, 8절."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CompanyMixin, CreatedMixin
from plant_common.db.types import Bin, Bit, Char, Code, DT, Int, NStr, NText, Str

from ...db import Base


class AgAgent(Base, CompanyMixin, AuditMixin):
    """에이전트 등록. 비밀은 원문을 두지 않고 대조용 해시(Argon2id)와 `HUB_ENC_KEY`로 암호화한 서명 키만 둔다(01 3.3절)."""

    __tablename__ = "ag_agent"
    __change_log__ = True
    __change_log_exclude__ = {"secret_hash", "sign_key_enc"}
    agent_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    agent_cd: Mapped[str] = mapped_column(Str(40), unique=True)
    agent_name: Mapped[str] = mapped_column(NStr(100))
    description: Mapped[str | None] = mapped_column(NStr(500))
    version: Mapped[str] = mapped_column(Str(20))
    maker: Mapped[str | None] = mapped_column(NStr(100))
    call_url: Mapped[str | None] = mapped_column(Str(200))
    manifest: Mapped[str] = mapped_column(NText)  # 올린 매니페스트(JSON)
    requested_tools: Mapped[str] = mapped_column(Str(500))  # 쉼표 구분
    purpose: Mapped[str | None] = mapped_column(Str(40))  # 모델 호출 목적(4.2절)
    run_mode: Mapped[str] = mapped_column(Code)  # 1031 일정·대화·경보
    schedule: Mapped[str | None] = mapped_column(NStr(50))  # 예 "매일 07:30"
    audience: Mapped[str] = mapped_column(Str(100))  # 사용 대상 그룹(쉼표 구분)
    status: Mapped[str] = mapped_column(Code)  # 1030 등록·설치·정지·폐기
    secret_hash: Mapped[str | None] = mapped_column(Str(200))
    sign_key_enc: Mapped[bytes | None] = mapped_column(Bin(512))
    secret_issued_at: Mapped[datetime | None] = mapped_column(DT)
    registered_by: Mapped[int | None] = mapped_column(Int)
    registered_at: Mapped[datetime | None] = mapped_column(DT)


class AgInstall(Base, CompanyMixin, CreatedMixin):
    """설치(동의) 기록. 설치자·시각·버전·허용 도구·사용 대상이 남는다(01 3.2절). 지금 설치는 `current_yn` 하나."""

    __tablename__ = "ag_install"
    install_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    agent_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_agent.agent_seq"), index=True)
    version: Mapped[str] = mapped_column(Str(20))
    granted_tools: Mapped[str] = mapped_column(Str(500))
    audience: Mapped[str] = mapped_column(Str(100))
    installed_by: Mapped[int | None] = mapped_column(Int)
    installed_at: Mapped[datetime | None] = mapped_column(DT)
    current_yn: Mapped[bool] = mapped_column(Bit, default=True)
    ended_at: Mapped[datetime | None] = mapped_column(DT)


class AgToken(Base, CompanyMixin):
    """접근 토큰(15분). SHA-256만 저장하고 허용 도구가 토큰에 묶인다(01 3.3절)."""

    __tablename__ = "ag_token"
    token_hash: Mapped[str] = mapped_column(Char(64), primary_key=True)
    agent_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_agent.agent_seq"), index=True)
    install_seq: Mapped[int] = mapped_column(Int)
    granted_tools: Mapped[str] = mapped_column(Str(500))
    issued_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DT)


class AgConversation(Base, CompanyMixin):
    __tablename__ = "ag_conversation"
    conversation_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    agent_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_agent.agent_seq"), index=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), index=True)
    emp_no: Mapped[str] = mapped_column(Str(20))
    started_at: Mapped[datetime] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    end_kind: Mapped[str | None] = mapped_column(NStr(10))  # 사용자·중지·폐기


class AgTurn(Base, CompanyMixin):
    """턴. 글은 `HUB_ENC_KEY`로 암호화하고, 비밀번호·인증번호 꼴은 저장 전에 가린다(02 5.3절)."""

    __tablename__ = "ag_turn"
    turn_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    conversation_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_conversation.conversation_seq"), index=True)
    speaker: Mapped[str] = mapped_column(NStr(6))  # 직원·에이전트·허브
    text_enc: Mapped[str | None] = mapped_column(NText)
    masked: Mapped[bool] = mapped_column(Bit, default=False)
    template_id: Mapped[str | None] = mapped_column(Str(30))
    proposal: Mapped[str | None] = mapped_column(NStr(200))  # JSON {kind, system}. 확인 버튼은 허브가 그린다(순서 5)
    delivered_at: Mapped[datetime | None] = mapped_column(DT)
    created_at: Mapped[datetime] = mapped_column(DT)


class AgDelegation(Base, CompanyMixin):
    """위임 토큰: 사번·대화·에이전트·10분(01 3.3절). 턴마다 새로 발급한다."""

    __tablename__ = "ag_delegation"
    __table_args__ = (Index("ix_ag_delegation_conv", "conversation_seq"),)
    deleg_hash: Mapped[str] = mapped_column(Char(64), primary_key=True)
    agent_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_agent.agent_seq"))
    conversation_seq: Mapped[int] = mapped_column(Int, ForeignKey("ag_conversation.conversation_seq"))
    turn_seq: Mapped[int | None] = mapped_column(Int)
    emp_no: Mapped[str] = mapped_column(Str(20))
    user_seq: Mapped[int] = mapped_column(Int)
    issued_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DT)
