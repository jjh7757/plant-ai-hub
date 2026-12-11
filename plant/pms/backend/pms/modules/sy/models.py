"""기본관리(sy·nt·if) 테이블 27개 — PMS 설계서 01 6절. 컬럼 이름·형식·색인은 설계서 그대로다.

- 공통 컬럼(6.0절): 기준·업무 테이블은 `AuditMixin`(created_*·updated_*), 기록 테이블(`sy_login_log`, `sy_audit_log`,
  `sy_download_log`, `sy_job_run`, `nt_item`, `nt_mail`, `if_log`)은 `CreatedMixin`(created_at만). `company_seq`·`biz_unit_seq`는 없다.
- 코드값 칸은 `char(7)`이고 괄호 안이 대분류다. 다른 문서의 코드 칸과 같이 `sy_code.code_cd`를 외래 키로 가리킨다(5.8절 규칙 3).
- 2차 `sy_holiday`는 만들지 않는다.
- 다른 문서(02~06)가 소유하는 테이블을 가리키는 칸(`pjt_seq` 등)은 정수 칸으로만 두고 외래 키를 걸지 않는다.
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CreatedByMixin, CreatedMixin
from plant_common.db.types import (
    BigId, Bin, Bit, Char, Code, D, DT, DT3, Int, NStr, NText, SmallInt, Str, TimeOfDay,
)

from ...db import Base


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


# ---------------------------------------------------------------- 6.4 코드와 설정 (다른 표가 가리키므로 먼저)


class SyCodeMajor(Base, AuditMixin):
    __tablename__ = "sy_code_major"
    major_cd: Mapped[str] = mapped_column(Char(4), primary_key=True)
    major_name: Mapped[str] = mapped_column(NStr(50))
    owner_doc: Mapped[str] = mapped_column(Char(2))  # 첫 자리와 같다
    fixed_yn: Mapped[bool] = mapped_column(Bit, default=False)
    system_yn: Mapped[bool] = mapped_column(Bit, default=False)
    ext_source: Mapped[str | None] = mapped_column(Str(30))  # 예 `ERP 2004`
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyCode(Base, AuditMixin):
    __tablename__ = "sy_code"
    __table_args__ = (UniqueConstraint("major_cd", "code_name"),)
    code_cd: Mapped[str] = mapped_column(Code, primary_key=True)  # 대분류 + 3자리
    major_cd: Mapped[str] = mapped_column(Char(4), ForeignKey("sy_code_major.major_cd"))
    code_name: Mapped[str] = mapped_column(NStr(50))
    sort_no: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    ext_cd: Mapped[str | None] = mapped_column(Str(20))  # 외부 원천 대분류의 대응 코드
    num_val: Mapped[int | None] = mapped_column(Int)  # 보안등급 1~4처럼 비교에 쓰는 값
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyConfig(Base, AuditMixin):
    __tablename__ = "sy_config"
    config_key: Mapped[str] = mapped_column(Str(60), primary_key=True)
    config_group: Mapped[str] = mapped_column(NStr(30))  # 왼쪽 트리
    config_name: Mapped[str] = mapped_column(NStr(100))
    value_type: Mapped[str] = mapped_column(Str(10))  # 숫자·글·시각·예아니오·비밀
    value_text: Mapped[str | None] = mapped_column(NStr(500))  # 비밀 형식은 비움
    value_enc: Mapped[bytes | None] = mapped_column(Bin(512))  # 비밀 형식의 암호화 값
    min_val: Mapped[int | None] = mapped_column(Int)
    max_val: Mapped[int | None] = mapped_column(Int)
    description: Mapped[str] = mapped_column(NStr(300), default="")
    owner_doc: Mapped[str] = mapped_column(Char(2))


# ---------------------------------------------------------------- 6.1 조직


class SyBizUnit(Base, AuditMixin):
    __tablename__ = "sy_biz_unit"
    biz_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    biz_unit_cd: Mapped[str] = mapped_column(Str(20), unique=True)
    biz_unit_name: Mapped[str] = mapped_column(NStr(50))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    sync_changed_at: Mapped[datetime | None] = mapped_column(DT)  # 이보다 오래된 수신은 무시


class SyDept(Base, AuditMixin):
    __tablename__ = "sy_dept"
    dept_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    dept_cd: Mapped[str] = mapped_column(Str(20), unique=True)
    dept_name: Mapped[str] = mapped_column(NStr(50))
    up_dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_dept.dept_seq"))
    biz_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_biz_unit.biz_unit_seq"))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    closed_on: Mapped[date | None] = mapped_column(D)  # 사용여부가 꺼진 날
    succ_dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_dept.dept_seq"))  # 후속 부서(관리자가 넣는 유일한 칸)
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    remark: Mapped[str | None] = mapped_column(NStr(200))
    sync_changed_at: Mapped[datetime | None] = mapped_column(DT)


class SyDeptHist(Base, AuditMixin):
    __tablename__ = "sy_dept_hist"
    __table_args__ = (UniqueConstraint("dept_seq", "valid_from"),)  # 한 부서의 기간은 겹치지 않는다
    dept_hist_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    dept_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_dept.dept_seq"))
    valid_from: Mapped[date] = mapped_column(D)
    valid_to: Mapped[date] = mapped_column(D)  # 열린 줄은 9999-12-31
    dept_name: Mapped[str] = mapped_column(NStr(50))
    up_dept_seq: Mapped[int | None] = mapped_column(Int)
    biz_unit_seq: Mapped[int] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    cause: Mapped[str] = mapped_column(Str(10))  # 동기화·관리자


# ---------------------------------------------------------------- 6.2 사용자


class SyUser(Base, AuditMixin):
    __tablename__ = "sy_user"
    # 사번(emp_no)은 시스템 계정이 비워 두므로 SQL Server에서는 NULL이 아닌 값에만 유일 색인을 건다.
    __table_args__ = (
        Index("uq_sy_user_emp_no", "emp_no", unique=True, mssql_where=text("emp_no IS NOT NULL")),
        Index("ix_sy_user_dept_status", "dept_seq", "emp_status_cd"),
        Index("ix_sy_user_acct_status", "acct_status_cd"),
    )
    user_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    login_id: Mapped[str] = mapped_column(Str(30), unique=True)
    emp_no: Mapped[str | None] = mapped_column(Str(20))
    user_name: Mapped[str] = mapped_column(NStr(50))
    email: Mapped[str | None] = mapped_column(Str(100))
    dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_dept.dept_seq"))  # 비면 부서 미확인
    grade_cd: Mapped[str | None] = code_col(nullable=True)  # 1003 직급
    duty_cd: Mapped[str | None] = code_col(nullable=True)  # 1004 직책
    emp_status_cd: Mapped[str] = code_col()  # 1001 재직구분
    emp_type_cd: Mapped[str] = code_col()  # 1002 고용형태
    user_kind_cd: Mapped[str] = code_col()  # 1005 사용자구분
    partner_name: Mapped[str | None] = mapped_column(NStr(100))  # 협력업체만
    acct_status_cd: Mapped[str] = code_col()  # 1006 계정상태
    stop_reason_cd: Mapped[str | None] = code_col(nullable=True)  # 1016 중지사유
    stop_note: Mapped[str | None] = mapped_column(NStr(200))
    pw_hash: Mapped[str | None] = mapped_column(Str(200))  # 느린 해시. 화면·기록에 내보내지 않는다
    pw_type_cd: Mapped[str] = code_col()  # 1007 임시·정상
    pw_changed_at: Mapped[datetime | None] = mapped_column(DT)
    pw_prev_hash: Mapped[str | None] = mapped_column(Str(200))
    fail_count: Mapped[int] = mapped_column(SmallInt, default=0)
    mfa_code_hash: Mapped[str | None] = mapped_column(Str(200))
    mfa_expires_at: Mapped[datetime | None] = mapped_column(DT)
    mfa_tries: Mapped[int] = mapped_column(SmallInt, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DT)
    role_review_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 부서 이동 때 켜짐
    retired_on: Mapped[date | None] = mapped_column(D)
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)
    sync_changed_at: Mapped[datetime | None] = mapped_column(DT)
    full_seen_at: Mapped[datetime | None] = mapped_column(DT)  # `kind: full` 동기화 본문에 마지막으로 실려 온 시각(전체 동기화에서 빠진 사용자 점검)


class SyUserHist(Base, AuditMixin):
    __tablename__ = "sy_user_hist"
    __table_args__ = (UniqueConstraint("user_seq", "valid_from"),)  # `dept_of(user, 날짜)`가 읽는다
    user_hist_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    valid_from: Mapped[date] = mapped_column(D)
    valid_to: Mapped[date] = mapped_column(D)  # 열린 줄은 9999-12-31
    dept_seq: Mapped[int | None] = mapped_column(Int)
    grade_cd: Mapped[str | None] = code_col(nullable=True)
    duty_cd: Mapped[str | None] = code_col(nullable=True)
    emp_status_cd: Mapped[str] = code_col()
    emp_type_cd: Mapped[str] = code_col()
    cause: Mapped[str] = mapped_column(Str(10))  # 동기화·최초


# ---------------------------------------------------------------- 6.3 권한그룹과 메뉴


class SyRoleGroup(Base, AuditMixin):
    __tablename__ = "sy_role_group"
    group_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    group_cd: Mapped[str] = mapped_column(Str(20), unique=True)
    group_name: Mapped[str] = mapped_column(NStr(50))
    scope_cd: Mapped[str] = code_col()  # 1011 조회범위
    secret_excel_yn: Mapped[bool] = mapped_column(Bit, default=False)
    partner_allowed_yn: Mapped[bool] = mapped_column(Bit, default=False)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyRoleGroupMember(Base, CreatedByMixin):
    __tablename__ = "sy_role_group_member"
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_role_group.group_seq"), primary_key=True, autoincrement=False)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True, autoincrement=False)
    auto_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 1 = 계정 생성 때 기본 그룹으로 들어옴


class SyMenu(Base, AuditMixin):
    __tablename__ = "sy_menu"
    menu_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    menu_cd: Mapped[str] = mapped_column(Str(10), unique=True)
    menu_name: Mapped[str] = mapped_column(NStr(50))
    up_menu_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_menu.menu_seq"))  # 1단계 메뉴는 비움
    menu_kind_cd: Mapped[str] = code_col()  # 1012
    url: Mapped[str] = mapped_column(Str(200), default="")
    screen_id: Mapped[str | None] = mapped_column(Str(10))  # 예 `03-02`
    owner_doc: Mapped[str] = mapped_column(Char(2))
    phase: Mapped[int] = mapped_column(SmallInt, default=1)  # 1·2
    partner_ok_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 협력업체에게 줄 수 있는 메뉴(8.5절)
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyMenuAuth(Base, CreatedByMixin):
    """메뉴 권한. 행이 있으면 그 그룹이 메뉴를 쓴다."""

    __tablename__ = "sy_menu_auth"
    menu_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_menu.menu_seq"), primary_key=True, autoincrement=False)
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_role_group.group_seq"), primary_key=True, autoincrement=False)


# ---------------------------------------------------------------- 6.5 로그인·기록·화면 문구


class SySession(Base):
    __tablename__ = "sy_session"
    session_hash: Mapped[str] = mapped_column(Char(64), primary_key=True)  # 세션 토큰의 SHA-256
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    issued_at: Mapped[datetime] = mapped_column(DT)
    last_seen_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    end_reason: Mapped[str | None] = mapped_column(Str(20))  # 로그아웃·시간초과·계정중지·관리자


class SyLoginLog(Base, CreatedMixin):
    __tablename__ = "sy_login_log"
    login_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    attempted_at: Mapped[datetime] = mapped_column(DT)
    login_id: Mapped[str] = mapped_column(Str(30))  # 입력한 값 그대로(없는 ID도)
    user_seq: Mapped[int | None] = mapped_column(Int)
    result_cd: Mapped[str] = code_col()  # 1013
    auth_method: Mapped[str] = mapped_column(Str(10), default="자체")  # 자체·SSO
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    user_agent: Mapped[str | None] = mapped_column(NStr(300))


class SyAuditLog(Base, CreatedMixin):
    __tablename__ = "sy_audit_log"
    audit_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DT3)
    actor_kind: Mapped[str] = mapped_column(Str(10))  # 사용자·연동·시스템
    actor_user_seq: Mapped[int | None] = mapped_column(Int)
    actor_label: Mapped[str] = mapped_column(NStr(80))  # 당시 이름 또는 `연동:계정ID`
    event_cd: Mapped[str] = code_col()  # 1014
    target_table: Mapped[str] = mapped_column(Str(50))
    target_seq: Mapped[int | None] = mapped_column(BigId)
    target_label: Mapped[str] = mapped_column(NStr(200), default="")
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    before_val: Mapped[str | None] = mapped_column(NStr(2000))  # JSON. 비밀 값은 넣지 않는다
    after_val: Mapped[str | None] = mapped_column(NStr(2000))
    reason: Mapped[str | None] = mapped_column(NStr(500))
    client_ip: Mapped[str | None] = mapped_column(Str(45))


class SyDownloadLog(Base, CreatedMixin):
    __tablename__ = "sy_download_log"
    dl_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    downloaded_at: Mapped[datetime] = mapped_column(DT)
    user_seq: Mapped[int] = mapped_column(Int)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)
    menu_cd: Mapped[str] = mapped_column(Str(10))
    row_count: Mapped[int] = mapped_column(Int, default=0)
    excluded_rows: Mapped[int] = mapped_column(Int, default=0)  # 권한 없어 뺀 행
    pjt_list: Mapped[str] = mapped_column(NStr(2000), default="")  # 대외비 이상 프로젝트의 pjt_seq 목록
    max_grade_cd: Mapped[str] = code_col()  # 1008
    result_cd: Mapped[str] = code_col()  # 1015
    reason: Mapped[str | None] = mapped_column(NStr(500))
    deny_reason: Mapped[str | None] = mapped_column(NStr(200))
    file_hash: Mapped[str | None] = mapped_column(Char(64))
    client_ip: Mapped[str] = mapped_column(Str(45), default="")


class SyUiText(Base, AuditMixin):
    """화면 문구 사전의 자리. 1차는 `ko`만이고 편집 화면은 만들지 않는다."""

    __tablename__ = "sy_ui_text"
    text_key: Mapped[str] = mapped_column(Str(100), primary_key=True)
    lang: Mapped[str] = mapped_column(Char(2), primary_key=True)
    text_val: Mapped[str] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.6 예약 작업


class SyJob(Base, AuditMixin):
    __tablename__ = "sy_job"
    job_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(NStr(50))
    task_name: Mapped[str] = mapped_column(Str(50), unique=True)  # `@job`으로 등록된 처리 키
    job_kind_cd: Mapped[str] = code_col()  # 1204
    run_time: Mapped[time | None] = mapped_column(TimeOfDay)
    run_weekday: Mapped[int | None] = mapped_column(SmallInt)
    run_day: Mapped[int | None] = mapped_column(SmallInt)
    interval_min: Mapped[int | None] = mapped_column(Int)
    prereq_tasks: Mapped[str | None] = mapped_column(Str(200))  # 쉼표로. 모두 오늘 끝나야 시작한다(4.9절)
    wait_max_min: Mapped[int] = mapped_column(Int, default=120)
    timeout_action: Mapped[str] = mapped_column(Str(10), default="실행")  # 실행·건너뜀
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    owner_doc: Mapped[str] = mapped_column(Char(2))
    next_run_at: Mapped[datetime | None] = mapped_column(DT)
    locked_until: Mapped[datetime | None] = mapped_column(DT)
    last_run_seq: Mapped[int | None] = mapped_column(BigId)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyJobRun(Base, CreatedMixin):
    __tablename__ = "sy_job_run"
    run_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    job_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_job.job_seq"))
    run_kind_cd: Mapped[str] = code_col()  # 1206
    run_by: Mapped[int | None] = mapped_column(Int)
    base_date: Mapped[date] = mapped_column(D)  # 알림 배치의 중복 키에 쓴다
    started_at: Mapped[datetime] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    wait_min: Mapped[int] = mapped_column(Int, default=0)
    peer_result_cd: Mapped[str | None] = code_col(nullable=True)  # 1205 상대 결과(송신 작업만)
    peer_detail: Mapped[str | None] = mapped_column(NStr(2000))
    pms_result_cd: Mapped[str | None] = code_col(nullable=True)  # 1205
    pms_detail: Mapped[str | None] = mapped_column(NStr(2000))
    processed_count: Mapped[int] = mapped_column(Int, default=0)
    warn_count: Mapped[int] = mapped_column(Int, default=0)
    error_count: Mapped[int] = mapped_column(Int, default=0)


# ---------------------------------------------------------------- 6.7 알림


class NtRule(Base, AuditMixin):
    __tablename__ = "nt_rule"
    rule_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    rule_cd: Mapped[str] = mapped_column(Str(30), unique=True)  # 머리는 담당 문서의 영역 접두어(7.8절)
    rule_name: Mapped[str] = mapped_column(NStr(50))
    owner_doc: Mapped[str] = mapped_column(Char(2))
    timing_cd: Mapped[str] = code_col()  # 1101 발송 시점
    importance_cd: Mapped[str] = code_col()  # 1102
    mail_group_cd: Mapped[str] = code_col()  # 1103 메일 묶음
    mail_yn: Mapped[bool] = mapped_column(Bit, default=True)
    screen_yn: Mapped[bool] = mapped_column(Bit, default=True)
    mandatory_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 켜면 끌 수 없다
    optout_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 수신자가 끌 수 있음
    recipient_desc: Mapped[str] = mapped_column(NStr(200), default="")
    extractor: Mapped[str | None] = mapped_column(Str(100))  # 일일·주간 규칙만. `@nt_extractor`로 등록된 이름
    title_tpl: Mapped[str] = mapped_column(NStr(200), default="")
    line_tpl: Mapped[str] = mapped_column(NStr(500), default="")
    block_tpl: Mapped[str | None] = mapped_column(NText)
    link_tpl: Mapped[str] = mapped_column(Str(300), default="")
    param_desc: Mapped[str] = mapped_column(NStr(1000), default="")
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    phase: Mapped[int] = mapped_column(SmallInt, default=1)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DT)


class NtMail(Base, CreatedMixin):
    __tablename__ = "nt_mail"
    mail_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    recipient_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    to_addr: Mapped[str] = mapped_column(Str(100))  # 보낼 때의 주소
    mail_group_cd: Mapped[str] = code_col()  # 1103
    base_date: Mapped[date] = mapped_column(D)
    subject: Mapped[str] = mapped_column(NStr(200))
    body_html: Mapped[str] = mapped_column(NText)  # 보낸 본문 그대로(가림 처리 뒤)
    item_count: Mapped[int] = mapped_column(Int, default=0)
    status_cd: Mapped[str] = code_col()  # 1104 대기·발송·실패
    try_count: Mapped[int] = mapped_column(SmallInt, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(DT)
    last_error: Mapped[str | None] = mapped_column(NStr(500))
    queued_at: Mapped[datetime] = mapped_column(DT)
    sent_at: Mapped[datetime | None] = mapped_column(DT)
    smtp_msg_id: Mapped[str | None] = mapped_column(Str(200))
    job_run_seq: Mapped[int | None] = mapped_column(BigId)


class NtItem(Base, CreatedMixin):
    """알림 한 건 = 한 사람이 한 대상에 대해 받는 한 줄. 화면 알림이자 메일 한 줄이다. 읽음 표시만 고친다."""

    __tablename__ = "nt_item"
    __table_args__ = (
        UniqueConstraint("rule_seq", "recipient_seq", "dedup_key", "base_date"),
        Index("ix_nt_item_recipient_read", "recipient_seq", "read_at", "created_at"),  # 종의 안 읽은 수
        Index("ix_nt_item_mail_rule", "mail_status_cd", "rule_seq"),  # 묶기
    )
    item_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    rule_seq: Mapped[int] = mapped_column(Int, ForeignKey("nt_rule.rule_seq"))
    recipient_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    base_date: Mapped[date] = mapped_column(D)  # 배치 기준일(즉시는 넣은 날)
    dedup_key: Mapped[str] = mapped_column(NStr(100))
    merge_key: Mapped[str | None] = mapped_column(NStr(100))  # 7.8절 합치기. 예 `NCR:NCR-2027-0031`
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    ref_table: Mapped[str | None] = mapped_column(Str(50))
    ref_seq: Mapped[int | None] = mapped_column(BigId)
    task_key: Mapped[str | None] = mapped_column(Char(36))  # uniqueidentifier
    sec_grade_cd: Mapped[str] = code_col()  # 1008 넣을 때 프로젝트 등급을 복사
    importance_cd: Mapped[str] = code_col()  # 1102 규칙 값 복사. 넣는 쪽이 높일 수 있다
    message: Mapped[str] = mapped_column(NStr(500))  # 줄 틀을 채운 문구
    params: Mapped[str | None] = mapped_column(NText)  # 블록 틀에 쓸 값(JSON)
    link_url: Mapped[str] = mapped_column(Str(400), default="")  # 링크 틀을 채운 상대 주소
    screen_yn: Mapped[bool] = mapped_column(Bit, default=True)  # 규칙과 수신 설정을 반영한 값
    read_at: Mapped[datetime | None] = mapped_column(DT)
    mail_status_cd: Mapped[str] = code_col()  # 1104
    mail_seq: Mapped[int | None] = mapped_column(BigId, ForeignKey("nt_mail.mail_seq"))
    is_test: Mapped[bool] = mapped_column(Bit, default=False)  # 시험 발송
    created_src: Mapped[str] = mapped_column(Str(100), default="")  # 처리 이름 또는 `user:{user_seq}`


class NtUserPref(Base):
    """알림 수신 설정. 행이 없으면 규칙 기본값."""

    __tablename__ = "nt_user_pref"
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True, autoincrement=False)
    rule_seq: Mapped[int] = mapped_column(Int, ForeignKey("nt_rule.rule_seq"), primary_key=True, autoincrement=False)
    mail_yn: Mapped[bool] = mapped_column(Bit, default=True)
    screen_yn: Mapped[bool] = mapped_column(Bit, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.8 연동


class IfAccount(Base, AuditMixin):
    """연동 계정. 화면 항목은 5.14절."""

    __tablename__ = "if_account"
    acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    peer_system_cd: Mapped[str] = code_col()  # 1201
    direction_cd: Mapped[str] = code_col()  # 1202
    account_id: Mapped[str] = mapped_column(Str(50), unique=True)
    key_hash: Mapped[str | None] = mapped_column(Str(200))  # 인증키의 대조용 SHA-256
    key_enc: Mapped[bytes | None] = mapped_column(Bin(512))  # 암호화한 서명 키
    prev_key_enc: Mapped[bytes | None] = mapped_column(Bin(512))  # 재발급 전 키(받음)
    prev_valid_until: Mapped[datetime | None] = mapped_column(DT)  # 겹침이 끝나는 시각
    key_hint: Mapped[str | None] = mapped_column(Char(4))  # 끝 4자리
    base_url: Mapped[str | None] = mapped_column(Str(200))  # 보냄
    allowed_if: Mapped[str | None] = mapped_column(Str(200))  # 쉼표로
    valid_from: Mapped[date | None] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    issued_by: Mapped[int | None] = mapped_column(Int)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_used_at: Mapped[datetime | None] = mapped_column(DT)


class IfOutbox(Base, CreatedByMixin):
    __tablename__ = "if_outbox"
    __table_args__ = (
        Index("ix_if_outbox_state_next", "state_cd", "next_try_at"),
        Index("ix_if_outbox_if_key_state", "if_no", "if_key", "state_cd"),
        Index("ix_if_outbox_dir_state_hold", "direction_cd", "state_cd", "hold_reason"),
    )
    outbox_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction_cd: Mapped[str] = code_col()  # 1202 보냄. 받음은 보류된 수신
    if_no: Mapped[str] = mapped_column(Str(12))
    if_key: Mapped[str] = mapped_column(NStr(100))  # 연동 계약 4.2절의 키
    src_table: Mapped[str | None] = mapped_column(Str(50))
    src_seq: Mapped[int | None] = mapped_column(BigId)
    payload: Mapped[str | None] = mapped_column(NText)  # 성공 30일 뒤 비움
    sec_grade_cd: Mapped[str | None] = code_col(nullable=True)  # 1008
    state_cd: Mapped[str] = code_col()  # 1203
    hold_reason: Mapped[str | None] = mapped_column(NStr(200))
    # 받은 건을 보류할 때 보낸 연동 계정 ID. 다시 처리할 때 그 계정이 아직 쓸 수 있고 그 인터페이스가 허용되는지 본다(공용 inbound)
    hold_account: Mapped[str | None] = mapped_column(Str(50))
    try_count: Mapped[int] = mapped_column(SmallInt, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(DT)
    last_try_at: Mapped[datetime | None] = mapped_column(DT)
    done_at: Mapped[datetime | None] = mapped_column(DT)
    last_error: Mapped[str | None] = mapped_column(NStr(1000))
    job_run_seq: Mapped[int | None] = mapped_column(BigId)


class IfLog(Base, CreatedMixin):
    """연동 기록. 받은 호출의 (계정, 요청ID) 유일은 거절한 중복 요청도 기록해야 해서(수신 장식자가 서명이 맞은
    기록만 보고 되풀이를 판정한다) 유일 색인이 아닌 일반 색인으로 둔다(ERP 연동 기록과 같다)."""

    __tablename__ = "if_log"
    __table_args__ = (Index("ix_if_log_account_request", "account_id", "request_id"),)
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction_cd: Mapped[str] = code_col()  # 1202
    if_no: Mapped[str] = mapped_column(Str(12))
    if_key: Mapped[str | None] = mapped_column(NStr(100))
    request_id: Mapped[str | None] = mapped_column(Char(36))
    account_id: Mapped[str | None] = mapped_column(Str(50))
    outbox_seq: Mapped[int | None] = mapped_column(BigId)
    job_run_seq: Mapped[int | None] = mapped_column(BigId)
    started_at: Mapped[datetime | None] = mapped_column(DT3)
    ended_at: Mapped[datetime | None] = mapped_column(DT3)
    elapsed_ms: Mapped[int | None] = mapped_column(Int)
    http_status: Mapped[int | None] = mapped_column(SmallInt)
    peer_result_cd: Mapped[str | None] = code_col(nullable=True)  # 1205 상대 결과
    peer_detail: Mapped[str | None] = mapped_column(NStr(1000))
    pms_result_cd: Mapped[str | None] = code_col(nullable=True)  # 1205 PMS 결과
    pms_detail: Mapped[str | None] = mapped_column(NStr(1000))
    processed_count: Mapped[int] = mapped_column(Int, default=0)
    error_count: Mapped[int] = mapped_column(Int, default=0)
    warn_detail: Mapped[str | None] = mapped_column(NStr(1000))
    body: Mapped[str | None] = mapped_column(NText)  # 등급 대외비 이상이면 요약
    body_is_summary: Mapped[bool] = mapped_column(Bit, default=False)
    client_ip: Mapped[str | None] = mapped_column(Str(45))


class IfKeyState(Base):
    """연동 키 상태: 순번 칸을 따로 둘 곳이 없는 받는 처리가 `if_seq_ok`로 쓴다(6.8절 끝)."""

    __tablename__ = "if_key_state"
    if_no: Mapped[str] = mapped_column(Str(12), primary_key=True)
    if_key: Mapped[str] = mapped_column(NStr(100), primary_key=True)
    last_seq: Mapped[int | None] = mapped_column(Int)
    last_changed_at: Mapped[datetime | None] = mapped_column(DT)
    updated_at: Mapped[datetime | None] = mapped_column(DT)
