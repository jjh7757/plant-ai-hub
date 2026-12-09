"""프로젝트와 일정(pj·wb) 테이블 22개 — PMS 설계서 02 6절. 컬럼 이름·형식·유일 색인은 설계서 그대로다.

- `pj_` 10개(프로젝트 6.2절), `wb_` 12개(표준 STAGE·템플릿 6.3절, 작업 6.4절, 기준선·스냅샷 6.5절).
- 공통 컬럼(6절 머리말): 모든 테이블에 `AuditMixin`(created_*·updated_*). `company_seq`·`biz_unit_seq`는 없고 `__change_log__`는 켜지 않는다.
- 코드값 칸(`…_cd`, `char(7)`)은 `sy_code.code_cd`를 외래 키로 가리킨다(01 5.8절 규칙 3). 괄호 안은 3.1절 대분류.
- **자기 모듈 안** 테이블끼리는 외래 키를 건다. 다른 모듈의 테이블(`sy_user`, `sy_dept`, `mf_unit`, `dv_kind`, `gr_gate`, `wk_catchup` 등)을
  가리키는 칸은 외래 키 없이 정수 칸만 둔다(모듈을 따로 만들 수 있게).
- 자기 모듈 안에서도 **서로 가리키는 고리**(`pj_type.default_tmpl_seq`↔`wb_template.type_seq`, `pj_project.current_stage_task_seq`·
  `current_bl_seq`↔`wb_task.pjt_seq`·`wb_baseline.pjt_seq`, `wb_baseline.snap_seq`↔`wb_snapshot.bl_seq`)는 한쪽만 외래 키를 건다.
  고리가 있으면 `create_all`·`drop_all`이 순서를 못 정한다(02 12절).
- `guid` 칸은 `Str(36)`이다(방언 전용 타입을 쓰지 않는다). `task_key`·`pjt_guid` 등은 만드는 쪽이 `uuid4()` 글자를 넣는다.
- 2차용 `pj_program`과 `pj_project.program_seq`도 설계서대로 만든다(화면은 2차).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin
from plant_common.db.types import Bit, Char, Code, D, DT, Int, NStr, NText, Str

from ...db import Base


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


def pk_col():
    """자동 증가 정수 기본키."""
    return mapped_column(Int, primary_key=True, autoincrement=True)


def key_col(fk: str | None = None):
    """복합 기본키의 한 칸(자동 증가 아님)."""
    if fk:
        return mapped_column(Int, ForeignKey(fk), primary_key=True, autoincrement=False)
    return mapped_column(Int, primary_key=True, autoincrement=False)


# ---------------------------------------------------------------- 6.2 프로젝트


class PjType(Base, AuditMixin):
    """프로젝트유형. 값이 있는 `erp_type_cd`는 유일하다(비어 있는 자체 투자 유형은 여럿이어도 된다)."""

    __tablename__ = "pj_type"
    __table_args__ = (Index("uq_pj_type_erp_type_cd", "erp_type_cd", unique=True, mssql_where=text("erp_type_cd IS NOT NULL")),)
    type_seq: Mapped[int] = pk_col()
    erp_type_cd: Mapped[str | None] = mapped_column(NStr(20))  # IF-PMS-02가 보낸 ERP 프로젝트유형 코드
    type_name: Mapped[str] = mapped_column(NStr(100))
    kind_cd: Mapped[str | None] = code_col(nullable=True)  # (2003) 이 유형의 기본 구분
    default_tmpl_seq: Mapped[int | None] = mapped_column(Int)  # wb_template (고리라 외래 키 없음)
    is_auto_created: Mapped[bool] = mapped_column(Bit, default=False)  # IF-PMS-02 수신으로 자동 생성된 줄
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class PjProgram(Base, AuditMixin):
    """프로그램 (2차)."""

    __tablename__ = "pj_program"
    program_seq: Mapped[int] = pk_col()
    program_name: Mapped[str] = mapped_column(NStr(100), unique=True)
    owner_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept
    owner_user_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_user
    description: Mapped[str | None] = mapped_column(NStr(500))
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class PjProject(Base, AuditMixin):
    __tablename__ = "pj_project"
    pjt_seq: Mapped[int] = pk_col()  # 모든 문서가 이 키로 가리킨다
    pjt_guid: Mapped[str] = mapped_column(Str(36), unique=True)  # 화면 주소에 쓰는 키
    erp_pjt_no: Mapped[str] = mapped_column(NStr(30), unique=True)  # 자체 투자는 `PMS-YYMMDD-nnn`
    erp_rev: Mapped[str | None] = mapped_column(Char(2))  # 마지막으로 반영한 ERP 차수 (char(2))
    erp_state_seq: Mapped[int | None] = mapped_column(Int)  # 마지막으로 처리한 IF-PMS-03 상태 변경 순번
    pjt_name: Mapped[str] = mapped_column(NStr(100))
    kind_cd: Mapped[str] = code_col()  # (2003) 구분
    type_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_type.type_seq"))
    cust_cd: Mapped[str | None] = mapped_column(NStr(20))
    cust_name: Mapped[str | None] = mapped_column(NStr(100))
    dom_exp_cd: Mapped[str | None] = mapped_column(NStr(10))  # ERP 내외구분 원문
    biz_unit_cd: Mapped[str | None] = mapped_column(NStr(20))  # ERP 사업단위 코드
    resp_dept_cd: Mapped[str | None] = mapped_column(NStr(20))
    resp_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept
    resp_emp_no: Mapped[str | None] = mapped_column(NStr(20))
    resp_user_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_user
    pm_emp_no: Mapped[str | None] = mapped_column(NStr(20))
    pm_user_seq: Mapped[int | None] = mapped_column(Int)
    pmo_user_seq: Mapped[int | None] = mapped_column(Int)  # `pm_user_seq`와 같을 수 없다
    erp_plan_from: Mapped[date | None] = mapped_column(D)
    erp_plan_to: Mapped[date | None] = mapped_column(D)
    contract_from: Mapped[date | None] = mapped_column(D)
    contract_to: Mapped[date | None] = mapped_column(D)
    is_major: Mapped[bool] = mapped_column(Bit, default=True)
    auto_schedule_yn: Mapped[bool] = mapped_column(Bit, default=True)
    tmpl_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_template.tmpl_seq"))
    tmpl_ver: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_program.program_seq"))  # 2차
    mgmt_status_cd: Mapped[str] = code_col()  # (2002)
    status_cd: Mapped[str] = code_col()  # (2001) 판정 상태
    status_judged_at: Mapped[datetime | None] = mapped_column(DT)
    current_stage_task_seq: Mapped[int | None] = mapped_column(Int)  # wb_task (고리라 외래 키 없음)
    current_bl_seq: Mapped[int | None] = mapped_column(Int)  # wb_baseline (고리라 외래 키 없음)
    fc_finish: Mapped[date | None] = mapped_column(D)  # 마지막 `recalc_forecast`의 PROJECT 행 예상완료
    forecast_at: Mapped[datetime | None] = mapped_column(DT)
    pending_catchup_seq: Mapped[int | None] = mapped_column(Int)  # 03 wk_catchup
    erp_change_pending: Mapped[bool] = mapped_column(Bit, default=False)
    description: Mapped[str | None] = mapped_column(NStr(2000))
    note: Mapped[str | None] = mapped_column(NStr(2000))
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 04 저장소의 첨부 묶음
    sec_grade_cd: Mapped[str] = code_col()  # (1008)
    data_origin_cd: Mapped[str] = code_col()  # (1009)
    closed_at: Mapped[datetime | None] = mapped_column(DT)


class PjTeam(Base, AuditMixin):
    __tablename__ = "pj_team"
    __table_args__ = (UniqueConstraint("pjt_seq", "user_seq"),)
    team_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    user_seq: Mapped[int] = mapped_column(Int)  # 01 sy_user
    join_from: Mapped[date | None] = mapped_column(D)
    join_to: Mapped[date | None] = mapped_column(D)
    source_cd: Mapped[str] = mapped_column(NStr(10), default="화면")  # `ERP` / `화면`
    is_active: Mapped[bool] = mapped_column(Bit, default=True)


class PjTeamRole(Base, AuditMixin):
    __tablename__ = "pj_team_role"
    team_seq: Mapped[int] = key_col("pj_team.team_seq")
    role_cd: Mapped[str] = mapped_column(Code, ForeignKey("sy_code.code_cd"), primary_key=True)  # (1010)


class PjPlScope(Base, AuditMixin):
    __tablename__ = "pj_pl_scope"
    team_seq: Mapped[int] = key_col("pj_team.team_seq")
    task_seq: Mapped[int] = key_col("wb_task.task_seq")  # STAGE·모듈 행. 그 행과 하위 전부가 범위


class PjStatusHist(Base, AuditMixin):
    __tablename__ = "pj_status_hist"
    hist_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    changed_at: Mapped[datetime] = mapped_column(DT)  # 이 상태가 시작된 시각
    ended_at: Mapped[datetime | None] = mapped_column(DT)  # 지금 상태면 비움
    from_status_cd: Mapped[str | None] = code_col(nullable=True)  # (2001)
    to_status_cd: Mapped[str] = code_col()  # (2001)
    mgmt_status_cd: Mapped[str] = code_col()  # (2002) 그때의 값
    reason_cd: Mapped[str] = code_col()  # (2013)
    detail: Mapped[str | None] = mapped_column(NStr(500))
    by_user_seq: Mapped[int] = mapped_column(Int)  # 배치면 SYSTEM, 연동이면 SYSTEM-ERP


class PjHistory(Base, AuditMixin):
    __tablename__ = "pj_history"
    hist_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    batch_no: Mapped[int | None] = mapped_column(Int)  # 한 번의 저장·수신·처리에서 생긴 줄을 묶는다
    hist_at: Mapped[datetime] = mapped_column(DT)
    kind_cd: Mapped[str] = code_col()  # (2010)
    task_key: Mapped[str | None] = mapped_column(Str(36))  # guid
    task_label: Mapped[str | None] = mapped_column(NStr(220))  # 그때의 `ID 작업명`
    item_name: Mapped[str | None] = mapped_column(NStr(50))
    before_val: Mapped[str | None] = mapped_column(NStr(1000))
    after_val: Mapped[str | None] = mapped_column(NStr(1000))
    by_user_seq: Mapped[int] = mapped_column(Int)
    path_cd: Mapped[str] = mapped_column(NStr(10))  # `화면` / `연동` / `배치` / `처리`
    src_kind: Mapped[str | None] = mapped_column(NStr(10))  # 실적 반영이면 `승인`·`작업시작`·`게이트`, 기준선이면 `bl_no`
    src_key: Mapped[str | None] = mapped_column(NStr(40))
    snap_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_snapshot.snap_seq"))


class PjErpEvent(Base, AuditMixin):
    __tablename__ = "pj_erp_event"
    event_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))  # 생성 거부처럼 프로젝트가 없으면 비움
    erp_pjt_no: Mapped[str | None] = mapped_column(NStr(30))
    if_no: Mapped[str] = mapped_column(NStr(10))  # `IF-PMS-02` / `IF-PMS-03`
    if_request_id: Mapped[str | None] = mapped_column(Char(36))  # char(36) 요청 ID
    action_cd: Mapped[str] = code_col()  # (2014)
    erp_rev: Mapped[str | None] = mapped_column(Char(2))
    state_seq: Mapped[int | None] = mapped_column(Int)
    changed_items: Mapped[str | None] = mapped_column(NStr(500))
    result_cd: Mapped[str] = code_col()  # (2015)
    reject_codes: Mapped[str | None] = mapped_column(NStr(200))
    reject_text: Mapped[str | None] = mapped_column(NStr(1000))
    recv_at: Mapped[datetime] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)


class PjEditLock(Base, AuditMixin):
    __tablename__ = "pj_edit_lock"
    pjt_seq: Mapped[int] = key_col("pj_project.pjt_seq")  # 프로젝트당 한 줄. 잠금이 없으면 줄이 없다
    user_seq: Mapped[int] = mapped_column(Int)
    started_at: Mapped[datetime] = mapped_column(DT)
    last_active_at: Mapped[datetime] = mapped_column(DT)
    session_id: Mapped[str | None] = mapped_column(Str(36))  # guid


# ---------------------------------------------------------------- 6.3 표준 STAGE와 템플릿


class WbStage(Base, AuditMixin):
    __tablename__ = "wb_stage"
    stage_seq: Mapped[int] = pk_col()
    stage_order: Mapped[int] = mapped_column(Int)
    stage_name: Mapped[str] = mapped_column(NStr(50), unique=True)
    gate_code: Mapped[str] = mapped_column(NStr(10), unique=True)  # `GR1` … 04가 게이트 번호로 쓴다
    gate_name: Mapped[str] = mapped_column(NStr(50))
    main_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept
    description: Mapped[str | None] = mapped_column(NStr(500))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class WbTemplate(Base, AuditMixin):
    __tablename__ = "wb_template"
    __table_args__ = (UniqueConstraint("tmpl_name", "ver"),)
    tmpl_seq: Mapped[int] = pk_col()  # 버전마다 한 줄
    tmpl_name: Mapped[str] = mapped_column(NStr(100))
    ver: Mapped[int] = mapped_column(Int, default=1)
    prev_tmpl_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_template.tmpl_seq"))
    type_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_type.type_seq"))
    status_cd: Mapped[str] = code_col()  # (2011)
    description: Mapped[str | None] = mapped_column(NStr(500))
    task_count: Mapped[int] = mapped_column(Int, default=0)  # 저장 때 센다
    expand_count: Mapped[int] = mapped_column(Int, default=0)  # 호기 펼침 행 수


class WbTypeStage(Base, AuditMixin):
    __tablename__ = "wb_type_stage"
    type_seq: Mapped[int] = key_col("pj_type.type_seq")
    stage_seq: Mapped[int] = key_col("wb_stage.stage_seq")  # 줄이 있으면 그 유형에서 쓴다


class WbTemplateTask(Base, AuditMixin):
    __tablename__ = "wb_template_task"
    tt_seq: Mapped[int] = pk_col()
    tmpl_seq: Mapped[int] = mapped_column(Int, ForeignKey("wb_template.tmpl_seq"))
    parent_tt_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_template_task.tt_seq"))  # 비면 PROJECT 바로 아래
    sort_no: Mapped[int] = mapped_column(Int)  # 형제 안의 순서
    task_name: Mapped[str] = mapped_column(NStr(200))
    task_type_cd: Mapped[str] = code_col()  # (2004) PROJECT는 템플릿에 두지 않는다
    task_flag_cd: Mapped[str | None] = code_col(nullable=True)  # (2005) 비면 일반
    stage_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_stage.stage_seq"))  # STAGE 행만
    proc_cd: Mapped[str | None] = code_col(nullable=True)  # (2006)
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept
    plan_days: Mapped[int | None] = mapped_column(Int)  # 말단만. 마일스톤은 0
    offset_days: Mapped[int | None] = mapped_column(Int)  # 선행이 없는 말단의 시작 위치
    is_milestone: Mapped[bool] = mapped_column(Bit, default=False)
    unit_expand_yn: Mapped[bool] = mapped_column(Bit, default=False)
    approver_rule: Mapped[str | None] = mapped_column(NStr(10))  # `PM` / `PL` / `부서장`
    guide_text: Mapped[str | None] = mapped_column(NStr(4000))
    guide_file_seq: Mapped[int | None] = mapped_column(Int)  # 04 저장소
    deliv_kind_seq: Mapped[int | None] = mapped_column(Int)  # 04 dv_kind. 비우면 `미지정`


class WbTemplateDep(Base, AuditMixin):
    __tablename__ = "wb_template_dep"
    tmpl_seq: Mapped[int] = mapped_column(Int, ForeignKey("wb_template.tmpl_seq"))
    pred_tt_seq: Mapped[int] = key_col("wb_template_task.tt_seq")
    succ_tt_seq: Mapped[int] = key_col("wb_template_task.tt_seq")
    dep_type_cd: Mapped[str] = code_col()  # (2007) 1차 FS
    lag_days: Mapped[int] = mapped_column(Int, default=0)  # 음수 가능


# ---------------------------------------------------------------- 6.4 작업(WBS)


class WbTask(Base, AuditMixin):
    __tablename__ = "wb_task"
    task_seq: Mapped[int] = pk_col()
    task_key: Mapped[str] = mapped_column(Str(36), unique=True)  # guid. 만들 때 한 번 정하고 바꾸지 않는다
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    parent_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_task.task_seq"))  # PROJECT 행만 비움
    sort_no: Mapped[int] = mapped_column(Int)
    depth: Mapped[int] = mapped_column(Int)  # PROJECT 0, STAGE 1 … 최대 6
    disp_id: Mapped[int | None] = mapped_column(Int)  # 저장 때 다시 매긴다
    wbs_no: Mapped[str | None] = mapped_column(NStr(30))  # `1.2.3`
    task_name: Mapped[str | None] = mapped_column(NStr(200))  # STAGE 행은 비운다
    task_type_cd: Mapped[str] = code_col()  # (2004)
    task_flag_cd: Mapped[str | None] = code_col(nullable=True)  # (2005)
    stage_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_stage.stage_seq"))
    proc_cd: Mapped[str | None] = code_col(nullable=True)  # (2006)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 05 mf_unit. 비면 호기 공통
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept
    is_milestone: Mapped[bool] = mapped_column(Bit, default=False)
    is_leaf: Mapped[bool] = mapped_column(Bit, default=True)
    plan_from: Mapped[date | None] = mapped_column(D)
    plan_to: Mapped[date | None] = mapped_column(D)
    plan_days: Mapped[int | None] = mapped_column(Int)  # 계획완료 − 계획시작 + 1. 마일스톤 0
    weight_days: Mapped[int | None] = mapped_column(Int)  # 진척 가중치. IF-PMS-04의 가중치
    plan_mh: Mapped[Decimal | None] = mapped_column(Numeric(9, 1))  # 계획공수 (설계서 칸 표가 dec(9,1)로 적음)
    fc_from: Mapped[date | None] = mapped_column(D)  # 예상시작. `recalc_forecast`만 쓴다
    fc_to: Mapped[date | None] = mapped_column(D)
    total_float: Mapped[int | None] = mapped_column(Int)  # 전체 여유 일수. 완료된 작업은 비움
    is_critical: Mapped[bool] = mapped_column(Bit, default=False)
    act_from: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)
    done_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))  # 0.0~100.0
    status_cd: Mapped[str | None] = code_col(nullable=True)  # 03의 작업 상태 코드. 03이 판정해 넘긴 값만 쓴다
    prog_status_cd: Mapped[str | None] = code_col(nullable=True)  # 03의 작업 진행 코드
    act_updated_at: Mapped[datetime | None] = mapped_column(DT)
    act_src_req_seq: Mapped[int | None] = mapped_column(Int)  # 마지막으로 반영한 03 승인 요청 키
    approver_user_seq: Mapped[int | None] = mapped_column(Int)  # 비우면 PM. 게이트 작업은 늘 비움
    deliv_kind_seq: Mapped[int | None] = mapped_column(Int)  # 04 dv_kind. 비우면 `미지정`
    memo: Mapped[str | None] = mapped_column(NStr(2000))
    guide_text: Mapped[str | None] = mapped_column(NStr(4000))
    guide_file_seq: Mapped[int | None] = mapped_column(Int)  # 04 저장소
    tt_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_template_task.tt_seq"))  # 복사해 온 템플릿 행
    expand_group_key: Mapped[str | None] = mapped_column(Str(36))  # guid. 호기 펼침으로 나온 행들이 같은 값


class WbDep(Base, AuditMixin):
    __tablename__ = "wb_dep"
    pred_task_seq: Mapped[int] = key_col("wb_task.task_seq")
    succ_task_seq: Mapped[int] = key_col("wb_task.task_seq")
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))  # 같은 프로젝트끼리만
    dep_type_cd: Mapped[str] = code_col()  # (2007) 1차 FS
    lag_days: Mapped[int] = mapped_column(Int, default=0)


class WbTaskAssign(Base, AuditMixin):
    __tablename__ = "wb_task_assign"
    task_seq: Mapped[int] = key_col("wb_task.task_seq")
    user_seq: Mapped[int] = key_col()  # 01 sy_user. `pj_team`의 활성 멤버
    unit_pct: Mapped[int] = mapped_column(Int, default=100)  # 1~100
    is_main: Mapped[bool] = mapped_column(Bit, default=False)  # 작업당 한 명


# ---------------------------------------------------------------- 6.5 기준선과 스냅샷


class WbSnapshot(Base, AuditMixin):
    __tablename__ = "wb_snapshot"
    snap_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    snap_at: Mapped[datetime] = mapped_column(DT)
    snap_by: Mapped[int] = mapped_column(Int)
    trigger_cd: Mapped[str] = code_col()  # (2009)
    bl_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wb_baseline.bl_seq"))  # 기준선 저장이면 그 기준선
    task_count: Mapped[int] = mapped_column(Int, default=0)
    added_count: Mapped[int] = mapped_column(Int, default=0)  # 바로 앞 스냅샷과 비교한 수
    deleted_count: Mapped[int] = mapped_column(Int, default=0)
    changed_count: Mapped[int] = mapped_column(Int, default=0)


class WbSnapshotTask(Base, AuditMixin):
    __tablename__ = "wb_snapshot_task"
    snap_seq: Mapped[int] = key_col("wb_snapshot.snap_seq")
    task_key: Mapped[str] = mapped_column(Str(36), primary_key=True)  # guid
    parent_key: Mapped[str | None] = mapped_column(Str(36))
    disp_id: Mapped[int | None] = mapped_column(Int)
    wbs_no: Mapped[str | None] = mapped_column(NStr(30))
    task_name: Mapped[str | None] = mapped_column(NStr(200))
    task_type_cd: Mapped[str] = code_col()  # (2004)
    task_flag_cd: Mapped[str | None] = code_col(nullable=True)  # (2005)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    plan_days: Mapped[int | None] = mapped_column(Int)
    plan_from: Mapped[date | None] = mapped_column(D)
    plan_to: Mapped[date | None] = mapped_column(D)
    act_from: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)
    done_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    assignee_text: Mapped[str | None] = mapped_column(NStr(300))  # `부서 이름` 꼴 글
    pred_text: Mapped[str | None] = mapped_column(NStr(200))  # 그때 ID 기준 글(예 `5+3, 7`)
    pred_keys: Mapped[str | None] = mapped_column(NText)  # 선행 작업 키·관계·지연 목록(JSON)


class WbBaseline(Base, AuditMixin):
    __tablename__ = "wb_baseline"
    __table_args__ = (UniqueConstraint("pjt_seq", "bl_no"),)
    bl_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int, ForeignKey("pj_project.pjt_seq"))
    bl_no: Mapped[str] = mapped_column(NStr(4))  # `BL00`, `BL01` …
    bl_kind_cd: Mapped[str] = code_col()  # (2008)
    bl_name: Mapped[str] = mapped_column(NStr(30))  # `초기계획`, `변경계획1` …
    description: Mapped[str | None] = mapped_column(NStr(1000))
    reason_cd: Mapped[str | None] = mapped_column(NStr(20))  # 변경계획만
    reason_text: Mapped[str | None] = mapped_column(NStr(500))
    catchup_seq: Mapped[int | None] = mapped_column(Int)  # 03 wk_catchup
    saved_by: Mapped[int] = mapped_column(Int)
    saved_at: Mapped[datetime] = mapped_column(DT)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 저장한 사람의 그날 부서(01 dept_of)
    plan_from: Mapped[date | None] = mapped_column(D)  # 그때 PROJECT 행 계획
    plan_to: Mapped[date | None] = mapped_column(D)
    task_count: Mapped[int] = mapped_column(Int, default=0)
    snap_seq: Mapped[int | None] = mapped_column(Int)  # 같이 만든 wb_snapshot (고리라 외래 키 없음)
    if_outbox_seq: Mapped[int | None] = mapped_column(Int)  # IF-PMS-04 통지를 넣은 01 송신 대기열 줄


class WbBaselineTask(Base, AuditMixin):
    __tablename__ = "wb_baseline_task"
    bl_seq: Mapped[int] = key_col("wb_baseline.bl_seq")
    task_key: Mapped[str] = mapped_column(Str(36), primary_key=True)  # guid
    parent_key: Mapped[str | None] = mapped_column(Str(36))
    wbs_no: Mapped[str | None] = mapped_column(NStr(30))
    disp_id: Mapped[int | None] = mapped_column(Int)
    task_name: Mapped[str | None] = mapped_column(NStr(200))
    task_type_cd: Mapped[str] = code_col()  # (2004)
    task_flag_cd: Mapped[str | None] = code_col(nullable=True)  # (2005)
    proc_cd: Mapped[str | None] = code_col(nullable=True)  # (2006)
    stage_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    erp_unit_no: Mapped[str | None] = mapped_column(NStr(40))  # 그때의 ERP 호기번호
    dept_seq: Mapped[int | None] = mapped_column(Int)
    is_milestone: Mapped[bool] = mapped_column(Bit, default=False)
    is_leaf: Mapped[bool] = mapped_column(Bit, default=True)
    plan_from: Mapped[date | None] = mapped_column(D)
    plan_to: Mapped[date | None] = mapped_column(D)
    plan_days: Mapped[int | None] = mapped_column(Int)
    weight_days: Mapped[int | None] = mapped_column(Int)
