"""알림(nt) 테이블 — MES 01 6.8절. 4개. 엔진은 01, 규칙 행은 02~06이 seed로 더한다."""

from __future__ import annotations

from sqlalchemy import UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base
from ..cols import flag, opt, pk, req


class NtRule(Base, AuditMixin):
    """알림 규칙."""

    __tablename__ = "nt_rule"
    __change_log__ = True
    rule_seq = pk(Int, auto=True)
    rule_cd = req(Str(30), unique=True)  # 머리는 담당 문서의 영역(7.12절)
    rule_name = req(NStr(50))
    owner_doc = req(Char(2))
    timing = req(Code)  # 1522
    importance = req(Code)  # 1523
    mail_group = req(Code)  # 1524
    mail_yn = flag()
    screen_yn = flag(True)
    pop_yn = flag()  # POP 띠
    mandatory_yn = flag()
    optout_yn = flag()  # 수신자가 끌 수 있음
    recipient_desc = req(NStr(200), default="")  # 설명 글. 실제 수신자는 넣는 처리가 정한다
    extractor = opt(Str(100))  # 일일 규칙: @nt_extractor로 등록된 이름
    title_tpl = req(NStr(200), default="")
    line_tpl = req(NStr(500), default="")
    link_tpl = req(Str(300), default="")
    param_desc = req(NStr(1000), default="")  # 자리표시자 목록
    sort_no = req(Int, default=0)  # 메일 안 절 순서
    phase = req(SmallInt, default=1)
    use_yn = flag(True)
    last_sent_at = opt(DT)


class NtItem(Base, AuditMixin):
    """알림 한 건 = 한 수신자(사람 또는 작업반)가 한 대상에 대해 받는 한 줄."""

    __tablename__ = "nt_item"
    # (규칙, 수신자, dedup_key, 기준일) 유일. 수신자는 사용자 또는 작업반이다.
    __table_args__ = (UniqueConstraint("rule_seq", "recipient_user_seq", "recipient_crew_seq", "dedup_key", "base_date"),)
    item_seq = pk(BigId, auto=True)
    rule_seq = req(Int)
    recipient_kind = req(Code)  # 1526
    recipient_user_seq = opt(Int)
    recipient_crew_seq = opt(Int)  # POP 띠
    base_date = req(D)  # 배치 기준일(즉시는 넣은 날)
    dedup_key = req(NStr(100))
    merge_key = opt(NStr(100))  # 다른 규칙의 알림과 한 줄로 합칠 키
    plant_seq = opt(Int)
    ref_table = opt(Str(50))
    ref_seq = opt(BigId)
    sec_grade = req(Code)  # 대상의 등급(메일 가림)
    importance = req(Code)
    message = req(NStr(500))
    link_url = req(Str(400), default="")
    read_at = opt(DT)
    read_by_worker_seq = opt(Int)
    mail_status = req(Code)  # 1525
    mail_seq = opt(BigId)
    created_src = req(Str(100))  # 처리 이름 또는 user:{user_seq}


class NtMail(Base, AuditMixin):
    __tablename__ = "nt_mail"
    mail_seq = pk(BigId, auto=True)
    recipient_user_seq = req(Int)
    to_addr = req(Str(100))
    mail_group = req(Code)  # 1524
    base_date = req(D)
    subject = req(NStr(200))
    body_html = req(NText)  # 가림 처리 뒤 본문
    item_count = req(Int, default=0)
    status = req(Code)  # 1525
    try_count = req(Int, default=0)
    next_try_at = opt(DT)
    last_error = opt(NStr(500))
    queued_at = req(DT)
    sent_at = opt(DT)
    job_run_seq = opt(BigId)


class NtUserPref(Base, AuditMixin):
    """알림 수신 설정. 행이 없으면 규칙 기본값."""

    __tablename__ = "nt_user_pref"
    user_seq = pk(Int)
    rule_seq = pk(Int)
    mail_yn = flag(True)
    screen_yn = flag(True)
