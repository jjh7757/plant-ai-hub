"""사용자·권한·POP·코드·채번·설정·예약·첨부·기록(sy) 테이블 — MES 01 6.2~6.5절. 33개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절. 모든 테이블에 있다).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(기록 테이블은 설계서가 명시, 나머지는
  seed 순서와 `reset` 때 테이블 삭제 순서를 단순하게 하려는 선택). 무결성은 각 처리가 지킨다.
- 이 파일은 01 구현 첫 단계에서 모두 만들었다. 뒤의 에이전트는 고치지 않는다(바꿀 것은 보고).
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import (
    BigId, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str, TimeOfDay,
)

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 사용자·권한


class SyUser(Base, AuditMixin):
    """관리 화면 사용자. 이메일은 `md_worker.email`을 쓴다."""

    __tablename__ = "sy_user"
    user_seq = pk(Int, auto=True)
    user_id = req(Str(50), unique=True)
    worker_seq = opt(Int)  # md_worker. 시스템 계정만 비운다
    user_status = req(Code)  # 1501
    prev_status = opt(Code)  # 휴직이 풀릴 때 되돌릴 값
    pw_hash = req(Str(200))  # Argon2id
    pw_type = req(Code)  # 1535
    pw_changed_at = req(DT)
    use_from = opt(D)
    use_to = opt(D)
    fail_count = req(SmallInt, default=0)
    last_login_at = opt(DT)
    is_super = flag()  # mesadmin만
    is_system = flag()  # SYSTEM·SYSTEM-ERP·mesadmin
    can_login = flag(True)  # SYSTEM·SYSTEM-ERP는 0
    is_deleted = flag()


class SyPwHistory(Base, AuditMixin):
    __tablename__ = "sy_pw_history"
    user_seq = pk(Int)
    serl = pk(Int)
    pw_hash = req(Str(200))
    changed_at = req(DT)


class SyLoginPolicy(Base, AuditMixin):
    """로그인 정책(한 줄). 설계서는 키를 적지 않았다: `policy_seq`(항상 1)를 기본 키로 둔다."""

    __tablename__ = "sy_login_policy"
    policy_seq = pk(Int)
    pw_min_len = req(SmallInt, default=9)
    pw_repeat_limit = req(SmallInt, default=3)
    req_digit = flag(True)
    req_upper = flag()
    req_lower = flag(True)
    req_special = flag(True)
    pw_valid_days = req(SmallInt, default=90)
    fail_limit = req(SmallInt, default=5)
    reuse_limit = req(SmallInt, default=3)
    session_timeout_min = req(SmallInt, default=30)
    lock_screen_min = req(SmallInt, default=15)
    dormant_days = req(SmallInt, default=90)


class SySession(Base, AuditMixin):
    """관리 화면 세션."""

    __tablename__ = "sy_session"
    session_hash = pk(Char(64))  # 토큰의 SHA-256
    user_seq = req(Int)
    issued_at = req(DT)
    last_access_at = req(DT)
    client_ip = req(Str(45))
    ended_at = opt(DT)
    end_kind = opt(Code)  # 1504


class SyUserGroup(Base, AuditMixin):
    __tablename__ = "sy_user_group"
    group_seq = pk(Int, auto=True)
    group_cd = req(Str(20), unique=True)
    group_name = req(NStr(50))
    allow_ext = flag()
    pop_group = flag()
    is_system = flag()
    sort_order = req(Int, default=0)
    remark = opt(NStr(200))


class SyUserGroupMember(Base, AuditMixin):
    """구성원은 작업자 단위다(3.5절)."""

    __tablename__ = "sy_user_group_member"
    group_seq = pk(Int)
    worker_seq = pk(Int)


class SyProcMenu(Base, AuditMixin):
    __tablename__ = "sy_proc_menu"
    proc_menu_seq = pk(Int, auto=True)
    proc_menu_cd = req(Str(20), unique=True)
    proc_menu_name = req(NStr(100))
    owner_doc = req(Char(2))
    sort_order = req(Int, default=0)
    use_yn = flag(True)


class SyProcMenuItem(Base, AuditMixin):
    """프로세스 메뉴 그림 요소. 1차는 seed, 편집은 2차(01-29)."""

    __tablename__ = "sy_proc_menu_item"
    proc_menu_seq = pk(Int)
    serl = pk(Int)
    disp_name = req(NStr(100))
    elem_kind = req(Str(10))  # 화면·판단·연결
    program_seq = opt(Int)
    target_proc_menu_seq = opt(Int)
    link_to_serl = opt(Str(50))  # 화살표가 가는 요소들
    pos_x = req(Int, default=0)
    pos_y = req(Int, default=0)
    sort_order = req(Int, default=0)


class SyProgram(Base, AuditMixin):
    """화면. 01-01·01-23처럼 메뉴 밖 화면은 `proc_menu_seq`를 비운다."""

    __tablename__ = "sy_program"
    program_seq = pk(Int, auto=True)
    program_id = req(Str(20), unique=True)  # 01-15, P01-02 …
    program_name = req(NStr(100))
    proc_menu_seq = opt(Int)
    screen_kind = req(Code)  # 1528
    owner_doc = req(Char(2))
    route = opt(Str(100))  # 설계서는 NOT NULL로 읽히지만 POP 화면 등 없는 경우를 위해 NULL 허용
    api_prefix = opt(Str(100))
    ext_access = flag()
    data_auth_kinds = opt(Str(30))  # 쉼표로: 공장, 등급
    phase = req(SmallInt, default=1)
    use_yn = flag(True)


class SyGroupMenuAuth(Base, AuditMixin):
    """그룹별 프로세스 메뉴 권한. 행이 있으면 부여."""

    __tablename__ = "sy_group_menu_auth"
    group_seq = pk(Int)
    proc_menu_seq = pk(Int)
    can_rw = flag()
    can_read = flag()
    can_excel = flag()
    can_print = flag()


class SyProgExcept(Base, AuditMixin):
    """예외 권한. `group_seq`(그룹 예외) / `worker_seq`(사용자 예외) 둘 중 하나."""

    __tablename__ = "sy_prog_except"
    __table_args__ = (UniqueConstraint("program_seq", "group_seq", "worker_seq"),)
    except_seq = pk(Int, auto=True)
    program_seq = req(Int)
    group_seq = opt(Int)
    worker_seq = opt(Int)
    can_rw = flag()
    can_read = flag()
    can_excel = flag()
    can_print = flag()


class SyFunc(Base, AuditMixin):
    __tablename__ = "sy_func"
    func_seq = pk(Int, auto=True)
    func_cd = req(Str(30), unique=True)  # SY.PIN.ISSUE, POP.LOGIN …
    func_name = req(NStr(50))
    func_kind = req(Str(4))  # SCR(관리 화면 버튼) · POP
    program_seq = opt(Int)
    owner_doc = req(Char(2))
    use_yn = flag(True)  # 끄면 화면 권한만으로 쓴다
    remark = opt(NStr(200))


class SyGroupFuncAuth(Base, AuditMixin):
    """그룹별 기능 권한. 행이 있으면 허용."""

    __tablename__ = "sy_group_func_auth"
    group_seq = pk(Int)
    func_seq = pk(Int)


class SyDataAuth(Base, AuditMixin):
    """데이터 권한. 대상은 `group_seq` / `worker_seq` 둘 중 하나."""

    __tablename__ = "sy_data_auth"
    data_auth_seq = pk(Int, auto=True)
    auth_kind = req(Code)  # 1527 공장·등급
    group_seq = opt(Int)
    worker_seq = opt(Int)
    plant_seq = opt(Int)  # 공장 종류. NULL이면 전체
    can_read = flag()
    can_write = flag()
    max_grade = opt(Code)  # 등급 종류: 열람 상한 등급(1511)
    remark = opt(NStr(200))


# ---------------------------------------------------------------- 6.3 POP 단말·PIN·세션


class SyPopTerminal(Base, AuditMixin):
    __tablename__ = "sy_pop_terminal"
    term_seq = pk(Int, auto=True)
    term_no = req(Str(20), unique=True)  # POP-P1-005
    term_name = req(NStr(50))
    plant_seq = req(Int)
    crew_seq = req(Int)  # 단말 하나는 작업반 하나
    location = opt(NStr(100))
    status = req(Code)  # 1505
    enroll_code_hash = opt(Char(64))
    enroll_expires_at = opt(DT)
    term_key_hash = opt(Char(64))
    key_issued_at = opt(DT)
    key_expires_at = opt(DT)
    ip_cidr = opt(Str(43))
    last_seen_at = opt(DT)
    last_ip = opt(Str(45))
    label_printer = opt(NStr(100))
    remark = opt(NStr(200))


class SyWorkerPin(Base, AuditMixin):
    """작업자 PIN. 수신본(`md_worker`)과 나눠 둔다(수신이 덮어쓰지 않게)."""

    __tablename__ = "sy_worker_pin"
    worker_seq = pk(Int)
    pin_hash = req(Str(200))  # Argon2id
    pin_type = req(Code)  # 1535
    fail_count = req(SmallInt, default=0)
    locked_at = opt(DT)
    issued_by = req(Int)
    issued_at = req(DT)
    changed_at = opt(DT)
    unlock_by = opt(Int)
    unlock_at = opt(DT)
    pin_history = req(Str(800), default="")  # 최근 PIN 해시 3개


class SyPopSession(Base, AuditMixin):
    __tablename__ = "sy_pop_session"
    __table_args__ = (
        Index("ix_sy_pop_session_term_ended", "term_seq", "ended_at"),  # 단말의 현재 세션
        Index("ix_sy_pop_session_worker_ended", "worker_seq", "ended_at"),  # 작업자의 열린 세션
    )
    pop_session_hash = pk(Char(64))
    term_seq = req(Int)
    worker_seq = req(Int)
    login_at = req(DT)
    last_input_at = req(DT)
    other_crew = flag()
    ended_at = opt(DT)
    end_kind = opt(Code)  # 1504
    ended_by = opt(Int)


# ---------------------------------------------------------------- 6.4 코드·채번·환경설정·예약 작업


class SyCodeMajor(Base, AuditMixin):
    """코드 대분류. MES 대분류는 문서번호 + 5 + 2자리, ERP 대분류는 ERP 값 그대로."""

    __tablename__ = "sy_code_major"
    __change_log__ = True
    major_cd = pk(Char(4))
    major_name = req(NStr(50))
    code_owner = req(Str(3))  # MES · ERP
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
    """채번 규칙. `(A)`~`(C)`, `(P)`는 7.7절."""

    __tablename__ = "sy_ext_key_rule"
    __change_log__ = True
    rule_seq = pk(Int, auto=True)
    rule_cd = req(Str(30), unique=True)  # PP_RESULT 등
    rule_name = req(NStr(50))
    owner_doc = req(Char(2))
    auto_yn = flag(True)
    pattern = req(Str(50))  # QI-(A)-(B)
    date_kind = req(Str(8))  # YYYYMMDD·YYMMDD·YYYY·없음 (코드값이 아니라 글)
    serial_len = req(SmallInt, default=4)  # 0이면 (B) 없음
    unit_c = opt(Str(10))  # (C)단위: 공장
    parent_desc = opt(NStr(100))  # (P)의 뜻
    sample = req(Str(50))
    remark = opt(NStr(200))


class SyExtKeySeq(Base, AuditMixin):
    """채번 현재값. `stem` = 구성정의에서 (B)만 비운 실제 문자열, `unit_key` = (C)의 공장 코드(없으면 빈 문자)."""

    __tablename__ = "sy_ext_key_seq"
    rule_seq = pk(Int)
    stem = pk(Str(60))
    unit_key = pk(Str(50))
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


class SyJob(Base, AuditMixin):
    __tablename__ = "sy_job"
    __change_log__ = True
    # 실행기가 매번 바꾸는 칸은 데이터 변경 기록에 남기지 않는다(01-26의 사람 변경만 남게. 2026-12-09)
    __change_log_exclude__ = {"next_run_at", "locked_until", "last_run_seq"}
    job_seq = pk(Int, auto=True)
    job_name = req(NStr(50))
    task_name = req(Str(50), unique=True)  # @job으로 등록된 처리 키
    owner_doc = req(Char(2))
    job_kind = req(Code)  # 1520
    run_time = opt(TimeOfDay)
    run_weekday = opt(SmallInt)
    run_day = opt(SmallInt)
    interval_min = opt(Int)
    prereq_tasks = opt(Str(200))  # 쉼표로. 모두 오늘 끝나야 시작(4.8절)
    wait_max_min = req(Int, default=60)
    timeout_action = req(Str(10), default="실행")  # 실행 · 건너뜀
    use_yn = flag(True)
    next_run_at = opt(DT)  # 새로 넣은 작업은 실행기가 처음 한 번 채운다
    locked_until = opt(DT)
    last_run_seq = opt(BigId)
    remark = opt(NStr(200))


class SyJobRun(Base, AuditMixin):
    __tablename__ = "sy_job_run"
    run_seq = pk(BigId, auto=True)
    job_seq = req(Int)
    run_kind = req(Code)  # 1521
    run_by = opt(Int)
    base_date = req(D)
    started_at = req(DT)
    ended_at = opt(DT)
    wait_min = req(Int, default=0)  # 선행 대기
    agent_result = opt(Code)  # 1519
    agent_detail = opt(NStr(2000))
    mes_result = opt(Code)  # 1519
    mes_detail = opt(NStr(2000))
    processed_count = req(Int, default=0)
    warn_count = req(Int, default=0)
    error_count = req(Int, default=0)


# ---------------------------------------------------------------- 6.5 첨부·기록


class SyAttachGroup(Base, AuditMixin):
    """첨부 묶음. 업무 행은 `attach_group_seq` 한 칸만 가진다.

    `owner_doc`·`sec_grade`·`data_origin`·`retain_until`은 필수다(6.5절). 묶음은 `attach_new_group`·`attach_put`이
    네 칸을 채워 먼저 만들고, 공용 `attach.add_file`을 묶음 없이 부르지 않는다.
    """

    __tablename__ = "sy_attach_group"
    attach_group_seq = pk(Int, auto=True)
    owner_doc = req(Char(2))
    src_table = opt(Str(50))  # 처음 묶음을 만든 테이블
    src_seq = opt(BigId)
    sec_grade = req(Code)  # 파일 등급 중 가장 높은 것 이상. 낮출 수 없다
    data_origin = req(Code)
    retain_until = req(D)  # 만든 날 + att.retain_years. 늘리기만 한다
    retain_reason = opt(NStr(200))


class SyAttachFile(Base, AuditMixin):
    __tablename__ = "sy_attach_file"
    attach_group_seq = pk(Int)
    serl = pk(Int)
    file_name = req(NStr(200))
    file_size = req(BigId)
    content_type = opt(Str(100))
    storage_key = req(Str(200))  # 저장소 안의 경로(무작위)
    file_hash = req(Char(64))  # SHA-256
    page_count = opt(Int)
    sec_grade = req(Code)
    data_origin = req(Code)
    src_kind = opt(Code)  # 1515. 공용 add_file이 채우지 않아 NULL 허용
    erp_file_ref = opt(NStr(300))
    erp_hash = opt(Char(64))
    erp_size = opt(BigId)
    fetch_status = opt(Str(4))  # 대기 · 완료 · 실패 (ERP 사본만)
    fetch_try = opt(SmallInt)
    fetch_error = opt(NStr(500))
    is_deleted = flag()
    deleted_by = opt(Int)
    deleted_at = opt(DT)
    delete_reason = opt(NStr(200))


class SyLoginLog(Base, AuditMixin):
    """관리 화면 로그인 기록."""

    __tablename__ = "sy_login_log"
    log_seq = pk(BigId, auto=True)
    login_at = req(DT)
    input_user_id = req(Str(50))
    user_seq = opt(Int)
    client_ip = req(Str(45))
    user_agent = req(NStr(300), default="")
    result = req(Code)  # 1502
    session_hash = opt(Char(64))
    logout_at = opt(DT)
    logout_kind = opt(Code)  # 1504


class SyPopLoginLog(Base, AuditMixin):
    __tablename__ = "sy_pop_login_log"
    log_seq = pk(BigId, auto=True)
    attempt_at = req(DT)
    term_seq = opt(Int)  # 등록되지 않은 기기면 NULL
    crew_seq = opt(Int)
    input_emp_no = req(Str(20))  # 없는 사번도 그대로
    worker_seq = opt(Int)
    result = req(Code)  # 1503
    other_crew = flag()
    client_ip = req(Str(45))
    pop_session_hash = opt(Char(64))
    logout_at = opt(DT)
    logout_kind = opt(Code)  # 1504


class SyProgUseLog(Base, AuditMixin):
    """프로그램 사용 기록. 화면 API의 `@screen`과 POP의 `@pop_api`가 남긴다."""

    __tablename__ = "sy_prog_use_log"
    log_seq = pk(BigId, auto=True)
    used_at = req(DT)
    channel = req(Code)  # 1514
    user_seq = opt(Int)
    worker_seq = opt(Int)
    term_seq = opt(Int)
    program_seq = req(Int)
    action = req(Code)  # 1529
    row_count = req(Int, default=0)
    params_summary = req(NStr(500), default="")  # 개인 정보는 넣지 않는다
    client_ip = req(Str(45))


class SyAccountChangeLog(Base, AuditMixin):
    """계정 변경 기록. 비밀번호·PIN·키는 `detail`에 넣지 않는다."""

    __tablename__ = "sy_account_change_log"
    log_seq = pk(BigId, auto=True)
    work_at = req(DT)
    actor_user_seq = opt(Int)  # NULL = 시스템
    actor_worker_seq = opt(Int)  # POP에서 반장이 한 일
    work_kind = req(Code)  # 1530
    target_kind = req(Str(10))  # 사용자 · 작업자 · 단말 · 연동계정
    target_seq = req(Int)
    program_seq = opt(Int)  # 연동 수신(퇴직·휴직)·예약 작업이 바꾼 계정은 화면이 없다(2026-12-09 NULL 허용)
    client_ip = req(Str(45))
    detail = req(NText)  # 변경 내용 JSON


class SyAuthChangeLog(Base, AuditMixin):
    __tablename__ = "sy_auth_change_log"
    log_seq = pk(BigId, auto=True)
    work_at = req(DT)
    actor_user_seq = req(Int)
    work_kind = req(Str(4))  # 추가 · 수정 · 삭제
    auth_set_kind = req(Code)  # 1531
    group_seq = opt(Int)
    target_worker_seq = opt(Int)
    proc_menu_seq = opt(Int)
    program_seq = opt(Int)  # 대상 화면
    func_seq = opt(Int)
    can_rw = opt(Bit)  # 변경 후
    can_read = opt(Bit)
    can_excel = opt(Bit)
    can_print = opt(Bit)
    detail = req(NText)  # 변경 전·후, 데이터 권한 값
    client_ip = req(Str(45))


class SyDataChangeLog(Base, AuditMixin):
    """데이터 변경 기록. 공용 패키지의 저장 처리가 같은 트랜잭션에서 남긴다(7.15절). 공용 바인딩 `data_change_log`."""

    __tablename__ = "sy_data_change_log"
    log_seq = pk(BigId, auto=True)
    table_name = req(Str(50))
    row_key = req(NStr(100))
    work_kind = req(Str(10))  # 추가·수정·삭제·승인·폐지·연동재처리 등
    changes = req(NText)  # JSON: 항목, 변경 전, 변경 후
    actor_kind = req(Str(4))  # 사용자 · 연동 · 시스템
    actor_user_seq = opt(Int)
    actor_label = opt(NStr(80))  # 당시 이름 또는 연동:계정ID
    program_seq = opt(Int)


class SyDocViewLog(Base, AuditMixin):
    """문서 열람 기록."""

    __tablename__ = "sy_doc_view_log"
    view_seq = pk(BigId, auto=True)
    viewed_at = req(DT)
    channel = req(Code)  # 1514
    user_seq = opt(Int)  # 관리 화면
    worker_seq = req(Int)  # 관리 화면 사용자도 그 작업자
    term_seq = opt(Int)  # POP
    doc_kind = opt(Code)  # 1509. 일반 첨부는 NULL
    doc_table = req(Str(50))  # md_std_doc_rev · md_drawing_rev 또는 첨부의 원천 테이블
    doc_rev_seq = opt(Int)
    attach_group_seq = req(Int)
    serl = req(Int)
    sec_grade = req(Code)  # 그때의 등급
    result = req(Code)  # 1513
    deny_reason = opt(NStr(200))
    pages_viewed = opt(Str(200))  # 닫을 때 갱신
    watermark_text = opt(NStr(200))
    foreman_worker_seq = opt(Int)  # 발췌본: 확인한 반장
    ctx_ref = opt(NStr(100))  # 여는 쪽이 넘긴 작업지시번호·검사번호 등
    client_ip = req(Str(45))
