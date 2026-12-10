"""사용자·권한·코드·채번·설정·바로가기·예약·첨부·기록·보관(sy) 테이블 — 그룹웨어 01 6.2·6.3·6.5~6.7절. 33개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절. 모든 테이블에 있다).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(기록 테이블은 설계서가 명시, 나머지는
  seed 순서와 `reset` 때 테이블 삭제 순서를 단순하게 하려는 선택). 무결성은 각 처리가 지킨다.
- 표에서 `NULL`이라고 적지 않은 칸은 NOT NULL이다. 공용 패키지가 그 칸을 채우지 않아 NULL을 허용한 칸은 칸마다 주석을 달았다.
- 코드값 칸의 `# nnnn`은 사용자정의코드 대분류(01 3.2절).
- 변경 이력(`__change_log__`)은 7.16절이 `sy_data_change_log`에 남긴다고 한 것(환경설정, 채번 규칙, 코드, 바로가기,
  알림 규칙·구성표, 보관 기간, 로그인 정책, 예약 작업)만 표시한다.
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint, text

from plant_common.db import AuditMixin
from plant_common.db.types import (
    BigId, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str, TimeOfDay,
)

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 사용자·로그인


class SyUser(Base, AuditMixin):
    """사용자 계정. 이메일은 `og_emp.email`을 쓴다. 비밀번호는 Argon2id 해시만 둔다(6.0절)."""

    __tablename__ = "sy_user"
    # `emp_seq`는 유일하되 시스템 계정(SYSTEM·SYSTEM-ERP·gwadmin)은 비운다. SQL Server의 유일 제약은 NULL 하나만 허용하므로
    # NULL이 아닌 값에만 거는 필터 유일 색인으로 둔다(SQLite도 같은 문법).
    __table_args__ = (
        Index("uq_sy_user_emp_seq", "emp_seq", unique=True,
              mssql_where=text("emp_seq IS NOT NULL"), sqlite_where=text("emp_seq IS NOT NULL")),
    )
    user_seq = pk(Int, auto=True)
    user_id = req(Str(50), unique=True)
    emp_seq = opt(Int)  # og_emp
    user_status = req(Code)  # 1501
    prev_status = opt(Code)  # 휴직·잠김이 풀릴 때 되돌릴 값
    pw_hash = opt(Str(200))  # Argon2id. 미설정이면 NULL
    pw_type = req(Code)  # 1502
    pw_changed_at = opt(DT)
    use_from = opt(D)
    use_to = opt(D)
    fail_count = req(SmallInt, default=0)  # tinyint
    last_login_at = opt(DT)
    mfa_enrolled_at = opt(DT)
    auth_review_yn = flag()
    auth_review_reason = opt(NStr(200))
    created_kind = req(Str(4))  # 자동 · 수동 · 시스템
    is_super = flag()  # gwadmin만
    is_system = flag()  # SYSTEM·SYSTEM-ERP·gwadmin
    can_login = flag(True)  # SYSTEM·SYSTEM-ERP는 0


class SyPwHistory(Base, AuditMixin):
    """비밀번호 이력(재사용 제한 검사용)."""

    __tablename__ = "sy_pw_history"
    user_seq = pk(Int)
    serl = pk(Int)
    pw_hash = req(Str(200))
    changed_at = req(DT)


class SyPwSetupToken(Base, AuditMixin):
    """비밀번호 설정 링크. 토큰 원문은 두지 않고 SHA-256만 둔다."""

    __tablename__ = "sy_pw_setup_token"
    token_hash = pk(Char(64))
    user_seq = req(Int)
    purpose = req(Str(4))  # 첫설정 · 찾기 · 초기화
    sent_to = req(Str(100))  # 가린 주소
    requested_at = req(DT)
    requested_ip = req(Str(45))
    requested_by = opt(Int)  # 시스템관리자가 보냈으면 그 사람
    expires_at = req(DT)
    used_at = opt(DT)
    used_ip = opt(Str(45))


class SyMfaChallenge(Base, AuditMixin):
    """2단계 인증번호. 원문은 두지 않고 해시만 둔다."""

    __tablename__ = "sy_mfa_challenge"
    challenge_seq = pk(Int, auto=True)
    user_seq = req(Int)
    purpose = req(Str(4))  # 로그인 · 재확인
    method = req(Code)  # 1505
    code_hash = req(Char(64))  # SHA-256
    sent_to = req(Str(100))  # 가린 주소
    expires_at = req(DT)
    try_count = req(SmallInt, default=0)
    used_at = opt(DT)


class SyLoginPolicy(Base, AuditMixin):
    """로그인 정책(한 줄). 설계서는 키를 적지 않았다: `policy_seq`(항상 1)를 기본 키로 둔다. 값은 seed가 채운다."""

    __tablename__ = "sy_login_policy"
    __change_log__ = True
    policy_seq = pk(Int)
    pw_min_len = req(SmallInt)
    pw_repeat_limit = req(SmallInt)
    req_digit = flag()
    req_upper = flag()
    req_lower = flag()
    req_special = flag()
    pw_valid_days = req(SmallInt)
    fail_limit = req(SmallInt)
    reuse_limit = req(SmallInt)
    session_timeout_min = req(SmallInt)
    lock_screen_min = req(SmallInt)
    dormant_days = req(SmallInt)
    mfa_use = flag()
    mfa_target = req(Str(10))  # admin · all · listed
    mfa_methods = req(Str(50))  # 1505 코드를 쉼표로
    mfa_code_len = req(SmallInt)  # tinyint
    mfa_code_valid_min = req(SmallInt)  # tinyint
    mfa_fail_limit = req(SmallInt)  # tinyint


class SySession(Base, AuditMixin):
    """세션. 토큰 원문은 두지 않고 SHA-256만 둔다."""

    __tablename__ = "sy_session"
    session_hash = pk(Char(64))
    user_seq = req(Int)
    issued_at = req(DT)
    last_access_at = req(DT)
    client_ip = req(Str(45))
    user_agent = req(NStr(300))
    mfa_at = opt(DT)  # 2단계 인증을 마친 때
    ended_at = opt(DT)
    end_kind = opt(Code)  # 1504


# ---------------------------------------------------------------- 6.3 권한


class SyUserGroup(Base, AuditMixin):
    __tablename__ = "sy_user_group"
    group_seq = pk(Int, auto=True)
    group_cd = req(Str(20), unique=True)  # GENERAL · APPRADMIN · SYSADMIN · AUDIT 등
    group_name = req(NStr(50))
    mfa_required = flag()
    exclusive_with = opt(Str(100))  # 함께 들 수 없는 그룹코드를 쉼표로
    is_auto = flag()  # GENERAL만. 계정이 있는 재직 내부사원 모두
    is_system = flag()  # 지우거나 이름을 바꿀 수 없다
    sort_order = req(Int, default=0)
    remark = opt(NStr(200))


class SyUserGroupMember(Base, AuditMixin):
    """그룹 구성원은 계정(`user_seq`) 단위다. 설계서가 `created_by`·`created_at`을 따로 적었으나 공통 칸과 같다."""

    __tablename__ = "sy_user_group_member"
    group_seq = pk(Int)
    user_seq = pk(Int)
    reason = opt(NStr(200))  # 추가 사유


class SyProcMenu(Base, AuditMixin):
    """메뉴 묶음. 그룹웨어에서는 `설정` 탭의 묶음과 상단 탭이다(그림 요소 테이블은 두지 않는다)."""

    __tablename__ = "sy_proc_menu"
    proc_menu_seq = pk(Int, auto=True)
    proc_menu_cd = req(Str(20), unique=True)
    proc_menu_name = req(NStr(100))
    owner_doc = req(Char(2))
    sort_order = req(Int, default=0)
    use_yn = flag(True)


class SyProgram(Base, AuditMixin):
    """화면. 01-01·01-05처럼 메뉴 밖 화면은 `proc_menu_seq`를 비운다."""

    __tablename__ = "sy_program"
    program_seq = pk(Int, auto=True)
    program_id = req(Str(20), unique=True)  # 01-07, 02-05 …(개요 2.2절)
    program_name = req(NStr(100))
    proc_menu_seq = opt(Int)
    screen_kind = req(Code)  # 1510
    owner_doc = req(Char(2))
    route = req(Str(100))  # 프런트엔드 경로
    api_prefix = req(Str(100))  # 화면 API 주소 앞부분
    all_staff = flag()  # 1이면 모든 재직 사원이 연다(화면 권한 판정을 하지 않는다)
    phase = req(SmallInt, default=1)  # tinyint. 1·2차
    use_yn = flag(True)


class SyGroupMenuAuth(Base, AuditMixin):
    """그룹별 묶음 권한. 행이 있으면 부여."""

    __tablename__ = "sy_group_menu_auth"
    group_seq = pk(Int)
    proc_menu_seq = pk(Int)
    can_rw = flag()
    can_read = flag()
    can_excel = flag()
    can_print = flag()


class SyProgExcept(Base, AuditMixin):
    """예외 권한. `group_seq`(그룹 예외) / `user_seq`(사용자 예외) 둘 중 하나."""

    __tablename__ = "sy_prog_except"
    __table_args__ = (UniqueConstraint("program_seq", "group_seq", "user_seq"),)
    except_seq = pk(Int, auto=True)
    program_seq = req(Int)
    group_seq = opt(Int)
    user_seq = opt(Int)
    can_rw = flag()
    can_read = flag()
    can_excel = flag()
    can_print = flag()


class SyFunc(Base, AuditMixin):
    __tablename__ = "sy_func"
    func_seq = pk(Int, auto=True)
    func_cd = req(Str(30), unique=True)  # 예 IF.RESEND
    func_name = req(NStr(50))
    program_seq = opt(Int)
    owner_doc = req(Char(2))
    use_yn = flag(True)  # 끄면 화면 권한만으로
    remark = opt(NStr(200))


class SyGroupFuncAuth(Base, AuditMixin):
    """그룹별 기능 권한. 행이 있으면 허용."""

    __tablename__ = "sy_group_func_auth"
    group_seq = pk(Int)
    func_seq = pk(Int)


class SyGradeClearance(Base, AuditMixin):
    """등급 열람 자격. 사람(사번)에 준다(계정이 바뀌어도 이어지게)."""

    __tablename__ = "sy_grade_clearance"
    __table_args__ = (Index("ix_sy_grade_clearance_emp_grade_valid", "emp_seq", "sec_grade", "valid_to"),)
    clr_seq = pk(Int, auto=True)
    emp_seq = req(Int)  # og_emp
    sec_grade = req(Code)  # 1508. 1차는 통제기술만
    valid_from = req(D)
    valid_to = req(D)  # valid_to <= valid_from + 1년
    reason = req(NStr(200))
    granted_by = req(Int)
    granted_at = req(DT)
    revoked_by = opt(Int)
    revoked_at = opt(DT)
    revoke_reason = opt(NStr(200))


# ---------------------------------------------------------------- 6.5 코드·채번·환경설정·바로가기·예약 작업


class SyCodeMajor(Base, AuditMixin):
    """코드 대분류. 그룹웨어 대분류는 문서번호 + 5 + 2자리, ERP 대분류는 ERP 값 그대로(3.1절)."""

    __tablename__ = "sy_code_major"
    __change_log__ = True
    major_cd = pk(Char(4))
    major_name = req(NStr(50))
    code_owner = req(Str(3))  # GW · ERP
    owner_doc = req(Char(2))
    is_fixed = flag()
    attr1_name = opt(NStr(30))
    attr2_name = opt(NStr(30))
    attr3_name = opt(NStr(30))
    attr4_name = opt(NStr(30))
    attr5_name = opt(NStr(30))
    attr1_type = opt(Str(10))  # check · text · number · code
    attr2_type = opt(Str(10))
    attr3_type = opt(Str(10))
    attr4_type = opt(Str(10))
    attr5_type = opt(Str(10))
    attr1_ref = opt(Char(4))
    attr2_ref = opt(Char(4))
    attr3_ref = opt(Char(4))
    attr4_ref = opt(Char(4))
    attr5_ref = opt(Char(4))
    sort_order = req(Int, default=0)
    remark = opt(NStr(200))
    erp_changed_at = opt(DT)  # ERP 대분류만


class SyCode(Base, AuditMixin):
    """코드 소분류. 공용 `codes.code(major, name)`이 읽는다."""

    __tablename__ = "sy_code"
    __change_log__ = True
    code_cd = pk(Code)  # 대분류 4 + 순번 3
    major_cd = req(Char(4))
    code_name = req(NStr(50))
    sort_order = req(Int, default=0)
    use_yn = flag(True)
    attr1 = opt(NStr(100))
    attr2 = opt(NStr(100))
    attr3 = opt(NStr(100))
    attr4 = opt(NStr(100))
    attr5 = opt(NStr(100))
    remark = opt(NStr(200))
    erp_changed_at = opt(DT)  # ERP 코드만
    if_request_id = opt(Char(36))


class SyExtKeyRule(Base, AuditMixin):
    """채번 규칙. (C)단위(`unit_c`)가 없고 `max_len`이 있다(MES 01과 다름, 6.5절)."""

    __tablename__ = "sy_ext_key_rule"
    __change_log__ = True
    rule_seq = pk(Int, auto=True)
    rule_cd = req(Str(30), unique=True)  # 대상 문서. AP_DOC_ID 등
    rule_name = req(NStr(50))
    owner_doc = req(Char(2))
    auto_yn = flag(True)
    pattern = req(Str(50))  # GW(A)-(B)
    date_kind = req(Str(8))  # (A)년월일구분. YYYYMMDD·YYYY 등 글(코드값이 아니다)
    serial_len = req(SmallInt)  # (B)일련번호자릿수. tinyint
    parent_desc = opt(NStr(100))  # (P)의 뜻
    max_len = opt(SmallInt)  # tinyint. 만든 번호의 최대 길이
    sample = req(Str(50))
    remark = opt(NStr(200))


class SyExtKeySeq(Base, AuditMixin):
    """채번 현재값. `stem` = 구성정의에서 (B)만 비운 실제 문자열. MES 01의 `unit_key`가 없다."""

    __tablename__ = "sy_ext_key_seq"
    rule_seq = pk(Int)
    stem = pk(Str(60))
    last_serial = req(Int, default=0)
    updated_at = req(DT)


class SyEnv(Base, AuditMixin):
    __tablename__ = "sy_env"
    __change_log__ = True
    env_seq = pk(Int, auto=True)
    env_node = req(NStr(100))
    env_key = req(Str(50), unique=True)
    env_name = req(NStr(100))
    value_type = req(Str(10))  # check · number · text · code · time · secret
    env_value = req(NStr(500), default="")  # secret은 암호화해 둔다
    description = req(NStr(500), default="")
    owner_doc = req(Char(2))
    sort_order = req(Int, default=0)


class SyShortcut(Base, AuditMixin):
    """바로가기. `https://`만(5.16절)."""

    __tablename__ = "sy_shortcut"
    __change_log__ = True
    shortcut_seq = pk(Int, auto=True)
    kind = req(Code)  # 1527 시스템 · 선택
    label = req(NStr(10))
    url = req(Str(300))
    sort_order = req(Int, default=0)
    new_tab_yn = flag(True)
    use_yn = flag(True)
    remark = opt(NStr(200))


class SyUserShortcut(Base, AuditMixin):
    """사원이 붙인 선택 링크. `kind`가 선택인 바로가기만 가리킨다."""

    __tablename__ = "sy_user_shortcut"
    user_seq = pk(Int)
    shortcut_seq = pk(Int)
    sort_order = req(Int, default=0)


class SyJob(Base, AuditMixin):
    __tablename__ = "sy_job"
    __change_log__ = True
    job_seq = pk(Int, auto=True)
    job_name = req(NStr(50))  # 예약명
    task_name = req(Str(50), unique=True)  # @job으로 등록된 처리 키
    owner_doc = req(Char(2))
    job_kind = req(Code)  # 1519
    run_time = opt(TimeOfDay)
    run_weekday = opt(SmallInt)  # tinyint
    run_day = opt(SmallInt)  # tinyint
    interval_min = opt(Int)
    prereq_tasks = opt(Str(200))  # 선행 작업. 쉼표로
    wait_max_min = req(Int, default=60)
    timeout_action = req(Str(10), default="실행")  # 실행 · 건너뜀
    skip_weekend = flag()  # 주말 건너뜀(리마인더·일일 알림은 영업일에만)
    use_yn = flag(True)
    next_run_at = opt(DT)
    locked_until = opt(DT)
    last_run_seq = opt(BigId)
    remark = opt(NStr(200))


class SyJobRun(Base, AuditMixin):
    __tablename__ = "sy_job_run"
    run_seq = pk(BigId, auto=True)
    job_seq = req(Int)
    run_kind = req(Code)  # 1520
    run_by = opt(Int)
    base_date = req(D)
    started_at = req(DT)
    ended_at = opt(DT)
    wait_min = req(Int, default=0)
    agent_result = opt(Code)  # 1517
    agent_detail = opt(NStr(2000))
    gw_result = opt(Code)  # 1517. 공용 패키지의 `sys_result`
    gw_detail = opt(NStr(2000))
    processed_count = req(Int, default=0)
    warn_count = req(Int, default=0)
    error_count = req(Int, default=0)


# ---------------------------------------------------------------- 6.6 첨부


class SyAttachGroup(Base, AuditMixin):
    """첨부 묶음. 업무 행은 `attach_group_seq` 한 칸만 가진다(개요 5.5절).

    `owner_doc`·`sec_grade`·`data_origin`·`retain_until`은 설계서상 필수지만, 공용 `attach.add_file`이 묶음을 만들 때
    채우지 않아 NULL을 허용한다. 그룹웨어 쪽 감싸는 처리가 채운다.
    """

    __tablename__ = "sy_attach_group"
    attach_group_seq = pk(Int, auto=True)
    owner_doc = opt(Char(2))
    src_table = opt(Str(50))  # 처음 묶음을 만든 테이블
    src_seq = opt(BigId)
    sec_grade = opt(Code)  # 1508. 파일 등급 중 가장 높은 것 이상. 낮출 수 없다
    data_origin = opt(Code)  # 1509
    retain_until = opt(D)  # 만든 날 + att.retain_years. 늘리기만 한다
    retain_reason = opt(NStr(200))


class SyAttachFile(Base, AuditMixin):
    __tablename__ = "sy_attach_file"
    attach_group_seq = pk(Int)
    serl = pk(Int)
    file_name = req(NStr(200))
    file_size = req(BigId)  # 바이트
    content_type = opt(Str(100))  # 공용 add_file이 비울 수 있다
    storage_key = opt(Str(200))  # 저장소 안의 경로(무작위). ERP 사본은 받기 전까지 NULL
    file_hash = opt(Char(64))  # SHA-256
    sec_grade = req(Code)  # 1508
    data_origin = req(Code)  # 1509
    src_kind = opt(Code)  # 1512. 공용 add_file이 채우지 않아 NULL 허용
    erp_file_ref = opt(NStr(300))
    erp_hash = opt(Char(64))
    erp_size = opt(BigId)
    fetch_status = opt(Str(4))  # 대기 · 완료 · 실패 (ERP 사본만)
    fetch_try = opt(SmallInt)  # tinyint
    fetch_error = opt(NStr(500))
    is_deleted = flag()
    deleted_by = opt(Int)
    deleted_at = opt(DT)
    delete_reason = opt(NStr(200))


class SyAttachViewLog(Base, AuditMixin):
    """첨부 열람 기록(꺼내기만 남긴다)."""

    __tablename__ = "sy_attach_view_log"
    view_seq = pk(BigId, auto=True)
    viewed_at = req(DT)
    user_seq = req(Int)
    attach_group_seq = req(Int)
    serl = req(Int)
    sec_grade = req(Code)  # 그때의 등급
    result = req(Code)  # 1513
    deny_reason = opt(NStr(200))
    ctx_ref = opt(NStr(100))  # 부른 쪽이 넘긴 맥락(예 결재 문서 ID)
    client_ip = req(Str(45))


# ---------------------------------------------------------------- 6.7 기록·보관


class SyLoginLog(Base, AuditMixin):
    __tablename__ = "sy_login_log"
    log_seq = pk(BigId, auto=True)
    login_at = req(DT)
    input_user_id = req(Str(50))
    user_seq = opt(Int)
    client_ip = req(Str(45))
    user_agent = req(NStr(300))
    result = req(Code)  # 1503
    mfa_method = opt(Code)  # 1505
    session_hash = opt(Char(64))
    logout_at = opt(DT)
    logout_kind = opt(Code)  # 1504


class SyProgUseLog(Base, AuditMixin):
    """프로그램 사용 기록. `@screen`이 남긴다(7.16절)."""

    __tablename__ = "sy_prog_use_log"
    log_seq = pk(BigId, auto=True)
    used_at = req(DT)
    user_seq = req(Int)
    program_seq = req(Int)
    action = req(Code)  # 1511
    row_count = req(Int, default=0)
    params_summary = req(NStr(500), default="")  # 개인 정보는 넣지 않는다
    client_ip = req(Str(45))


class SyAccountChangeLog(Base, AuditMixin):
    """계정 변경 기록. 비밀번호·토큰·키는 `detail`에 넣지 않는다."""

    __tablename__ = "sy_account_change_log"
    log_seq = pk(BigId, auto=True)
    work_at = req(DT)
    actor_user_seq = opt(Int)  # NULL = 시스템
    work_kind = req(Code)  # 1506
    target_kind = req(Str(10))  # 사용자 · 연동계정
    target_seq = req(Int)
    program_seq = opt(Int)
    client_ip = req(Str(45))
    detail = req(NText)  # 변경 내용 JSON


class SyAuthChangeLog(Base, AuditMixin):
    __tablename__ = "sy_auth_change_log"
    log_seq = pk(BigId, auto=True)
    work_at = req(DT)
    actor_user_seq = req(Int)  # 퇴직 수신이 한 일은 `SYSTEM-ERP` 계정의 user_seq
    work_kind = req(Str(4))  # 추가 · 수정 · 삭제
    auth_set_kind = req(Code)  # 1507
    group_seq = opt(Int)
    target_user_seq = opt(Int)
    target_emp_seq = opt(Int)  # 등급 자격
    proc_menu_seq = opt(Int)
    program_seq = opt(Int)
    func_seq = opt(Int)
    sec_grade = opt(Code)
    can_rw = opt(Bit)  # 변경 후
    can_read = opt(Bit)
    can_excel = opt(Bit)
    can_print = opt(Bit)
    detail = req(NText)  # 변경 전·후
    client_ip = req(Str(45))


class SyDataChangeLog(Base, AuditMixin):
    """데이터 변경 기록. 공용 저장 처리가 같은 트랜잭션에서 남긴다(7.16절). 공용 바인딩 `data_change_log`."""

    __tablename__ = "sy_data_change_log"
    log_seq = pk(BigId, auto=True)
    table_name = req(Str(50))
    row_key = req(NStr(100))
    work_kind = req(Str(10))  # 추가·수정·삭제·연동재처리 등
    changes = req(NText)  # JSON: 항목, 변경 전, 변경 후
    actor_kind = req(Str(4))  # 사용자 · 연동 · 시스템
    actor_user_seq = opt(Int)
    actor_label = opt(NStr(80))  # 당시 이름 또는 연동:계정ID. 공용 audit이 문맥에 없으면 NULL을 넣을 수 있다
    program_seq = opt(Int)


class SyRetention(Base, AuditMixin):
    """보관 기간. 02~04의 기록도 같은 표에 행으로 넣는다(6.7절)."""

    __tablename__ = "sy_retention"
    __change_log__ = True
    ret_seq = pk(Int, auto=True)
    target_cd = req(Code, unique=True)  # 1528
    table_name = req(Str(200))  # 화면 표시용. 한 대상에 여럿이면 쉼표로
    date_column = req(Str(50))  # 기간을 재는 컬럼
    owner_doc = req(Char(2))
    keep_value = opt(Int)  # NULL = 정리 안 함
    keep_unit = req(Str(2))  # 일 · 월 · 년
    min_value = opt(Int)
    purge_kind = req(Code)  # 1529
    last_purge_at = opt(DT)
    last_purge_count = opt(Int)
