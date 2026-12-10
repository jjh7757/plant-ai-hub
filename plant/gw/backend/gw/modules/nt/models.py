"""알림(nt) 테이블 — 그룹웨어 01 6.8절. 5개. 엔진은 01, 규칙 행은 02~04가 seed로 더한다."""

from __future__ import annotations

from sqlalchemy import UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base
from ..cols import flag, opt, pk, req


class NtRule(Base, AuditMixin):
    """알림 규칙. 카드 틀(`card_*`)과 리마인더 설정을 가진다(MES 01의 `title_tpl`·`line_tpl`을 나눈 것)."""

    __tablename__ = "nt_rule"
    __change_log__ = True
    rule_seq = pk(Int, auto=True)
    rule_cd = req(Str(30), unique=True)  # 머리는 담당 문서의 영역(SY-, IF-, FM-, AL-, AP-, EX-)
    rule_name = req(NStr(50))
    owner_doc = req(Char(2))
    timing = req(Code)  # 1521
    importance = req(Code)  # 1522
    mail_group = req(Code)  # 1523
    screen_yn = flag(True)
    mail_yn = flag()
    mandatory_yn = flag()
    optout_yn = flag()  # 수신자가 끌 수 있음
    allowed_roles = req(Str(200))  # 1525 코드를 쉼표로
    recipient_desc = req(NStr(200))  # 설명 글
    extractor = opt(Str(100))  # 일일 규칙: @nt_extractor로 등록된 이름
    card_title_tpl = req(NStr(100))
    card_head_tpl = req(NStr(200))
    card_lines = req(NStr(2000))  # JSON 목록 [{label, value_tpl}]
    button_label = req(NStr(20), default="자세히 보기")
    link_tpl = req(Str(300))
    mail_subject_tpl = req(NStr(200))
    param_desc = req(NStr(1000))  # 자리표시자 목록
    remind_yn = flag()
    remind_first_days = opt(SmallInt)  # tinyint. 영업일. NULL이면 환경설정 값
    remind_interval_days = opt(SmallInt)  # tinyint
    remind_max = opt(SmallInt)  # tinyint
    remind_escalate_role = opt(Code)  # 1525. 기본 결재관리자
    remind_checker = opt(Str(100))  # @nt_remind_check로 등록된 처리 이름
    sort_no = req(Int, default=0)  # 메일 안 절 순서
    phase = req(SmallInt, default=1)  # tinyint
    use_yn = flag(True)
    last_sent_at = opt(DT)


class NtRuleRole(Base, AuditMixin):
    """사용자 알림 구성표. 행이 없는 역할은 받지 않는다. 01-17 [사용자 알림 구성표]의 칸 하나가 한 행이다."""

    __tablename__ = "nt_rule_role"
    __change_log__ = True
    rule_seq = pk(Int)
    role_cd = pk(Code)  # 1525
    screen_yn = flag()
    mail_yn = flag()


class NtItem(Base, AuditMixin):
    """알림 한 건 = 한 사람이 한 대상에 대해 받는 한 장의 카드."""

    __tablename__ = "nt_item"
    __table_args__ = (UniqueConstraint("rule_seq", "recipient_user_seq", "dedup_key", "base_date", "remind_round"),)
    item_seq = pk(BigId, auto=True)
    rule_seq = req(Int)
    recipient_user_seq = req(Int)
    role_cd = req(Code)  # 1525
    base_date = req(D)  # 넣은 날(일일은 배치 기준일)
    dedup_key = req(NStr(100))
    merge_key = opt(NStr(100))  # 일일 메일에서 한 줄로 합칠 키
    ref_table = opt(Str(50))
    ref_seq = opt(BigId)
    sec_grade = req(Code)  # 1508. 대상의 등급(메일 가림)
    importance = req(Code)  # 1522
    card_json = req(NStr(2000))  # 채운 카드 {title, head, lines[{label, value}], button}
    link_url = req(Str(400))
    read_at = opt(DT)
    mail_status = req(Code)  # 1524
    mail_seq = opt(BigId)
    remind_round = req(SmallInt, default=0)  # tinyint. 0 = 첫 알림
    remind_parent_seq = opt(BigId)
    next_remind_on = opt(D)
    closed_at = opt(DT)
    created_src = req(Str(100))  # 처리 이름


class NtMail(Base, AuditMixin):
    __tablename__ = "nt_mail"
    mail_seq = pk(BigId, auto=True)
    recipient_user_seq = req(Int)
    to_addr = req(Str(100))
    mail_group = req(Code)  # 1523
    base_date = req(D)
    subject = req(NStr(200))
    body_html = req(NText)  # 가림 처리 뒤 본문. 비밀번호 설정 링크의 토큰은 넣지 않는다
    item_count = req(Int, default=0)
    status = req(Code)  # 1524
    try_count = req(Int, default=0)
    next_try_at = opt(DT)
    last_error = opt(NStr(500))
    queued_at = req(DT)
    sent_at = opt(DT)
    job_run_seq = opt(BigId)


class NtUserPref(Base, AuditMixin):
    """알림 수신 설정. 행이 없으면 구성표대로. 01-06 [알림 수신 설정]에서 바꾼다."""

    __tablename__ = "nt_user_pref"
    user_seq = pk(Int)
    rule_seq = pk(Int)
    screen_yn = flag(True)
    mail_yn = flag(True)
