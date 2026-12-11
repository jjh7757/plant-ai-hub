"""연동(if) 테이블 — 그룹웨어 01 6.9절. 5개. `if`가 파이썬 예약어라 폴더 이름은 `ifm`, 테이블 접두는 `if`다.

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
    """연동 계정. 화면에는 끝 4자리(`key_hint`)만 보인다. 인증키 원문은 저장하지 않는다(6.0절).

    서명 키를 받음 행은 `sig_key_enc`, 보냄 행은 `key_enc`에 둔다(7.14절). 공용 패키지는 방향 구분 없이 `key_enc` 하나를
    쓰므로 다음 단계가 감싸야 한다(보고).
    """

    __tablename__ = "if_account"
    acct_seq = pk(Int, auto=True)
    peer_system = req(Code)  # 1516
    direction = req(Code)  # 1515. 받음 = ERP가 그룹웨어를 부를 때 쓰는 계정
    account_id = req(Str(50), unique=True)
    key_hash = opt(Str(200))  # 받음·보냄: 키의 SHA-256(대조용)
    sig_key_enc = opt(Bin(512))  # 받음: 서명 검증용 서명 키를 암호화한 값
    key_enc = opt(Bin(512))  # 보냄: 서명 키를 암호화한 값
    key_hint = opt(Char(4))
    key_status = req(Str(4), default="없음")  # 없음 · 유효 · 겹침 · 폐기 · 만료
    prev_key_hash = opt(Str(200))  # 재발급 직후의 옛 키(받음)
    prev_sig_key_enc = opt(Bin(512))
    prev_valid_until = opt(DT)  # 이 시각까지 옛 키도 받는다(최대 60분)
    base_url = opt(Str(200))  # 보냄
    allowed_if = req(Str(200))  # 예 IF-GW-01,IF-GW-02,IF-GW-04,IF-GW-05
    valid_from = req(D)
    valid_to = req(D)
    use_yn = flag(True)
    issued_by = opt(Int)  # 키를 발급·입력하기 전에는 없다
    issued_at = opt(DT)
    last_used_at = opt(DT)


class IfKeyHistory(Base, AuditMixin):
    """인증키 이력. 키 원문과 해시는 넣지 않는다."""

    __tablename__ = "if_key_history"
    hist_seq = pk(BigId, auto=True)
    acct_seq = req(Int)
    op_kind = req(Code)  # 1530
    key_hint = req(Char(4))
    op_at = req(DT)
    op_by = opt(Int)  # 만료는 SYSTEM
    client_ip = req(Str(45))
    reason = req(NStr(200))
    overlap_min = opt(SmallInt)  # 재발급의 겹침 시간


class IfOutbox(Base, AuditMixin):
    """연동 대기열. 받음 방향은 보류된 수신이다."""

    __tablename__ = "if_outbox"
    __table_args__ = (
        Index("ix_if_outbox_state_next", "state", "next_try_at"),
        Index("ix_if_outbox_if_key_state", "if_no", "if_key", "state"),
        Index("ix_if_outbox_if_key_seq", "if_no", "if_key", "seq_no"),
        Index("ix_if_outbox_dir_state_hold", "direction", "state", "hold_reason"),
    )
    outbox_seq = pk(BigId, auto=True)
    direction = req(Code)  # 1515
    if_no = req(Str(12))  # IF-GW-03
    if_key = req(NStr(100))
    seq_no = opt(Int)  # 통지 순번
    src_table = opt(Str(50))
    src_seq = opt(BigId)
    # method·path는 설계서상 필수지만 공용 enqueue가 채우지 않아 NULL을 허용한다(그룹웨어 쪽 감싸는 처리가 채운다).
    method = opt(Str(6))
    path = opt(Str(200))
    payload = opt(NText)
    request_id = opt(Char(36))  # 받음: 원 수신의 요청ID
    sec_grade = opt(Code)  # 1508. 공용 enqueue가 값을 못 받으면 NULL
    state = req(Code)  # 1514
    hold_reason = opt(NStr(200))
    held_rows = opt(Int)
    hold_account = opt(Str(50))  # 받음: 보류할 때 보낸 연동 계정. 재처리 때 그 계정이 아직 쓸 수 있는지 다시 본다
    wait_prev_yn = flag()  # 앞 순번이 끝나지 않아 기다림(IF-GW-03은 문서마다 순번 순서로만 보낸다)
    try_count = req(SmallInt, default=0)
    next_try_at = opt(DT)
    last_try_at = opt(DT)
    done_at = opt(DT)
    last_error = opt(NStr(1000))
    job_run_seq = opt(BigId)


class IfLog(Base, AuditMixin):
    """연동 기록.

    받은 호출의 (`account_id`, `request_id`) 유일(되풀이 막기)은 거절한 중복 요청도 기록해야 해서 유일 제약이 아닌 일반
    색인으로 두고, 수신 장식자가 성공 기록만 보고 판정한다(ERP·MES `if_log`와 같은 방식).
    """

    __tablename__ = "if_log"
    __table_args__ = (
        Index("ix_if_log_account_request", "account_id", "request_id"),
        Index("ix_if_log_started", "started_at"),
    )
    log_seq = pk(BigId, auto=True)
    direction = req(Code)  # 1515
    call_kind = opt(Code)  # 1518 대기열·동기. 공용 패키지가 채우지 않는다
    if_no = req(Str(12))
    if_key = opt(NStr(100))  # 조직 묶음 수신은 `{묶음} {행 수}행`. 키 없는 실패 기록은 비어 있다
    request_id = opt(Char(36))  # 송신 경로가 없는 실패 등은 비어 있다
    account_id = opt(Str(50))
    outbox_seq = opt(BigId)
    job_run_seq = opt(BigId)
    started_at = req(DT3)
    ended_at = req(DT3)
    elapsed_ms = req(Int, default=0)
    http_status = opt(SmallInt)  # 연결 오류면 NULL
    agent_result = req(Code)  # 1517
    agent_detail = opt(NStr(1000))
    gw_result = opt(Code)  # 1517. 송신은 상대 결과만 있다. 공용 패키지의 `erp_result`
    gw_detail = opt(NStr(1000))
    processed_count = req(Int, default=0)
    skipped_count = req(Int, default=0)
    held_count = req(Int, default=0)
    error_count = req(Int, default=0)
    warn_detail = opt(NStr(1000))
    body = opt(NText)  # 등급 대외비 이상이면 요약. 서명 실패 같은 거절 기록은 본문이 없다
    resp_summary = opt(NStr(1000))  # 동기 호출의 응답 요약
    body_is_summary = flag()
    client_ip = opt(Str(45))  # 받은 호출


class IfKeyState(Base, AuditMixin):
    """연동 키 상태: 순번을 싣는 인터페이스의 키별 마지막 받은·보낸 순번."""

    __tablename__ = "if_key_state"
    if_no = pk(Str(12))
    if_key = pk(NStr(100))
    last_recv_seq = opt(Int)  # IF-GW-04 회신 순번
    last_recv_changed_at = opt(DT)
    last_sent_seq = req(Int, default=0)  # IF-GW-03 이벤트 순번
    last_sent_ok_seq = req(Int, default=0)  # ERP가 성공으로 받은 마지막 순번
    updated_at = req(DT)
