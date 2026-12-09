"""자원·비용과 현황(ct·rs·rp) 테이블 14개 — PMS 설계서 06 6절. 컬럼 이름·형식·유일 색인·색인은 설계서 그대로다(1차 7, 2차 7).

- `ct_` 3개(비용 6.2절), `rs_` 1개(실적공수 6.3절), `rp_` 10개(집계 6.4절).
- 공통 컬럼(6절 머리말): 모든 테이블에 `created_by`·`created_at`·`updated_by`·`updated_at`이 있으므로 모두 `AuditMixin`이다.
  배치·연동 수신이 만든 행은 `created_by`를 비운다. `company_seq`·`biz_unit_seq`(법인·사업단위)는 없고 `__change_log__`도 켜지 않는다.
- 코드값 칸(`…_cd`, char(7))은 `sy_code.code_cd`를 외래 키로 건다. 괄호 안은 대분류(3.1절).
- 이 모듈 안의 테이블끼리는 외래 키를 건다(`ct_pjt_budget`·`ct_cost_month` → `ct_budget_acct`, `rp_pjt_daily`·`rp_user_load` → `rp_batch_run`,
  `rp_weekly_item` → `rp_weekly_report`, `rp_month_report.snap_seq` → `rp_pjt_daily`). 순환은 없다.
  다른 모듈의 테이블(`sy_user`, `sy_dept`, `sy_biz_unit`, `pj_project`, `pj_type`, `wb_task`, `mf_unit`)을 가리키는 칸은 정수·문자열 칸만 둔다.
- `uniqueidentifier`(작업 키)는 `Str(36)`이다. `rs_labor`의 작업 키가 없는 행은 `EMPTY_TASK_KEY`(빈 GUID)를 넣어 유일 색인이 SQLite·SQL Server에서
  같게 동작하게 한다(6.3절 "작업 키가 없는 행은 빈 GUID로 바꿔 유일 조건에 넣는다", 12절).
- `rp_pjt_daily`의 02 쪽에서 비어 있을 수 있는 칸(사업부·책임부서·PM·PMO·유형)은 설계서가 null 표시를 하지 않았지만 null을 허용한다(12절).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt, Str, YearMonth

from ...db import Base

# `rs_labor.task_key`가 없는 행(작업지시에 WBS가 없는 공수)이 유일 조건에 넣는 값
EMPTY_TASK_KEY = "00000000-0000-0000-0000-000000000000"


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


def pk_col():
    """자동 증가 정수 기본키."""
    return mapped_column(Int, primary_key=True, autoincrement=True)


def pct(**kw):
    """진척률 `dec(5,1)`(개요 4.4절)."""
    return mapped_column(Numeric(5, 1), **kw)


def num(precision: int, scale: int, **kw):
    """공수 `Numeric`."""
    return mapped_column(Numeric(precision, scale), **kw)


# ---------------------------------------------------------------- 6.2 비용 (ct)


class CtBudgetAcct(Base, AuditMixin):
    """예산과목 수신본. 원천은 ERP이고 이름·분류·순서가 바뀌어 오면 덮어쓴다(지우지 않는다)."""

    __tablename__ = "ct_budget_acct"
    __table_args__ = (UniqueConstraint("erp_acct_cd"),)
    budget_acct_seq: Mapped[int] = pk_col()
    erp_acct_cd: Mapped[str] = mapped_column(Str(20))  # IF-PMS-07의 예산과목 키. 받은 값 그대로
    acct_name: Mapped[str] = mapped_column(NStr(50))  # 2레벨 이름
    group_cd: Mapped[str] = mapped_column(Str(20))  # IF-PMS-07의 예산분류(1레벨) 키
    group_name: Mapped[str] = mapped_column(NStr(50))
    sort_no: Mapped[int] = mapped_column(Int)  # IF-PMS-07의 과목 순서
    last_recv_at: Mapped[datetime] = mapped_column(DT)  # 이 과목이 마지막으로 실려 온 시각


class CtPjtBudget(Base, AuditMixin):
    """프로젝트 × 예산과목의 현재 예산(한 줄로 모아 둔다)."""

    __tablename__ = "ct_pjt_budget"
    __table_args__ = (UniqueConstraint("pjt_seq", "budget_acct_seq"),)
    pjt_budget_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int)  # 02 pj_project
    budget_acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("ct_budget_acct.budget_acct_seq"))
    budget_amt: Mapped[int] = mapped_column(Amount)  # 확정된 최종 차수의 금액
    budget_degree: Mapped[str] = mapped_column(Char(2))  # ERP 실행예산 차수
    src_send_no: Mapped[int] = mapped_column(Int)  # 이 값을 실어 온 IF-PMS-07의 송신 순번. 더 큰 순번만 덮어쓴다
    low_bal_state: Mapped[int] = mapped_column(SmallInt, default=0)  # 0 정상 / 1 문턱 미만 / 2 초과(CT_LOW_BAL을 바뀔 때만 넣으려고)


class CtCostMonth(Base, AuditMixin):
    """프로젝트 × 연월 × 예산과목 집행. 등급 칸은 두지 않는다(프로젝트의 등급을 따른다)."""

    __tablename__ = "ct_cost_month"
    __table_args__ = (UniqueConstraint("pjt_seq", "ym", "budget_acct_seq"),)  # 연동 키(프로젝트번호 + 연월 + 예산과목)
    cost_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int)
    ym: Mapped[str] = mapped_column(YearMonth)  # YYYYMM
    budget_acct_seq: Mapped[int] = mapped_column(Int, ForeignKey("ct_budget_acct.budget_acct_seq"))
    budget_amt: Mapped[int] = mapped_column(Amount)  # 송신 시점의 예산
    budget_degree: Mapped[str] = mapped_column(Char(2))
    appro_amt: Mapped[int] = mapped_column(Amount)  # 품의 단계 집행액(당월)
    cost_amt: Mapped[int] = mapped_column(Amount)  # 원가 단계 집행액(당월). 잠정이면 배부분이 빠져 있다
    is_confirmed: Mapped[bool] = mapped_column(Bit)  # ERP의 확정 여부
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)  # 잠정으로 돌아가면 비운다
    send_no: Mapped[int] = mapped_column(Int)  # IF-PMS-07의 송신 순번. 더 작은 순번이 늦게 오면 버린다
    if_request_id: Mapped[str | None] = mapped_column(Char(36))  # `X-IF-Request-Id`. 01 연동 기록과 짝짓는다
    received_at: Mapped[datetime] = mapped_column(DT)


# ---------------------------------------------------------------- 6.3 실적공수 (rs)


class RsLabor(Base, AuditMixin):
    """실적공수 수신본. IF-PMS-10의 한 행이 한 줄이다(받은 원문 키와 찾은 키를 함께 둔다). 등급 칸은 두지 않는다."""

    __tablename__ = "rs_labor"
    __table_args__ = (
        UniqueConstraint("pjt_seq", "work_date", "emp_no", "task_key", "src_cd"),  # 연동 키. 작업 키가 없으면 빈 GUID
        Index("ix_rs_labor_task", "pjt_seq", "task_seq"),
        Index("ix_rs_labor_user", "user_seq", "work_date"),
        Index("ix_rs_labor_dept", "dept_seq", "work_date"),
    )
    labor_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int)  # 02 pj_project(프로젝트번호로 찾음)
    work_date: Mapped[date] = mapped_column(D)
    emp_no: Mapped[str] = mapped_column(Str(20))  # 받은 원문
    user_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_user(사번으로 찾음). 못 찾으면 비움
    task_key: Mapped[str] = mapped_column(Str(36), default=EMPTY_TASK_KEY)  # 받은 작업 키 원문. 없으면 빈 GUID(12절)
    task_seq: Mapped[int | None] = mapped_column(Int)  # 02 wb_task. 키가 없거나 지워진 작업이면 비움
    erp_unit_no: Mapped[str | None] = mapped_column(Str(40))  # 받은 호기번호 원문
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 05 mf_unit
    dept_cd: Mapped[str] = mapped_column(Str(20))  # 받은 부서코드 원문
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_dept. 그날 그 사원의 부서 = 당시 조직
    src_cd: Mapped[str] = code_col()  # 원천(6011)
    mh: Mapped[Decimal] = num(7, 2)  # 공수(시간). 0이면 취소된 실적(4.6절)
    is_confirmed: Mapped[bool] = mapped_column(Bit)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    send_seq: Mapped[int | None] = mapped_column(Int)  # 받은 송신 순번. 없으면 비우고 `sent_at`으로 순서를 본다
    sent_at: Mapped[datetime] = mapped_column(DT)  # 요청의 `X-IF-Timestamp`
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    received_at: Mapped[datetime] = mapped_column(DT)


# ---------------------------------------------------------------- 6.4 집계 (rp)


class RpBatchRun(Base, AuditMixin):
    """집계 실행 기록."""

    __tablename__ = "rp_batch_run"
    run_seq: Mapped[int] = pk_col()
    batch_name: Mapped[str] = mapped_column(Str(30))  # rp_daily_snapshot, rp_load_calc
    base_date: Mapped[date] = mapped_column(D)  # 집계 기준일 = 실행한 날짜
    run_kind_cd: Mapped[str] = code_col()  # (6005) 정기 / 수동
    status_cd: Mapped[str] = code_col()  # (6004) 실행중 / 완료 / 실패
    started_at: Mapped[datetime] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    pjt_cnt: Mapped[int] = mapped_column(Int, default=0)  # 쓴 스냅샷 행 수
    ew_new_cnt: Mapped[int] = mapped_column(Int, default=0)
    ew_resolved_cnt: Mapped[int] = mapped_column(Int, default=0)
    err_msg: Mapped[str | None] = mapped_column(NStr(1000))
    run_by: Mapped[int | None] = mapped_column(Int)  # 수동일 때 user_seq


class RpPjtDaily(Base, AuditMixin):
    """프로젝트 일별 스냅샷. 종료되지 않은 프로젝트(홀드 포함) + 기준일이 속한 해에 종료한 프로젝트."""

    __tablename__ = "rp_pjt_daily"
    __table_args__ = (UniqueConstraint("base_date", "pjt_seq"),)
    snap_seq: Mapped[int] = pk_col()
    base_date: Mapped[date] = mapped_column(D)
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("rp_batch_run.run_seq"))
    pjt_seq: Mapped[int] = mapped_column(Int)
    biz_unit_seq: Mapped[int | None] = mapped_column(Int)  # 그날의 사업부(01 sy_biz_unit)
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 그날의 책임부서(02 resp_dept_seq). 과거 행은 당시 부서로 남는다
    pm_user_seq: Mapped[int | None] = mapped_column(Int)
    pmo_user_seq: Mapped[int | None] = mapped_column(Int)
    type_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_type
    sec_grade: Mapped[str] = code_col()  # 그날의 등급(02 sec_grade_cd, 1008)
    status_cd: Mapped[str] = code_col()  # 02의 판정 상태(`pj_project.status_cd`, 2xxx 코드)
    closed_date: Mapped[date | None] = mapped_column(D)  # 02 closed_at
    baseline_no: Mapped[str | None] = mapped_column(Str(20))  # 03이 프로젝트 지연을 판정한 기준선
    progress_plan: Mapped[Decimal | None] = pct()  # 03 base_plan_rate
    progress_cur_plan: Mapped[Decimal | None] = pct()  # 03 cur_plan_rate
    progress_act: Mapped[Decimal | None] = pct()  # 03 rate
    delay_judge_cd: Mapped[str | None] = code_col(nullable=True)  # 03의 프로젝트 지연 판정(3120)
    sched_gap_days: Mapped[int | None] = mapped_column(Int)  # 7.7절. 앞서면 음수
    cur_stage_task_seq: Mapped[int | None] = mapped_column(Int)  # 02 current_stage_task_seq
    cur_gate_code: Mapped[str | None] = mapped_column(Str(10))  # 현재 향하는 게이트(예 GR3)
    gate_status_cd: Mapped[str | None] = code_col(nullable=True)  # 그 게이트의 상태(04 gate_summary)
    task_total: Mapped[int] = mapped_column(Int, default=0)  # 말단 TASK 건수(03 wk_task_state)
    task_wait: Mapped[int] = mapped_column(Int, default=0)
    task_doing: Mapped[int] = mapped_column(Int, default=0)
    task_delay: Mapped[int] = mapped_column(Int, default=0)
    task_done: Mapped[int] = mapped_column(Int, default=0)
    max_delay_days: Mapped[int] = mapped_column(Int, default=0)
    overrun_cnt: Mapped[int] = mapped_column(Int, default=0)  # 03 wk_overrun(유효한 것)
    overrun_2w_cnt: Mapped[int] = mapped_column(Int, default=0)
    catchup_no: Mapped[str | None] = mapped_column(Str(40))  # 진행 중인 03 wk_catchup의 번호
    issue_open: Mapped[int] = mapped_column(Int, default=0)  # 04 issue_summary
    issue_urgent: Mapped[int] = mapped_column(Int, default=0)
    risk_attn: Mapped[int] = mapped_column(Int, default=0)  # 04 risk_summary 주의 필요
    ncr_open: Mapped[int] = mapped_column(Int, default=0)  # 05 open_ncr_count
    module_done: Mapped[int] = mapped_column(Int, default=0)  # 05 module_counts
    module_total: Mapped[int] = mapped_column(Int, default=0)
    next_due_date: Mapped[date | None] = mapped_column(D)  # 5.1 구역 K의 규칙(05 unit_due_status)
    next_due_unit_seq: Mapped[int | None] = mapped_column(Int)  # 05 mf_unit
    due_risk_unit_cnt: Mapped[int] = mapped_column(Int, default=0)  # 납기 판정이 위험·지연인 미납품 호기 수
    act_mh: Mapped[Decimal] = num(9, 1, default=0)  # 기준일 전날까지의 실적공수 합(rs_labor)
    budget_amt: Mapped[int] = mapped_column(Amount, default=0)  # ct에서
    appro_cum: Mapped[int] = mapped_column(Amount, default=0)
    cost_cum: Mapped[int] = mapped_column(Amount, default=0)
    has_provisional: Mapped[bool] = mapped_column(Bit, default=False)  # 누계에 잠정 달이 들어 있음
    low_bal_cnt: Mapped[int] = mapped_column(Int, default=0)  # 과목 수
    over_budget_cnt: Mapped[int] = mapped_column(Int, default=0)
    ew_max_level_cd: Mapped[str | None] = code_col(nullable=True)  # 발생중 경보의 최고 등급(6002)
    ew_cnt: Mapped[int] = mapped_column(Int, default=0)  # 발생중 경보 수


class RpEarlyWarning(Base, AuditMixin):
    """조기 경보. 사람이 닫지 않고 원인이 없어지면 다음 집계에서 해소된다(4.4절)."""

    __tablename__ = "rp_early_warning"
    ew_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 05
    task_seq: Mapped[int | None] = mapped_column(Int)  # 02. 작업이 지워지면 비우고 `task_key`·`target_name`은 남긴다
    task_key: Mapped[str | None] = mapped_column(Str(36))
    target_name: Mapped[str] = mapped_column(NStr(200))  # 그때의 표시 이름
    rule_cd: Mapped[str] = code_col()  # (6001)
    level_cd: Mapped[str] = code_col()  # 위험 등급(6002)
    message: Mapped[str] = mapped_column(NStr(300))  # 7.6절의 문장
    due_date: Mapped[date | None] = mapped_column(D)
    over_days: Mapped[int | None] = mapped_column(Int)  # 6001001이면 예상 지연 일수(여유는 음수), 6001003이면 영향 일수
    ref_kind: Mapped[str] = mapped_column(Str(10))  # NCR / MAT / OVERRUN / ISSUE / COST / CATCHUP
    ref_key: Mapped[str] = mapped_column(Str(50))  # 근거: NCR 번호, 최근 발주번호, Over-run 키, 이슈 번호, 예산과목, Catch-Up 번호
    action_dept_seq: Mapped[int | None] = mapped_column(Int)  # 조치 부서
    status_cd: Mapped[str] = code_col()  # (6003) 발생중 / 해소
    first_date: Mapped[date] = mapped_column(D)  # 처음 생긴 기준일
    last_date: Mapped[date] = mapped_column(D)  # 마지막으로 성립한 기준일
    resolved_date: Mapped[date | None] = mapped_column(D)
    notified_at: Mapped[datetime | None] = mapped_column(DT)  # RP_EW_HIGH 알림을 넣은 시각


class RpUserLoad(Base, AuditMixin):
    """사람 × 날짜 부하율 (2차). 실행마다 기준일 이후 행을 지우고 다시 쓴다."""

    __tablename__ = "rp_user_load"
    load_seq: Mapped[int] = pk_col()
    run_seq: Mapped[int] = mapped_column(Int, ForeignKey("rp_batch_run.run_seq"))
    user_seq: Mapped[int] = mapped_column(Int)
    dept_seq: Mapped[int] = mapped_column(Int)  # 실행 시점 부서
    work_date: Mapped[date] = mapped_column(D)  # 기준일부터 12주
    unit_sum: Mapped[Decimal] = num(5, 1)  # 그날 걸린 작업의 단위(%) 합
    task_cnt: Mapped[int] = mapped_column(Int)
    band_cd: Mapped[str] = code_col()  # (6008)


class RpDeptMonth(Base, AuditMixin):
    """부서 × 월 공수·가동률 (2차)."""

    __tablename__ = "rp_dept_month"
    dept_month_seq: Mapped[int] = pk_col()
    dept_seq: Mapped[int] = mapped_column(Int)
    ym: Mapped[str] = mapped_column(YearMonth)
    head_cnt: Mapped[Decimal] = num(5, 1)  # 그 달 평균 인원
    std_mh: Mapped[Decimal] = num(9, 1)  # 근무일 × 8 × 인원
    plan_mh: Mapped[Decimal] = num(9, 1)  # 02 배정에서
    act_mh: Mapped[Decimal | None] = num(9, 1)  # rs_labor의 그 달·그 부서(당시 조직) 합. 원천이 없는 부서는 비움
    util_rate: Mapped[Decimal | None] = num(5, 1)  # 가동률(7.9절)


class RpSignalDaily(Base, AuditMixin):
    """신호등 (2차)."""

    __tablename__ = "rp_signal_daily"
    __table_args__ = (UniqueConstraint("base_date", "pjt_seq", "signal_cd"),)
    signal_seq: Mapped[int] = pk_col()
    base_date: Mapped[date] = mapped_column(D)
    pjt_seq: Mapped[int] = mapped_column(Int)
    signal_cd: Mapped[str] = code_col()  # 지표(6006)
    value: Mapped[Decimal | None] = num(9, 3)  # 지표별 값(7.10절)
    color_cd: Mapped[str] = code_col()  # 색(6007)
    basis: Mapped[str | None] = mapped_column(NStr(300))  # 판정 근거 문장


class RpUnitDaily(Base, AuditMixin):
    """호기 납기 판정 스냅샷 (2차). 05의 매일 판정은 `mf_unit`에 그날 값만 남으므로 집계 때 옮겨 둔다."""

    __tablename__ = "rp_unit_daily"
    __table_args__ = (UniqueConstraint("base_date", "unit_seq"),)
    unit_snap_seq: Mapped[int] = pk_col()
    base_date: Mapped[date] = mapped_column(D)
    pjt_seq: Mapped[int] = mapped_column(Int)
    unit_seq: Mapped[int] = mapped_column(Int)  # 05 mf_unit
    deliv_plan_date: Mapped[date] = mapped_column(D)  # 현재 납품예정일
    exp_ship_date: Mapped[date | None] = mapped_column(D)  # 05가 02 예상 일정에서 정한 값
    float_days: Mapped[int | None] = mapped_column(Int)  # 납품예정일 − 예상 출하일
    due_judge_cd: Mapped[str] = code_col()  # 납기 판정(05 5008)
    ship_status: Mapped[str] = mapped_column(Char(1))  # 출하 상태


class RpWeeklyReport(Base, AuditMixin):
    """주간보고 (2차). 개인(P)과 팀(T)."""

    __tablename__ = "rp_weekly_report"
    __table_args__ = (UniqueConstraint("report_kind", "user_seq", "dept_seq", "week_cd"),)
    report_seq: Mapped[int] = pk_col()
    report_kind: Mapped[str] = mapped_column(Char(1))  # P 개인(내 주간보고) / T 팀
    user_seq: Mapped[int | None] = mapped_column(Int)  # 개인이면 본인
    dept_seq: Mapped[int | None] = mapped_column(Int)  # 팀이면 부서
    week_cd: Mapped[str] = mapped_column(Char(8))  # YYYY-nW
    from_date: Mapped[date] = mapped_column(D)
    to_date: Mapped[date] = mapped_column(D)
    status_cd: Mapped[str] = code_col()  # (6009)
    pjt_cnt: Mapped[int] = mapped_column(Int, default=0)  # 제출 때 굳힌다
    doing_cnt: Mapped[int] = mapped_column(Int, default=0)
    risk_cnt: Mapped[int] = mapped_column(Int, default=0)
    comment: Mapped[str | None] = mapped_column(NStr(2000))
    act_dept_seq: Mapped[int] = mapped_column(Int)  # 작성자의 그날 부서(01 dept_of). 개요 5.3절
    submitted_at: Mapped[datetime | None] = mapped_column(DT)


class RpWeeklyItem(Base, AuditMixin):
    """주간보고 항목 (2차)."""

    __tablename__ = "rp_weekly_item"
    item_seq: Mapped[int] = pk_col()
    report_seq: Mapped[int] = mapped_column(Int, ForeignKey("rp_weekly_report.report_seq"))
    item_kind_cd: Mapped[str] = code_col()  # (6010)
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_seq: Mapped[int | None] = mapped_column(Int)  # 작업이 지워지면 비운다
    task_key: Mapped[str] = mapped_column(Str(36))
    task_name: Mapped[str] = mapped_column(NStr(200))  # 제출 시점 이름
    plan_start: Mapped[date | None] = mapped_column(D)
    plan_end: Mapped[date | None] = mapped_column(D)
    act_start: Mapped[date | None] = mapped_column(D)
    act_end: Mapped[date | None] = mapped_column(D)
    progress: Mapped[int] = mapped_column(SmallInt, default=0)  # tinyint 완료율
    delay_days: Mapped[int | None] = mapped_column(Int)
    note: Mapped[str | None] = mapped_column(NStr(500))


class RpMonthReport(Base, AuditMixin):
    """월간보고서 (2차)."""

    __tablename__ = "rp_month_report"
    __table_args__ = (UniqueConstraint("pjt_seq", "ym"),)
    month_report_seq: Mapped[int] = pk_col()
    pjt_seq: Mapped[int] = mapped_column(Int)
    ym: Mapped[str] = mapped_column(YearMonth)
    snap_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("rp_pjt_daily.snap_seq"))  # 바탕이 된 다음 달 1일 행
    status_cd: Mapped[str] = code_col()  # (6009)
    result_text: Mapped[str | None] = mapped_column(NStr(2000))  # 이번 달 실적
    problem_text: Mapped[str | None] = mapped_column(NStr(2000))  # 문제와 대책
    plan_text: Mapped[str | None] = mapped_column(NStr(2000))  # 다음 달 계획
    submitted_by: Mapped[int | None] = mapped_column(Int)
    submitted_at: Mapped[datetime | None] = mapped_column(DT)
    act_dept_seq: Mapped[int] = mapped_column(Int)  # 작성자의 그날 부서(01 dept_of). 개요 5.3절

