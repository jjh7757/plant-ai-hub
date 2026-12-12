"""기본(sy) 테이블 — AI 01 1.1·2·8절.

- 사용자·세션·로그인 기록·2단계 인증·설정 링크는 ERP `sy` 로그인 모듈의 표를 허브에 맞게 줄여 옮겼다(01 8절 "ERP에서 옮긴 것").
  허브에는 법인·사업단위·메뉴 권한·IP 그룹·로그인 정책 표가 없다. 정책 값은 환경설정(`sy_env`)에 둔다.
- 코드·채번·환경설정·예약 작업·변경 이력은 공용 패키지가 바인딩으로 쓰는 표다(`hub/system.py`).
- `sy_emp`는 ERP 사원의 동기화본(IF-AI-03)이다. 허브는 사원의 원천이 아니다(01 1.2절).
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CompanyMixin, CreatedByMixin, CreatedMixin
from plant_common.db.types import BigId, Bit, Char, Code, DT, Int, NStr, NText, SmallInt, Str, TimeOfDay

from ...db import Base

# ---------------------------------------------------------------- 코드·채번·환경설정


class SyMajorCode(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_major_code"
    major_cd: Mapped[str] = mapped_column(Char(4), primary_key=True)
    major_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)


class SyMinorCode(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_minor_code"
    minor_cd: Mapped[str] = mapped_column(Code, primary_key=True)
    major_cd: Mapped[str] = mapped_column(Char(4), ForeignKey("sy_major_code.major_cd"), index=True)
    minor_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyExtKeyRule(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_ext_key_rule"
    __table_args__ = (UniqueConstraint("company_seq", "rule_cd"),)
    rule_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    rule_cd: Mapped[str] = mapped_column(Str(30))
    rule_name: Mapped[str] = mapped_column(NStr(50))
    auto_yn: Mapped[bool] = mapped_column(Bit, default=True)
    pattern: Mapped[str] = mapped_column(Str(50))
    date_kind: Mapped[str | None] = mapped_column(Code)  # 1017
    serial_len: Mapped[int] = mapped_column(SmallInt, default=4)
    init_c: Mapped[str | None] = mapped_column(Code)
    init_d: Mapped[str | None] = mapped_column(Code)
    init_e: Mapped[str | None] = mapped_column(Code)


class SyExtKeySeq(Base, CompanyMixin):
    __tablename__ = "sy_ext_key_seq"
    rule_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_ext_key_rule.rule_seq"), primary_key=True)
    stem: Mapped[str] = mapped_column(Str(50), primary_key=True)
    unit_key: Mapped[str] = mapped_column(Str(50), primary_key=True)
    last_serial: Mapped[int] = mapped_column(Int, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DT)


class SyCodeInitial(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_code_initial"
    initial_kind: Mapped[str] = mapped_column(Code, primary_key=True)
    ref_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    initial: Mapped[str] = mapped_column(Str(5))


class SyEnv(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_env"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "env_key"),)
    env_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    env_key: Mapped[str] = mapped_column(Str(50))
    env_name: Mapped[str] = mapped_column(NStr(100))
    value_type: Mapped[str] = mapped_column(Str(10))
    env_value: Mapped[str | None] = mapped_column(NStr(500))
    description: Mapped[str | None] = mapped_column(NStr(500))
    sort_order: Mapped[int | None] = mapped_column(Int)


class SyDataChangeLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_data_change_log"
    __table_args__ = (Index("ix_sy_data_change_log_table_key", "table_name", "row_key"),)
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    table_name: Mapped[str] = mapped_column(Str(50))
    row_key: Mapped[str] = mapped_column(NStr(100))
    work_kind: Mapped[str] = mapped_column(NStr(10))
    changes: Mapped[str | None] = mapped_column(NText)
    worker_user_seq: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int)
    actor_kind: Mapped[str | None] = mapped_column(NStr(10))
    actor_label: Mapped[str | None] = mapped_column(NStr(100))


# ---------------------------------------------------------------- 예약 작업 (01 9절)


class SyJob(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_job"
    __table_args__ = (UniqueConstraint("company_seq", "task_name"),)
    job_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(NStr(50))
    task_name: Mapped[str] = mapped_column(Str(50))
    job_kind: Mapped[str] = mapped_column(Code)  # 1011
    run_time: Mapped[time | None] = mapped_column(TimeOfDay)
    run_weekday: Mapped[int | None] = mapped_column(SmallInt)
    run_day: Mapped[int | None] = mapped_column(SmallInt)
    interval_min: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DT)
    locked_until: Mapped[datetime | None] = mapped_column(DT)
    last_run_seq: Mapped[int | None] = mapped_column(BigId)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyJobRun(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_job_run"
    run_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    job_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_job.job_seq"), index=True)
    run_kind: Mapped[str | None] = mapped_column(NStr(4))  # 예약·수동
    run_by: Mapped[int | None] = mapped_column(Int)
    base_date: Mapped[datetime | None] = mapped_column(DT)
    started_at: Mapped[datetime | None] = mapped_column(DT, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    elapsed_sec: Mapped[int | None] = mapped_column(Int)
    agent_result: Mapped[str | None] = mapped_column(NStr(4))
    agent_detail: Mapped[str | None] = mapped_column(NStr(2000))
    hub_result: Mapped[str | None] = mapped_column(NStr(4))
    hub_detail: Mapped[str | None] = mapped_column(NStr(2000))
    processed_count: Mapped[int | None] = mapped_column(Int)
    error_count: Mapped[int | None] = mapped_column(Int)
    warn_count: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 사원 동기화본 (01 2.1절, 8절)


class SyEmp(Base, CompanyMixin, AuditMixin):
    """ERP 사원의 동기화본(IF-AI-03). 휴대전화·주소·생년월일은 받지 않는다(02 2.5절)."""

    __tablename__ = "sy_emp"
    __change_log__ = True
    emp_no: Mapped[str] = mapped_column(Str(20), primary_key=True)
    emp_name: Mapped[str] = mapped_column(NStr(50))
    dept_cd: Mapped[str | None] = mapped_column(Str(20))
    dept_name: Mapped[str | None] = mapped_column(NStr(100))
    employ_type: Mapped[str | None] = mapped_column(NStr(20))  # 고용형태(ERP 이름 그대로. 허브가 판단에 쓰지 않는다)
    emp_kind: Mapped[str | None] = mapped_column(Code)  # 2001 내/외부사원유형
    work_status: Mapped[str | None] = mapped_column(Code)  # 2003 재직구분
    email: Mapped[str | None] = mapped_column(Str(100))
    src_changed_at: Mapped[datetime | None] = mapped_column(DT)  # ERP의 changed_at
    synced_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 사용자와 그룹 (01 2절)


class SyUser(Base, CompanyMixin, AuditMixin):
    """허브 사용자. 사원 사용자의 사용자 ID는 사번이다(로그인은 사번과 비밀번호, 01 2.1절). 관리자 `hubadmin`만 사원이 없다."""

    __tablename__ = "sy_user"
    __change_log__ = True
    __change_log_exclude__ = {"pw_hash", "fail_count", "last_login_at"}
    user_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Str(50), unique=True)
    emp_no: Mapped[str | None] = mapped_column(Str(20), ForeignKey("sy_emp.emp_no"), unique=True)
    email: Mapped[str | None] = mapped_column(Str(100))  # 사원이 없는 계정(hubadmin)의 메일. 사원은 sy_emp.email
    pw_hash: Mapped[str | None] = mapped_column(Str(200))  # 없으면 설정 링크로 첫 비밀번호를 정하기 전
    pw_changed_at: Mapped[datetime | None] = mapped_column(DT)
    login_status: Mapped[str] = mapped_column(Code)  # 1001 사용·잠김·중지
    stopped_by_sync: Mapped[bool] = mapped_column(Bit, default=False)  # 동기화가 중지시켰으면 재직으로 돌아올 때 되살린다
    fail_count: Mapped[int] = mapped_column(SmallInt, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DT)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)


class SyPwHistory(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_pw_history"
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    pw_hash: Mapped[str] = mapped_column(Str(200))
    changed_at: Mapped[datetime | None] = mapped_column(DT)


class SyGroup(Base, CompanyMixin, AuditMixin):
    """그룹(01 2.2절): IT-OPS, EMP, EXT, AUDIT."""

    __tablename__ = "sy_group"
    group_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    group_cd: Mapped[str] = mapped_column(Str(20), unique=True)
    group_name: Mapped[str] = mapped_column(NStr(50))
    mfa_login: Mapped[bool] = mapped_column(Bit, default=False)  # 로그인 때 2단계 인증 필수(IT-OPS)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyGroupMember(Base, CompanyMixin, CreatedByMixin):
    __tablename__ = "sy_group_member"
    __change_log__ = True
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_group.group_seq"), primary_key=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)
    auto_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 동기화가 넣은 구성원(EMP·EXT)


# ---------------------------------------------------------------- 로그인 (ERP에서 옮김)


class SySession(Base, CompanyMixin):
    __tablename__ = "sy_session"
    session_id: Mapped[str] = mapped_column(Char(64), primary_key=True)  # 세션 토큰의 SHA-256
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), index=True)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_access_at: Mapped[datetime | None] = mapped_column(DT)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    mfa_at: Mapped[datetime | None] = mapped_column(DT)  # 이 세션이 2단계 인증을 거친 시각
    revoked_at: Mapped[datetime | None] = mapped_column(DT)
    revoke_kind: Mapped[str | None] = mapped_column(NStr(10))  # 로그아웃·세션만료·강제


class SyMfaChallenge(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_mfa_challenge"
    challenge_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    purpose: Mapped[str] = mapped_column(NStr(10), default="로그인")  # 로그인 · 계정조치 · 승인(01 5.2절)
    ref_key: Mapped[str | None] = mapped_column(Str(40))  # 계정조치 `turn:{턴}`, 승인 `ap:{승인 번호}`. 다른 건에 쓸 수 없다
    code_hash: Mapped[str] = mapped_column(Str(200))
    sent_to: Mapped[str | None] = mapped_column(Str(100))
    expires_at: Mapped[datetime] = mapped_column(DT)
    try_count: Mapped[int] = mapped_column(SmallInt, default=0)
    used_at: Mapped[datetime | None] = mapped_column(DT)


class SyLoginLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_login_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    login_at: Mapped[datetime] = mapped_column(DT, index=True)
    input_user_id: Mapped[str | None] = mapped_column(Str(50))
    user_seq: Mapped[int | None] = mapped_column(Int)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    user_agent: Mapped[str | None] = mapped_column(NStr(300))
    result: Mapped[str] = mapped_column(Code)  # 1022
    mfa_used: Mapped[bool] = mapped_column(Bit, default=False)
    session_id: Mapped[str | None] = mapped_column(Char(64))
    logout_at: Mapped[datetime | None] = mapped_column(DT)
    logout_kind: Mapped[str | None] = mapped_column(NStr(10))


class SySetupLink(Base, CompanyMixin, CreatedMixin):
    """첫 비밀번호 설정 링크(01 2.1절): 일회용, 24시간. 토큰은 해시만 둔다. 다시 보내면 앞 링크는 무효."""

    __tablename__ = "sy_setup_link"
    link_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), index=True)
    token_hash: Mapped[str] = mapped_column(Char(64), unique=True)
    sent_to: Mapped[str | None] = mapped_column(Str(100))  # 가린 주소
    expires_at: Mapped[datetime] = mapped_column(DT)
    used_at: Mapped[datetime | None] = mapped_column(DT)
    revoked_at: Mapped[datetime | None] = mapped_column(DT)


class SyNotice(Base, CompanyMixin, CreatedMixin):
    """허브 화면 알림. `ticket.forward`(01 4.1절)가 IT-OPS에게 넘기는 건이 여기 쌓인다.
    설계 8절의 표 목록에 없어 더했다(화면 알림을 둘 곳이 필요하다). 직원 원문은 싣지 않고 대화 번호만 둔다."""

    __tablename__ = "sy_notice"
    notice_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    to_group_cd: Mapped[str | None] = mapped_column(Str(20))
    to_user_seq: Mapped[int | None] = mapped_column(Int)
    kind: Mapped[str] = mapped_column(NStr(20))  # 티켓 …
    title: Mapped[str] = mapped_column(NStr(200))
    body: Mapped[str | None] = mapped_column(NText)  # JSON(정해진 칸만)
    conversation_seq: Mapped[int | None] = mapped_column(Int)
    agent_cd: Mapped[str | None] = mapped_column(Str(40))
    from_emp_no: Mapped[str | None] = mapped_column(Str(20))
    read_at: Mapped[datetime | None] = mapped_column(DT)
    read_by: Mapped[int | None] = mapped_column(Int)
