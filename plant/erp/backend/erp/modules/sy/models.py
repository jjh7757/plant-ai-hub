"""운영(sy) 테이블 — ERP 01 6.1·6.3~6.6·6.8~6.10절.

다른 모듈 문서가 소유하는 테이블(코스트센터, 계정과목 …)을 가리키는 칸은 정수 칸으로만 두고 외래 키를 걸지 않는다.
이 파일은 ERP 01 구현 첫 단계에서 모두 만들었다. 뒤의 모듈 에이전트는 고치지 않는다(바꿀 것은 보고).
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin, CreatedByMixin, CreatedMixin
from plant_common.db.types import (
    BigId, Bin, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str, TimeOfDay,
)

from ...db import Base

# ---------------------------------------------------------------- 6.1 전사정보


class SyCompany(Base, AuditMixin):
    """법인. 회사 이름은 seed의 이 행 한 곳에서만 정한다(구현 공통 지시 4.8)."""

    __tablename__ = "sy_company"
    company_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    company_name: Mapped[str] = mapped_column(NStr(100))
    company_name_en: Mapped[str | None] = mapped_column(NStr(100))
    ceo_name: Mapped[str | None] = mapped_column(NStr(50))
    corp_reg_no: Mapped[str | None] = mapped_column(Str(13))
    base_currency: Mapped[str | None] = mapped_column(Char(3))
    fiscal_start_month: Mapped[int | None] = mapped_column(SmallInt)
    base_lang: Mapped[str | None] = mapped_column(Str(5))
    address: Mapped[str | None] = mapped_column(NStr(200))
    tel: Mapped[str | None] = mapped_column(Str(20))


# ---------------------------------------------------------------- 6.3 사용자와 권한


class SyUser(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_user"
    __change_log__ = True
    __change_log_exclude__ = {"pw_hash", "fail_count", "last_login_at"}
    __table_args__ = (UniqueConstraint("company_seq", "user_id"),)
    user_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Str(50))
    # 사원 하나에 사용자 하나. 시스템 관리자 계정(admin)만 사원이 없다(NULL).
    emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"), unique=True)
    user_kind: Mapped[str | None] = mapped_column(Code)  # 2001
    pw_hash: Mapped[str | None] = mapped_column(Str(200))
    pw_type: Mapped[str | None] = mapped_column(Code)  # 1002
    pw_changed_at: Mapped[datetime | None] = mapped_column(DT)
    login_status: Mapped[str | None] = mapped_column(Code)  # 1001
    use_from: Mapped[date | None] = mapped_column(D)
    use_to: Mapped[date | None] = mapped_column(D)
    login_type: Mapped[str | None] = mapped_column(Code)  # 1003
    mfa_method: Mapped[str | None] = mapped_column(Code)  # 1004
    email: Mapped[str | None] = mapped_column(Str(100))
    fail_count: Mapped[int] = mapped_column(SmallInt, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DT)
    auth_review_needed: Mapped[bool] = mapped_column(Bit, default=False)
    prev_login_status: Mapped[str | None] = mapped_column(Code)  # 1001
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)


class SyPwHistory(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_pw_history"
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    pw_hash: Mapped[str] = mapped_column(Str(200))
    changed_at: Mapped[datetime | None] = mapped_column(DT)


class SyUserGroup(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_user_group"
    __change_log__ = True  # 6.0절: 권한 테이블
    __table_args__ = (UniqueConstraint("company_seq", "group_name"),)
    group_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    group_name: Mapped[str] = mapped_column(NStr(50))
    email: Mapped[str | None] = mapped_column(Str(100))
    remark: Mapped[str | None] = mapped_column(NStr(200))
    allow_ext: Mapped[bool] = mapped_column(Bit, default=False)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    sort_order: Mapped[int | None] = mapped_column(Int)


class SyUserGroupMember(Base, CompanyMixin, CreatedByMixin):
    __tablename__ = "sy_user_group_member"
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"), primary_key=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)


class SyGroupMenuAuth(Base, CompanyMixin, CreatedByMixin):
    """프로세스메뉴 그룹별권한. 행이 있으면 부여."""

    __tablename__ = "sy_group_menu_auth"
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"), primary_key=True)
    proc_menu_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_proc_menu.proc_menu_seq"), primary_key=True)


class SyGroupDetailAuth(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_group_detail_auth"
    __table_args__ = (
        ForeignKeyConstraint(["group_seq", "proc_menu_seq"],
                             ["sy_group_menu_auth.group_seq", "sy_group_menu_auth.proc_menu_seq"]),
    )
    group_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    proc_menu_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    can_rw: Mapped[bool] = mapped_column(Bit, default=False)
    can_read: Mapped[bool] = mapped_column(Bit, default=False)
    can_excel: Mapped[bool] = mapped_column(Bit, default=False)
    can_print: Mapped[bool] = mapped_column(Bit, default=False)
    can_amount: Mapped[bool] = mapped_column(Bit, default=False)


class SyGroupProgExcept(Base, CompanyMixin, AuditMixin):
    """그룹별예외권한 (화면 5.17은 2차, 판정 7.1은 1차)."""

    __tablename__ = "sy_group_prog_except"
    group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"), primary_key=True)
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"), primary_key=True)
    can_rw: Mapped[bool] = mapped_column(Bit, default=False)
    can_read: Mapped[bool] = mapped_column(Bit, default=False)
    can_excel: Mapped[bool] = mapped_column(Bit, default=False)
    can_print: Mapped[bool] = mapped_column(Bit, default=False)
    can_amount: Mapped[bool] = mapped_column(Bit, default=False)


class SyUserProgExcept(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_user_prog_except"
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"), primary_key=True)
    can_rw: Mapped[bool] = mapped_column(Bit, default=False)
    can_read: Mapped[bool] = mapped_column(Bit, default=False)
    can_excel: Mapped[bool] = mapped_column(Bit, default=False)
    can_print: Mapped[bool] = mapped_column(Bit, default=False)
    can_amount: Mapped[bool] = mapped_column(Bit, default=False)


class SyConfirmUse(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_confirm_use"
    confirm_target: Mapped[str] = mapped_column(Code, primary_key=True)  # 1020
    owner_doc: Mapped[str | None] = mapped_column(Char(2))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyConfirmAuth(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_confirm_auth"
    confirm_auth_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    confirm_target: Mapped[str] = mapped_column(Code)  # 1020
    group_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"))
    user_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    can_confirm: Mapped[bool] = mapped_column(Bit, default=False)
    can_cancel: Mapped[bool] = mapped_column(Bit, default=False)


class SyCodeAuth(Base, CompanyMixin, AuditMixin):
    """코드권한등록 (2차). 테이블만 둔다."""

    __tablename__ = "sy_code_auth"
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"), primary_key=True)
    code_auth_kind: Mapped[str] = mapped_column(Code, primary_key=True)  # 1015
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyCodeAuthGrant(Base, CompanyMixin, AuditMixin):
    """코드권한 부여 (2차). 테이블만 둔다."""

    __tablename__ = "sy_code_auth_grant"
    grant_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    code_auth_kind: Mapped[str] = mapped_column(Code)  # 1015
    group_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"))
    user_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    code_value_seq: Mapped[int | None] = mapped_column(Int)
    can_read: Mapped[bool] = mapped_column(Bit, default=False)
    can_write: Mapped[bool] = mapped_column(Bit, default=False)
    is_minus: Mapped[bool] = mapped_column(Bit, default=False)


class SyAction(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_action"
    __table_args__ = (UniqueConstraint("company_seq", "action_cd"),)
    action_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    action_cd: Mapped[str] = mapped_column(Str(30))
    action_name: Mapped[str] = mapped_column(NStr(50))
    action_kind: Mapped[str] = mapped_column(Code)  # 1026
    program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    ctrl_name: Mapped[str | None] = mapped_column(Str(50))
    owner_doc: Mapped[str | None] = mapped_column(Char(2))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyActionAuth(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_action_auth"
    action_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_action.action_seq"), primary_key=True)
    auth_serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    group_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user_group.group_seq"))
    user_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SySpecialAuth(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_special_auth"
    action_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_action.action_seq"), primary_key=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)
    grant_from: Mapped[date | None] = mapped_column(D)
    grant_to: Mapped[date | None] = mapped_column(D)
    remark: Mapped[str | None] = mapped_column(NStr(200))


# ---------------------------------------------------------------- 6.4 메뉴와 프로그램


class SyProcMenu(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_proc_menu"
    __table_args__ = (UniqueConstraint("company_seq", "proc_menu_id"),)
    proc_menu_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    proc_menu_id: Mapped[str] = mapped_column(Str(20))
    proc_menu_name: Mapped[str] = mapped_column(NStr(100))
    main_menu: Mapped[str | None] = mapped_column(Code)  # 1021
    bundle: Mapped[str | None] = mapped_column(Code)  # 1012
    lang: Mapped[str | None] = mapped_column(Str(5))
    spacing: Mapped[int | None] = mapped_column(Int)
    purpose: Mapped[str | None] = mapped_column(NStr(500))
    overview: Mapped[str | None] = mapped_column(NStr(500))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyProcMenuItem(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_proc_menu_item"
    proc_menu_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_proc_menu.proc_menu_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    disp_name: Mapped[str] = mapped_column(NStr(50))
    elem_kind: Mapped[str] = mapped_column(Code)  # 1013
    program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    target_proc_menu_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_proc_menu.proc_menu_seq"))
    tooltip: Mapped[str | None] = mapped_column(NStr(200))
    icon_name: Mapped[str | None] = mapped_column(Str(50))
    help_yn: Mapped[bool] = mapped_column(Bit, default=False)
    show_in_menu: Mapped[bool] = mapped_column(Bit, default=True)
    sort_order: Mapped[int | None] = mapped_column(Int)
    pos_x: Mapped[int | None] = mapped_column(Int)
    pos_y: Mapped[int | None] = mapped_column(Int)


class SyProcMenuLink(Base, CompanyMixin, AuditMixin):
    """그림 연결선 (2차 Editor가 쓴다)."""

    __tablename__ = "sy_proc_menu_link"
    proc_menu_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_proc_menu.proc_menu_seq"), primary_key=True)
    link_serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    from_serl: Mapped[int | None] = mapped_column(Int)
    to_serl: Mapped[int | None] = mapped_column(Int)
    label: Mapped[str | None] = mapped_column(NStr(30))
    is_dashed: Mapped[bool] = mapped_column(Bit, default=False)


class SyProgram(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_program"
    __table_args__ = (UniqueConstraint("company_seq", "program_id"),)
    program_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    program_id: Mapped[str] = mapped_column(Str(50))
    program_name: Mapped[str] = mapped_column(NStr(100))
    site_name: Mapped[str | None] = mapped_column(NStr(100))
    dict_key: Mapped[str | None] = mapped_column(Str(50))
    main_menu: Mapped[str | None] = mapped_column(Code)  # 1021
    screen_kind: Mapped[str | None] = mapped_column(Code)  # 1014
    parent_program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    node_path: Mapped[str | None] = mapped_column(NStr(200))
    route: Mapped[str | None] = mapped_column(Str(100))
    api_prefix: Mapped[str | None] = mapped_column(Str(100))
    code_auth_kinds: Mapped[str | None] = mapped_column(Str(100))
    timeout_sec: Mapped[int | None] = mapped_column(Int)
    msg_after_save: Mapped[bool] = mapped_column(Bit, default=False)
    msg_after_delete: Mapped[bool] = mapped_column(Bit, default=False)
    msg_before_save: Mapped[bool] = mapped_column(Bit, default=False)
    msg_before_delete: Mapped[bool] = mapped_column(Bit, default=False)
    msg_after_query: Mapped[bool] = mapped_column(Bit, default=False)
    ext_access: Mapped[bool] = mapped_column(Bit, default=False)
    amount_auth_yn: Mapped[bool] = mapped_column(Bit, default=False)
    phase: Mapped[int] = mapped_column(SmallInt, default=1)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyProgramCtrl(Base, CompanyMixin, AuditMixin):
    """프로그램 항목 속성 (2차). 칸 형식은 설계서에 없어 정했다."""

    __tablename__ = "sy_program_ctrl"
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    tab_kind: Mapped[str | None] = mapped_column(Str(10))
    ctrl_field: Mapped[str | None] = mapped_column(Str(50))
    ctrl_name: Mapped[str | None] = mapped_column(NStr(50))
    attr_type: Mapped[str | None] = mapped_column(Str(30))
    ctrl_value: Mapped[str | None] = mapped_column(NStr(200))
    ctrl_text: Mapped[str | None] = mapped_column(NStr(200))


class SyProgramJump(Base, CompanyMixin, AuditMixin):
    """Jump (2차). 칸 형식은 설계서에 없어 정했다."""

    __tablename__ = "sy_program_jump"
    program_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_program.program_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    event_type: Mapped[str | None] = mapped_column(Str(30))
    jump_id: Mapped[str | None] = mapped_column(Str(50))
    jump_type: Mapped[str | None] = mapped_column(Str(30))
    title: Mapped[str | None] = mapped_column(NStr(100))
    dict_key: Mapped[str | None] = mapped_column(Str(50))
    target_program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    image_name: Mapped[str | None] = mapped_column(Str(100))
    row_no: Mapped[int | None] = mapped_column(Int)
    col_no: Mapped[int | None] = mapped_column(Int)
    is_title: Mapped[bool] = mapped_column(Bit, default=False)
    visible: Mapped[bool] = mapped_column(Bit, default=True)
    disable: Mapped[bool] = mapped_column(Bit, default=False)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)


# ---------------------------------------------------------------- 6.5 코드·채번·환경설정


class SyMajorCode(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_major_code"
    __change_log__ = True
    major_cd: Mapped[str] = mapped_column(Char(4), primary_key=True)
    major_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(200))
    dict_key: Mapped[str | None] = mapped_column(Str(50))
    is_fixed: Mapped[bool] = mapped_column(Bit, default=False)
    default_minor_cd: Mapped[str | None] = mapped_column(Code)
    reg_program_variant: Mapped[str | None] = mapped_column(NStr(20))
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    attr1_name: Mapped[str | None] = mapped_column(NStr(30))
    attr2_name: Mapped[str | None] = mapped_column(NStr(30))
    attr3_name: Mapped[str | None] = mapped_column(NStr(30))
    attr4_name: Mapped[str | None] = mapped_column(NStr(30))
    attr5_name: Mapped[str | None] = mapped_column(NStr(30))
    attr1_type: Mapped[str | None] = mapped_column(Str(10))
    attr2_type: Mapped[str | None] = mapped_column(Str(10))
    attr3_type: Mapped[str | None] = mapped_column(Str(10))
    attr4_type: Mapped[str | None] = mapped_column(Str(10))
    attr5_type: Mapped[str | None] = mapped_column(Str(10))
    attr1_ref: Mapped[str | None] = mapped_column(Char(4))
    attr2_ref: Mapped[str | None] = mapped_column(Char(4))
    attr3_ref: Mapped[str | None] = mapped_column(Char(4))
    attr4_ref: Mapped[str | None] = mapped_column(Char(4))
    attr5_ref: Mapped[str | None] = mapped_column(Char(4))


class SyMinorCode(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_minor_code"
    __change_log__ = True
    minor_cd: Mapped[str] = mapped_column(Code, primary_key=True)
    major_cd: Mapped[str] = mapped_column(Char(4), ForeignKey("sy_major_code.major_cd"), index=True)
    minor_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(200))
    dict_name: Mapped[str | None] = mapped_column(NStr(50))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    attr1: Mapped[str | None] = mapped_column(NStr(100))
    attr2: Mapped[str | None] = mapped_column(NStr(100))
    attr3: Mapped[str | None] = mapped_column(NStr(100))
    attr4: Mapped[str | None] = mapped_column(NStr(100))
    attr5: Mapped[str | None] = mapped_column(NStr(100))


class SyExtKeyRule(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_ext_key_rule"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "rule_cd"),)
    rule_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    rule_cd: Mapped[str] = mapped_column(Str(30))
    rule_name: Mapped[str] = mapped_column(NStr(50))
    auto_yn: Mapped[bool] = mapped_column(Bit, default=True)
    pattern: Mapped[str] = mapped_column(Str(50))
    date_kind: Mapped[str | None] = mapped_column(Code)  # 1017
    serial_len: Mapped[int] = mapped_column(SmallInt, default=4)
    init_c: Mapped[str | None] = mapped_column(Code)  # 1016
    init_d: Mapped[str | None] = mapped_column(Code)
    init_e: Mapped[str | None] = mapped_column(Code)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyExtKeySeq(Base, CompanyMixin):
    __tablename__ = "sy_ext_key_seq"
    rule_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_ext_key_rule.rule_seq"), primary_key=True)
    stem: Mapped[str] = mapped_column(Str(50), primary_key=True)
    unit_key: Mapped[str] = mapped_column(Str(50), primary_key=True)
    last_serial: Mapped[int] = mapped_column(Int, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DT)


class SyCodeInitial(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_code_initial"
    initial_kind: Mapped[str] = mapped_column(Code, primary_key=True)  # 1016
    ref_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    initial: Mapped[str] = mapped_column(Str(5))


class SyEnv(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_env"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "env_key"),)
    env_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    env_node: Mapped[str | None] = mapped_column(NStr(100))
    env_key: Mapped[str] = mapped_column(Str(50))
    env_name: Mapped[str] = mapped_column(NStr(100))
    value_type: Mapped[str] = mapped_column(Str(10))
    env_value: Mapped[str | None] = mapped_column(NStr(500))
    description: Mapped[str | None] = mapped_column(NStr(500))
    owner_doc: Mapped[str | None] = mapped_column(Char(2))
    is_developer: Mapped[bool] = mapped_column(Bit, default=False)
    sort_order: Mapped[int | None] = mapped_column(Int)


class SyAddInfoDef(Base, CompanyMixin, AuditMixin):
    """추가정보정의 (2차). 칸 형식은 설계서에 없어 정했다."""

    __tablename__ = "sy_add_info_def"
    def_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    target_table: Mapped[str] = mapped_column(Str(50))
    target_kind: Mapped[str | None] = mapped_column(NStr(20))
    add_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)
    is_required: Mapped[bool] = mapped_column(Bit, default=False)
    input_type: Mapped[str | None] = mapped_column(Str(20))
    mask: Mapped[str | None] = mapped_column(Str(50))
    codehelp_const: Mapped[str | None] = mapped_column(Str(50))


class SyAddInfoVal(Base, CompanyMixin, AuditMixin):
    """추가정보값 (2차)."""

    __tablename__ = "sy_add_info_val"
    def_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_add_info_def.def_seq"), primary_key=True)
    row_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    add_value: Mapped[str | None] = mapped_column(NStr(200))


# ---------------------------------------------------------------- 6.6 로그인 정책과 기록


class SyLoginPolicy(Base, AuditMixin):
    """사용자로그인정책. 법인에 한 줄이라 법인 키가 기본 키다."""

    __tablename__ = "sy_login_policy"
    company_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    pw_min_len: Mapped[int] = mapped_column(SmallInt, default=9)
    pw_repeat_limit: Mapped[int] = mapped_column(SmallInt, default=3)
    req_digit: Mapped[bool] = mapped_column(Bit, default=True)
    req_upper: Mapped[bool] = mapped_column(Bit, default=False)
    req_lower: Mapped[bool] = mapped_column(Bit, default=True)
    req_special: Mapped[bool] = mapped_column(Bit, default=True)
    pw_valid_days: Mapped[int] = mapped_column(SmallInt, default=90)
    fail_limit: Mapped[int] = mapped_column(SmallInt, default=5)
    reuse_limit: Mapped[int] = mapped_column(SmallInt, default=3)
    session_timeout_min: Mapped[int] = mapped_column(SmallInt, default=30)
    lock_screen_min: Mapped[int] = mapped_column(SmallInt, default=15)
    dormant_days: Mapped[int] = mapped_column(SmallInt, default=90)
    mfa_use: Mapped[bool] = mapped_column(Bit, default=True)
    mfa_target: Mapped[str | None] = mapped_column(Str(10))  # all · ext_admin · listed
    mfa_methods: Mapped[str | None] = mapped_column(Str(50))
    mfa_code_valid_min: Mapped[int] = mapped_column(SmallInt, default=5)


class SyIpGroup(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_ip_group"
    ip_group_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    ip_group_name: Mapped[str] = mapped_column(NStr(50))
    remark: Mapped[str | None] = mapped_column(NStr(200))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class SyIpGroupCidr(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_ip_group_cidr"
    ip_group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_ip_group.ip_group_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    cidr: Mapped[str] = mapped_column(Str(43))
    remark: Mapped[str | None] = mapped_column(NStr(200))


class SyIpGroupUser(Base, CompanyMixin, CreatedByMixin):
    __tablename__ = "sy_ip_group_user"
    ip_group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_ip_group.ip_group_seq"), primary_key=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), primary_key=True)


class SySession(Base, CompanyMixin):
    __tablename__ = "sy_session"
    session_id: Mapped[str] = mapped_column(Char(64), primary_key=True)  # 세션 토큰의 SHA-256
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"), index=True)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_access_at: Mapped[datetime | None] = mapped_column(DT)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    revoked_at: Mapped[datetime | None] = mapped_column(DT)
    revoke_kind: Mapped[str | None] = mapped_column(NStr(10))  # 로그아웃·세션만료·강제


class SyMfaChallenge(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_mfa_challenge"
    challenge_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_user.user_seq"))
    method: Mapped[str | None] = mapped_column(Code)  # 1004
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
    mfa_method: Mapped[str | None] = mapped_column(Code)  # 1004
    session_id: Mapped[str | None] = mapped_column(Char(64))
    logout_at: Mapped[datetime | None] = mapped_column(DT)
    logout_kind: Mapped[str | None] = mapped_column(NStr(10))


class SyProgUseLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_prog_use_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    user_seq: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int)
    action: Mapped[str | None] = mapped_column(NStr(10))  # 열기·조회·저장·삭제·엑셀·출력·처리
    row_count: Mapped[int | None] = mapped_column(Int)
    client_ip: Mapped[str | None] = mapped_column(Str(45))


class SyAccountChangeLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_account_change_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    work_at: Mapped[datetime] = mapped_column(DT, index=True)
    worker_user_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 시스템 작업
    work_kind: Mapped[str] = mapped_column(Code)  # 1006
    target_user_seq: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int)
    client_ip: Mapped[str | None] = mapped_column(Str(45))
    detail: Mapped[str | None] = mapped_column(NText)  # JSON. 비밀번호와 키는 넣지 않는다


class SyAuthChangeLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_auth_change_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    work_at: Mapped[datetime] = mapped_column(DT, index=True)
    worker_user_seq: Mapped[int | None] = mapped_column(Int)
    work_kind: Mapped[str] = mapped_column(NStr(4))  # 추가·수정·삭제
    program_seq: Mapped[int | None] = mapped_column(Int)
    auth_set_kind: Mapped[str] = mapped_column(Code)  # 1007
    proc_menu_seq: Mapped[int | None] = mapped_column(Int)
    target_program_seq: Mapped[int | None] = mapped_column(Int)
    target_group_seq: Mapped[int | None] = mapped_column(Int)
    target_user_seq: Mapped[int | None] = mapped_column(Int)
    can_rw: Mapped[bool | None] = mapped_column(Bit)
    can_read: Mapped[bool | None] = mapped_column(Bit)
    can_excel: Mapped[bool | None] = mapped_column(Bit)
    can_print: Mapped[bool | None] = mapped_column(Bit)
    can_amount: Mapped[bool | None] = mapped_column(Bit)
    detail: Mapped[str | None] = mapped_column(NText)


class SyDataChangeLog(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_data_change_log"
    __table_args__ = (Index("ix_sy_data_change_log_table_key", "table_name", "row_key"),)
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    table_name: Mapped[str] = mapped_column(Str(50))
    row_key: Mapped[str] = mapped_column(NStr(100))
    work_kind: Mapped[str] = mapped_column(NStr(10))  # 추가·수정·삭제·확정·확정취소·재전송 …
    changes: Mapped[str | None] = mapped_column(NText)
    worker_user_seq: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int)
    actor_kind: Mapped[str | None] = mapped_column(NStr(10))  # 사용자·연동·시스템 (작업자가 사람이 아닐 때 구분)
    actor_label: Mapped[str | None] = mapped_column(NStr(100))  # 예: `연동:gw-to-erp`, `예약:SY.APPR.EXPIRE`


# ---------------------------------------------------------------- 6.8 결재 연동


class SyApprDocCfg(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_appr_doc_cfg"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "doc_kind_cd"),)
    doc_kind_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    sort_order: Mapped[int | None] = mapped_column(Int)
    doc_kind_cd: Mapped[str] = mapped_column(Str(30))
    doc_kind_name: Mapped[str] = mapped_column(NStr(50))
    confirm_yn: Mapped[bool] = mapped_column(Bit, default=True)
    confirm_name: Mapped[str | None] = mapped_column(NStr(50))
    cancel_check_level: Mapped[int] = mapped_column(SmallInt, default=0)
    progress_yn: Mapped[bool] = mapped_column(Bit, default=False)
    progress_name: Mapped[str | None] = mapped_column(NStr(50))
    print_service: Mapped[str | None] = mapped_column(Str(50))
    print_method: Mapped[str | None] = mapped_column(Str(50))
    gw_form_cd: Mapped[str | None] = mapped_column(Str(30))
    gw_form_name: Mapped[str | None] = mapped_column(NStr(50))
    title_format: Mapped[str | None] = mapped_column(NStr(100))
    confirm_target: Mapped[str | None] = mapped_column(Code)  # 1020


class SyApprDocProg(Base, CompanyMixin, AuditMixin):
    __tablename__ = "sy_appr_doc_prog"
    doc_kind_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_appr_doc_cfg.doc_kind_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("sy_program.program_seq"))
    seq_ctrl_name: Mapped[str | None] = mapped_column(Str(50))
    no_ctrl_name: Mapped[str | None] = mapped_column(Str(50))
    head_table: Mapped[str | None] = mapped_column(Str(50))


class SyApprLink(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "sy_appr_link"
    __table_args__ = (UniqueConstraint("doc_kind_seq", "erp_doc_seq", "appr_round"),)
    link_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    doc_kind_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_appr_doc_cfg.doc_kind_seq"))
    erp_doc_seq: Mapped[int] = mapped_column(Int)
    erp_doc_no: Mapped[str | None] = mapped_column(Str(30))
    appr_round: Mapped[int] = mapped_column(SmallInt)
    link_status: Mapped[str] = mapped_column(Code)  # 1009
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50), index=True)
    appr_doc_no: Mapped[str | None] = mapped_column(Str(30))
    drafter_user_seq: Mapped[int | None] = mapped_column(Int)
    drafter_emp_no: Mapped[str | None] = mapped_column(Str(20))
    body_hash: Mapped[str | None] = mapped_column(Char(64))
    requested_at: Mapped[datetime | None] = mapped_column(DT)
    compose_expires_at: Mapped[datetime | None] = mapped_column(DT)
    gw_draft_no: Mapped[str | None] = mapped_column(Str(20))
    submitted_at: Mapped[datetime | None] = mapped_column(DT)
    finished_at: Mapped[datetime | None] = mapped_column(DT)
    final_approver_emp_no: Mapped[str | None] = mapped_column(Str(20))
    final_actor_emp_no: Mapped[str | None] = mapped_column(Str(20))
    last_event_serl: Mapped[int] = mapped_column(Int, default=0)
    confirm_result: Mapped[str | None] = mapped_column(NStr(4))
    confirm_error: Mapped[str | None] = mapped_column(NStr(500))
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    canceled_at: Mapped[datetime | None] = mapped_column(DT)
    canceled_by: Mapped[int | None] = mapped_column(Int)
    last_reply_serl: Mapped[int] = mapped_column(Int, default=0)
    reply_outbox_seq: Mapped[int | None] = mapped_column(BigId)
    sec_grade: Mapped[int | None] = mapped_column(Int)


class SyApprLinkEvent(Base, CompanyMixin, CreatedMixin):
    __tablename__ = "sy_appr_link_event"
    link_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_appr_link.link_seq"), primary_key=True)
    event_serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    event_kind: Mapped[str] = mapped_column(NStr(10))  # 상신·승인·전결·반려·보류·협조·회수·완료
    actor_emp_no: Mapped[str | None] = mapped_column(Str(20))
    actor_name: Mapped[str | None] = mapped_column(NStr(50))
    event_at: Mapped[datetime | None] = mapped_column(DT)
    comment: Mapped[str | None] = mapped_column(NStr(1000))
    comment_withheld: Mapped[bool] = mapped_column(Bit, default=False)
    line_no: Mapped[int | None] = mapped_column(SmallInt)
    line_kind: Mapped[str | None] = mapped_column(NStr(4))
    acting_yn: Mapped[bool] = mapped_column(Bit, default=False)
    orig_emp_no: Mapped[str | None] = mapped_column(Str(20))
    orig_name: Mapped[str | None] = mapped_column(NStr(50))
    received_at: Mapped[datetime | None] = mapped_column(DT)
    if_log_seq: Mapped[int | None] = mapped_column(BigId)


# ---------------------------------------------------------------- 6.9 예약 작업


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
    owner_doc: Mapped[str | None] = mapped_column(Char(2))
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
    started_at: Mapped[datetime | None] = mapped_column(DT, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    elapsed_sec: Mapped[int | None] = mapped_column(Int)
    agent_result: Mapped[str | None] = mapped_column(NStr(4))
    agent_detail: Mapped[str | None] = mapped_column(NStr(2000))
    erp_result: Mapped[str | None] = mapped_column(NStr(4))
    erp_detail: Mapped[str | None] = mapped_column(NStr(2000))
    processed_count: Mapped[int | None] = mapped_column(Int)
    error_count: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.10 첨부 파일


class SyAttachGroup(Base, CompanyMixin, CreatedByMixin):
    __tablename__ = "sy_attach_group"
    attach_group_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    src_table: Mapped[str | None] = mapped_column(Str(50))
    src_seq: Mapped[int | None] = mapped_column(Int)


class SyAttachFile(Base, CompanyMixin, CreatedByMixin):
    __tablename__ = "sy_attach_file"
    attach_group_seq: Mapped[int] = mapped_column(Int, ForeignKey("sy_attach_group.attach_group_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    file_name: Mapped[str] = mapped_column(NStr(200))
    file_size: Mapped[int | None] = mapped_column(BigId)
    content_type: Mapped[str | None] = mapped_column(Str(100))
    storage_key: Mapped[str | None] = mapped_column(Str(200))
    file_hash: Mapped[str | None] = mapped_column(Char(64))
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)


__all__ = [n for n in dir() if n.startswith("Sy")]
_ = Bin
