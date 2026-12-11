"""연동(if) 테이블 — MES 01 6.9절. 4개. `if`가 파이썬 예약어라 폴더 이름은 `ifm`, 주소 약칭은 `if`다.

공용 패키지(`plant_common.integration`)의 바인딩 대상: `if_account`, `if_outbox`(`outbox`), `if_log`.
공용 코드가 일부 칸을 채우지 않아 NULL을 허용한 칸이 있다(각 칸 주석).
"""

from __future__ import annotations

from sqlalchemy import Index

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Bin, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base
from ..cols import DT3, flag, opt, pk, req


class IfAccount(Base, AuditMixin):
    """연동 계정. 화면에는 끝 4자리(`key_hint`)만 보인다. 인증키 원문은 저장하지 않는다."""

    __tablename__ = "if_account"
    acct_seq = pk(Int, auto=True)
    peer_system = req(Code)  # 1518
    direction = req(Code)  # 1517
    account_id = req(Str(50), unique=True)
    key_hash = opt(Char(64))  # 받음·보냄: 인증키의 대조용 SHA-256
    key_enc = opt(Bin(512))  # 받음·보냄: 암호화한 서명 키
    prev_key_enc = opt(Bin(512))  # 받음: 재발급 전 키의 암호화한 서명 키
    prev_valid_until = opt(DT)  # 겹침이 끝나는 시각
    key_hint = opt(Char(4))
    base_url = opt(Str(200))  # 보냄
    allowed_if = opt(Str(200))  # 쉼표로
    valid_from = opt(D)
    valid_to = opt(D)
    use_yn = flag(True)
    issued_by = opt(Int)
    issued_at = opt(DT)
    last_used_at = opt(DT)


class IfOutbox(Base, AuditMixin):
    """연동 대기열. 받음 방향은 보류된 수신이다."""

    __tablename__ = "if_outbox"
    __table_args__ = (
        Index("ix_if_outbox_state_next", "state", "next_try_at"),
        Index("ix_if_outbox_if_key_state", "if_no", "if_key", "state"),
        Index("ix_if_outbox_dir_state_hold", "direction", "state", "hold_reason"),
    )
    outbox_seq = pk(BigId, auto=True)
    direction = req(Code)  # 1517
    if_no = req(Str(12))  # IF-MES-07
    if_key = req(NStr(100))  # 연동 계약 4.3절의 키
    seq_no = opt(Int)  # 통지 순번(7.13절)
    src_table = opt(Str(50))
    src_seq = opt(BigId)
    # method·path는 설계서상 필수지만 공용 enqueue가 채우지 않아 NULL을 허용한다(MES 쪽 감싸는 처리가 채운다).
    method = opt(Str(6))
    path = opt(Str(200))
    payload = opt(NText)  # 성공 30일 뒤 비움
    request_id = opt(Char(36))  # 받음: 원 수신의 요청ID
    sec_grade = opt(Code)  # 1511. 공용 enqueue가 값을 못 받으면 NULL
    state = req(Code)  # 1516
    hold_reason = opt(NStr(200))
    held_rows = opt(Int)
    hold_account = opt(Str(50))  # 받음: 보류할 때 보낸 연동 계정. 재처리 때 그 계정이 아직 쓸 수 있는지 다시 본다
    try_count = req(SmallInt, default=0)
    next_try_at = opt(DT)
    last_try_at = opt(DT)
    done_at = opt(DT)
    last_error = opt(NStr(1000))
    job_run_seq = opt(BigId)


class IfLog(Base, AuditMixin):
    """연동 기록.

    받은 호출의 (`account_id`, `request_id`) 유일은 거절한 중복 요청도 기록해야 해서 유일 색인이 아닌 일반 색인으로 두고,
    수신 장식자가 서명이 맞은 기록만 보고 판정한다(ERP `if_log`와 같은 방식).
    """

    __tablename__ = "if_log"
    __table_args__ = (
        Index("ix_if_log_account_request", "account_id", "request_id"),
        Index("ix_if_log_started", "started_at"),
    )
    log_seq = pk(BigId, auto=True)
    direction = req(Code)  # 1517
    if_no = req(Str(12))
    if_key = opt(NStr(100))  # 받은 묶음 수신은 묶음 이름과 행 수
    request_id = opt(Char(36))  # 송신 경로가 없는 실패 등은 비어 있다
    account_id = opt(Str(50))
    outbox_seq = opt(BigId)
    job_run_seq = opt(BigId)
    started_at = req(DT3)
    ended_at = req(DT3)
    elapsed_ms = req(Int, default=0)
    http_status = opt(SmallInt)  # 연결 오류면 NULL
    agent_result = req(Code)  # 1519
    agent_detail = opt(NStr(1000))
    mes_result = opt(Code)  # 1519. 송신은 상대 결과만 있다
    mes_detail = opt(NStr(1000))
    processed_count = req(Int, default=0)
    skipped_count = req(Int, default=0)
    held_count = req(Int, default=0)
    error_count = req(Int, default=0)
    warn_detail = opt(NStr(1000))
    body = opt(NText)  # 등급 대외비 이상이면 요약
    body_is_summary = flag()
    client_ip = opt(Str(45))


class IfKeyState(Base, AuditMixin):
    """연동 키 상태: 순번을 싣는 인터페이스의 키별 마지막 받은·보낸 순번(7.13절)."""

    __tablename__ = "if_key_state"
    if_no = pk(Str(12))
    if_key = pk(NStr(100))
    last_recv_seq = opt(Int)
    last_recv_changed_at = opt(DT)
    last_sent_seq = req(Int, default=0)
    updated_at = req(DT)
