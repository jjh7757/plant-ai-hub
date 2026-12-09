"""실적과 지연(wk) 테이블 16개 — PMS 설계서 03 6절. 컬럼 이름·형식·색인은 설계서 그대로다(1차 13, 2차 3).

- 공통 컬럼(6절 머리말): 업무 테이블은 `AuditMixin`(created_*·updated_*), 쌓기만 하는 기록(`wk_actual_log`, `wk_erp_actual`,
  `wk_catchup_log`)은 `CreatedMixin`. `company_seq`·`biz_unit_seq`는 없고 `__change_log__`도 켜지 않는다.
- 코드값 칸(`…_cd`, char(7))은 `sy_code.code_cd`를 외래 키로 건다. 괄호 안은 대분류(3.1절).
- 이 모듈 안의 테이블끼리는 외래 키를 건다. 다른 모듈의 테이블(`sy_user`, `sy_dept`, `pj_project`, `wb_task`, `gr_gate`,
  `mf_ncr`·`mf_mat`·`mf_unit`, `is_issue`)을 가리키는 칸은 정수·문자열 칸으로만 둔다(모듈을 따로 만들 수 있게).
- 두 군데는 외래 키를 걸지 않았다: `wk_erp_actual.req_seq`(`wk_actual_req.erp_actual_seq`와 서로 가리켜 순환이 되므로 한쪽만 건다),
  `wk_task_state.delay_issue_seq`(04 이슈).
- `wk_actual_req`의 부분 유일 색인 두 개는 코드값 `3030001`(작성)·`3030002`(진행중)을 글자로 쓴다. 3030 대분류는 고정·시스템 코드이고
  seed(`s300_codes.py`)가 이 순서로 넣는다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CreatedMixin
from plant_common.db.types import Bit, Char, Code, D, DT, Int, NStr, NText, Str

from ...db import Base


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


def pct(**kw):
    """진척률 `dec(5,1)`(개요 4.4절)."""
    return mapped_column(Numeric(5, 1), **kw)


# 부분 유일 색인에 쓰는 승인 상태 코드(3030 작성·진행중)
_DRAFT = "3030001"
_DOING = "3030002"


def _where(cond: str) -> dict:
    return {"mssql_where": text(cond), "sqlite_where": text(cond)}


# ---------------------------------------------------------------- 6.3 실적과 승인 (다른 표가 가리키므로 먼저)


class WkErpActual(Base, CreatedMixin):
    """ERP 제작 실적 수신 기록 (IF-PMS-06). 01의 `if_log`와 별도로 업무 판단에 필요한 값만 남긴다."""

    __tablename__ = "wk_erp_actual"
    __table_args__ = (UniqueConstraint("erp_pjt_no", "task_key", "notice_no"),)
    erp_actual_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    if_request_id: Mapped[str | None] = mapped_column(Char(36))  # 연동 계약 6절 `X-IF-Request-Id`. 01 `if_log`와 잇는다
    erp_pjt_no: Mapped[str] = mapped_column(Str(30))  # 받은 원문
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 찾은 프로젝트
    task_key: Mapped[str] = mapped_column(Str(36))  # 받은 원문
    task_seq: Mapped[int | None] = mapped_column(Int)  # 찾은 작업. 못 찾으면 비움
    notice_no: Mapped[int] = mapped_column(Int)  # 통지 순번(연동 키의 일부)
    act_from: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)
    rate_raw: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))  # 받은 제안값(0~1이면 ×100, 0~100이면 그대로)
    rate: Mapped[int | None] = mapped_column(Int)  # 정수로 내린 값
    wo_done: Mapped[int | None] = mapped_column(Int)
    wo_total: Mapped[int | None] = mapped_column(Int)
    wo_rework: Mapped[int | None] = mapped_column(Int)
    last_result_at: Mapped[datetime | None] = mapped_column(DT)
    result_cd: Mapped[str] = mapped_column(NStr(20))  # 요청 생성, 요청 갱신, 담당자 요청에 붙임, 무시(순번), 무시(완료 작업), 무시(게이트 작업), 오류
    result_text: Mapped[str | None] = mapped_column(NStr(500))
    req_seq: Mapped[int | None] = mapped_column(Int)  # 반영한 요청(순환을 피해 외래 키 없음)
    recv_at: Mapped[datetime] = mapped_column(DT)


class WkActualReq(Base, AuditMixin):
    """실적 요청: 작성(초안)부터 승인완료까지 한 요청이 한 줄이다."""

    __tablename__ = "wk_actual_req"
    __table_args__ = (
        # 작업마다 `작성` 한 줄, `진행중` 한 줄까지(부분 유일 색인 두 개)
        Index("uq_wk_actual_req_draft", "task_seq", unique=True, **_where(f"req_status_cd = '{_DRAFT}'")),
        Index("uq_wk_actual_req_doing", "task_seq", unique=True, **_where(f"req_status_cd = '{_DOING}'")),
        Index("ix_wk_actual_req_approver", "approver_seq", "req_status_cd"),
        Index("ix_wk_actual_req_requester", "requester_seq", "req_status_cd"),
        Index("ix_wk_actual_req_task_at", "task_seq", "req_at"),
    )
    req_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_seq: Mapped[int] = mapped_column(Int)  # 말단 TASK만
    task_key: Mapped[str] = mapped_column(Str(36))
    source_cd: Mapped[str] = code_col()  # 3040 실적 출처
    req_status_cd: Mapped[str] = code_col()  # 3030 승인 상태
    requester_seq: Mapped[int] = mapped_column(Int)  # 01 sy_user. ERP 출처는 SYSTEM-ERP, 게이트 출처는 판정자
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 요청자의 그날 부서. 시스템 계정이면 비움
    approver_seq: Mapped[int | None] = mapped_column(Int)  # 요청 때 정한다(7.2절)
    before_from: Mapped[date | None] = mapped_column(D)  # 요청 시점의 승인된 값
    before_to: Mapped[date | None] = mapped_column(D)
    before_rate: Mapped[int | None] = mapped_column(Int)
    act_from: Mapped[date | None] = mapped_column(D)  # 요청 값
    act_to: Mapped[date | None] = mapped_column(D)
    rate: Mapped[int] = mapped_column(Int, default=0)  # 0~100
    rate_down_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 변경 전보다 낮음
    before_text: Mapped[str | None] = mapped_column(NStr(2000))
    after_text: Mapped[str | None] = mapped_column(NStr(2000))
    memo: Mapped[str | None] = mapped_column(NStr(2000))
    erp_actual_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_erp_actual.erp_actual_seq"))
    erp_from: Mapped[date | None] = mapped_column(D)  # ERP 값 원문. 승인자가 고쳐도 남는다
    erp_to: Mapped[date | None] = mapped_column(D)
    erp_rate: Mapped[int | None] = mapped_column(Int)
    erp_basis: Mapped[str | None] = mapped_column(NStr(100))
    gate_seq: Mapped[int | None] = mapped_column(Int)  # 게이트 출처일 때 04 gr_gate
    last_saved_by: Mapped[int | None] = mapped_column(Int)  # 작성 상태의 마지막 저장자
    req_at: Mapped[datetime | None] = mapped_column(DT)  # 진행중이 된 시각
    decided_by: Mapped[int | None] = mapped_column(Int)
    decided_dept_seq: Mapped[int | None] = mapped_column(Int)
    decided_at: Mapped[datetime | None] = mapped_column(DT)
    decide_text: Mapped[str | None] = mapped_column(NStr(2000))
    proxy_yn: Mapped[bool] = mapped_column(Bit, default=False)  # PM 대리 처리
    edited_by_approver_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 승인자 수정(ERP 출처만)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DT)
    period_no: Mapped[str | None] = mapped_column(Str(8))  # 승인완료 때 넣은 보고차수 `2027-01W`
    prev_req_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_actual_req.req_seq"))


class WkActualLog(Base, CreatedMixin):
    """요청 처리 이력."""

    __tablename__ = "wk_actual_log"
    log_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    req_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_actual_req.req_seq"))  # 작업시작은 비움
    task_seq: Mapped[int] = mapped_column(Int)
    action: Mapped[str] = mapped_column(NStr(20))  # 작성, 작업시작, 승인요청, ERP 수신, ERP 갱신, 회수, 승인, 반려, 승인자 수정, 게이트 반영, 시스템 회수
    actor_seq: Mapped[int | None] = mapped_column(Int)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)
    acted_at: Mapped[datetime] = mapped_column(DT)
    from_status_cd: Mapped[str | None] = code_col(nullable=True)  # 3030
    to_status_cd: Mapped[str | None] = code_col(nullable=True)
    values_json: Mapped[str | None] = mapped_column(NText)  # 그 시점의 실적 시작·완료·완료율
    comment: Mapped[str | None] = mapped_column(NStr(2000))


# ---------------------------------------------------------------- 6.5 Over-run, 6.6 Catch-Up Plan (작업 판정이 가리키므로 먼저)


class WkCatchup(Base, AuditMixin):
    """Catch-Up Plan 머리."""

    __tablename__ = "wk_catchup"
    __table_args__ = (UniqueConstraint("pjt_seq", "catchup_no"),)
    catchup_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    catchup_no: Mapped[str] = mapped_column(Str(10))  # `CU-001`
    title: Mapped[str] = mapped_column(NStr(200))
    status_cd: Mapped[str] = code_col()  # 3090
    owner_seq: Mapped[int | None] = mapped_column(Int)  # 책임자
    act_dept_seq: Mapped[int | None] = mapped_column(Int)
    method_cd: Mapped[str | None] = code_col(nullable=True)  # 3080 만회 방안
    method_text: Mapped[str | None] = mapped_column(NStr(2000))
    cause_text: Mapped[str | None] = mapped_column(NStr(2000))
    target_finish: Mapped[date | None] = mapped_column(D)
    deliv_impact_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 납기 영향
    deliv_units: Mapped[str | None] = mapped_column(Str(200))  # 05 mf_unit.unit_seq를 쉼표로
    deliv_nego_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 발주처 납기 협의 필요
    approver_seq: Mapped[int | None] = mapped_column(Int)  # 승인요청 때의 pj_project.pmo_user_seq. 없으면 비움
    req_at: Mapped[datetime | None] = mapped_column(DT)
    decided_at: Mapped[datetime | None] = mapped_column(DT)
    decide_text: Mapped[str | None] = mapped_column(NStr(2000))
    draft_opened_at: Mapped[datetime | None] = mapped_column(DT)  # 마지막으로 계획 변경안을 연 시각
    applied_at: Mapped[datetime | None] = mapped_column(DT)  # `wk_catchup_applied` 시각
    applied_bl_no: Mapped[str | None] = mapped_column(Str(4))  # 02가 넘긴 `bl_no`
    result_cd: Mapped[str | None] = code_col(nullable=True)  # 3110
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    cancel_text: Mapped[str | None] = mapped_column(NStr(1000))


class WkOverrun(Base, AuditMixin):
    """Over-run: 담당자가 등록하는 추가 필요 기간."""

    __tablename__ = "wk_overrun"
    __table_args__ = (
        Index("ix_wk_overrun_task_status", "task_seq", "status_cd"),
        Index("ix_wk_overrun_pjt_reg", "pjt_seq", "reg_at"),
    )
    overrun_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_seq: Mapped[int] = mapped_column(Int)  # 말단 TASK, 게이트 작업 아님
    task_key: Mapped[str] = mapped_column(Str(36))
    reg_by: Mapped[int] = mapped_column(Int)  # 등록자(담당자)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)
    reg_at: Mapped[datetime] = mapped_column(DT)
    plan_finish: Mapped[date] = mapped_column(D)  # 등록 시점의 현재 계획완료일
    overrun_days: Mapped[int] = mapped_column(Int)  # 1~365
    expect_finish: Mapped[date] = mapped_column(D)  # plan_finish + overrun_days
    cause_cd: Mapped[str] = code_col()  # 3060
    cause_text: Mapped[str | None] = mapped_column(NStr(2000))
    status_cd: Mapped[str] = code_col()  # 3070
    alert_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 2주 이상 PM 알림 대상이었음
    alerted_at: Mapped[datetime | None] = mapped_column(DT)
    realert_on: Mapped[date | None] = mapped_column(D)  # 미확인 재알림을 넣은 날
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirm_text: Mapped[str | None] = mapped_column(NStr(1000))
    catchup_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_catchup.catchup_seq"))  # 만회계획·계획반영일 때
    applied_bl_no: Mapped[str | None] = mapped_column(Str(4))
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    replaced_by: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_overrun.overrun_seq"))  # 대체한 새 Over-run
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    close_reason: Mapped[str | None] = mapped_column(NStr(50))  # 작업 완료, 새 등록으로 대체, 등록 취소, 프로젝트 종료


class WkOverrunRef(Base, AuditMixin):
    """Over-run 관련 근거(NCR·조달·이슈)."""

    __tablename__ = "wk_overrun_ref"
    overrun_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_overrun.overrun_seq"), primary_key=True, autoincrement=False)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    ref_type: Mapped[str] = mapped_column(NStr(4))  # `NCR` / `조달` / `이슈`
    ref_seq: Mapped[int] = mapped_column(Int)  # NCR = 05 mf_ncr.ncr_seq, 조달 = 05 mf_mat.mat_seq, 이슈 = 04 is_issue.issue_seq
    ref_label: Mapped[str | None] = mapped_column(NStr(200))  # 넣은 시점의 표시 문구 사본


class WkCatchupTask(Base, AuditMixin):
    """Catch-Up Plan 대상 작업."""

    __tablename__ = "wk_catchup_task"
    catchup_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_catchup.catchup_seq"), primary_key=True, autoincrement=False)
    task_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    task_key: Mapped[str] = mapped_column(Str(36))
    overrun_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_overrun.overrun_seq"))
    cur_from: Mapped[date | None] = mapped_column(D)  # 넣은 시점의 현재 계획
    cur_to: Mapped[date | None] = mapped_column(D)
    overrun_finish: Mapped[date | None] = mapped_column(D)
    fc_finish: Mapped[date | None] = mapped_column(D)  # 넣을 때 02 wb_task.fc_to
    new_from: Mapped[date | None] = mapped_column(D)  # 만회 후 계획(계획 변경안에 넘긴 값)
    new_to: Mapped[date | None] = mapped_column(D)
    cut_days: Mapped[int | None] = mapped_column(Int)  # fc_finish − new_to
    applied_from: Mapped[date | None] = mapped_column(D)  # 변경계획 저장 때 02 작업 행의 값
    applied_to: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)  # 실적 완료(추적)
    achieved_yn: Mapped[bool | None] = mapped_column(Bit)  # act_to ≤ applied_to. 아직 모르면 비움


class WkCatchupAction(Base, AuditMixin):
    """Catch-Up Plan 조치 항목."""

    __tablename__ = "wk_catchup_action"
    catchup_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_catchup.catchup_seq"), primary_key=True, autoincrement=False)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    action_text: Mapped[str] = mapped_column(NStr(500))
    owner_seq: Mapped[int | None] = mapped_column(Int)
    due_date: Mapped[date | None] = mapped_column(D)
    cut_days: Mapped[int | None] = mapped_column(Int)  # 단축 기대 일수
    status_cd: Mapped[str] = code_col()  # 3100
    done_date: Mapped[date | None] = mapped_column(D)
    note: Mapped[str | None] = mapped_column(NStr(1000))
    overdue_alerted_on: Mapped[date | None] = mapped_column(D)  # 기한 경과 알림을 넣은 날(하루 한 번)


class WkCatchupLog(Base, CreatedMixin):
    """Catch-Up Plan 이력."""

    __tablename__ = "wk_catchup_log"
    log_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    catchup_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_catchup.catchup_seq"))
    action: Mapped[str] = mapped_column(NStr(20))  # 작성, 승인요청, 확정, 승인, 반려, 계획 변경안 열기, 계획 반영, 재작성, 완료, 취소
    actor_seq: Mapped[int | None] = mapped_column(Int)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)
    acted_at: Mapped[datetime] = mapped_column(DT)
    comment: Mapped[str | None] = mapped_column(NStr(2000))
    snapshot_json: Mapped[str | None] = mapped_column(NText)  # 승인·계획 반영 때 대상 작업 표 사본


# ---------------------------------------------------------------- 6.2 작업 판정


class WkTaskState(Base, AuditMixin):
    """작업 판정 결과: 말단과 요약 행 모두 한 줄씩. 같은 값을 02의 작업 행에도 반영한다(7.9절)."""

    __tablename__ = "wk_task_state"
    __table_args__ = (
        Index("ix_wk_task_state_pjt_status", "pjt_seq", "status_cd"),
        Index("ix_wk_task_state_pjt_work", "pjt_seq", "work_status_cd"),
    )
    task_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)  # 02 wb_task
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_key: Mapped[str] = mapped_column(Str(36))  # 연동용 사본
    is_gate: Mapped[bool] = mapped_column(Bit, default=False)  # 판정 때 04 gate_of_task 사본
    status_cd: Mapped[str] = code_col()  # 3010
    work_status_cd: Mapped[str] = code_col()  # 3020
    delay_type_cd: Mapped[str | None] = code_col(nullable=True)  # 3050. 지연이 아니면 비움
    delay_days: Mapped[int] = mapped_column(Int, default=0)
    delay_since: Mapped[date | None] = mapped_column(D)  # 이번 지연이 시작된 날
    plan_rate: Mapped[Decimal | None] = pct()
    base_plan_rate: Mapped[Decimal | None] = pct()  # 기준선에 없는 작업이면 비움
    rate: Mapped[Decimal | None] = pct()  # 판정 때 읽은 02 작업 행의 승인된 값 사본
    overrun_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_overrun.overrun_seq"))  # 열린 Over-run
    overrun_days: Mapped[int | None] = mapped_column(Int)
    overrun_finish: Mapped[date | None] = mapped_column(D)
    overrun_effective_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 등록·확인·만회계획이면 1, 계획반영이면 0
    delay_issue_seq: Mapped[int | None] = mapped_column(Int)  # 04 issue_create가 돌려준 issue_seq
    open_req_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_actual_req.req_seq"))  # 진행중 요청
    leaf_total: Mapped[int | None] = mapped_column(Int)  # 요약 행만
    leaf_done: Mapped[int | None] = mapped_column(Int)
    leaf_delay: Mapped[int | None] = mapped_column(Int)
    judged_on: Mapped[date | None] = mapped_column(D)
    judged_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.4 지연 판정과 진척 통지


class WkProjectDelay(Base, AuditMixin):
    """프로젝트 지연 판정(기준일별). 매일 배치가 한 줄 쓰고 승인 때는 오늘 줄을 덮어쓴다."""

    __tablename__ = "wk_project_delay"
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    base_date: Mapped[date] = mapped_column(D, primary_key=True, autoincrement=False)
    baseline_no: Mapped[str | None] = mapped_column(Str(4))  # 판정에 쓴 02의 기준 계획 번호. 기준선이 없으면 비움
    cur_bl_no: Mapped[str | None] = mapped_column(Str(4))  # 현재 계획의 최근 기준선(참고용)
    base_plan_rate: Mapped[Decimal | None] = pct()
    cur_plan_rate: Mapped[Decimal | None] = pct()
    rate: Mapped[Decimal | None] = pct()  # 02 PROJECT 행의 완료율
    gap: Mapped[Decimal | None] = pct()  # base_plan_rate − rate. 양수가 늦음
    gap_threshold: Mapped[Decimal | None] = pct()  # 그날의 `wk.project_delay_gap` 사본
    judge_cd: Mapped[str] = code_col()  # 3120
    judge_since: Mapped[date | None] = mapped_column(D)
    delay_task_cnt: Mapped[int] = mapped_column(Int, default=0)  # 상태 지연
    start_delay_cnt: Mapped[int] = mapped_column(Int, default=0)  # 그중 착수지연
    slow_task_cnt: Mapped[int] = mapped_column(Int, default=0)  # 작업상태 지연진행
    open_overrun_cnt: Mapped[int] = mapped_column(Int, default=0)
    overrun_2w_cnt: Mapped[int] = mapped_column(Int, default=0)  # 그중 14일 이상
    to_delay_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 이날 정상·선행 → 지연으로 바뀜(`WK-PJT-DELAY` 대상)


class WkProgressReport(Base, AuditMixin):
    """진척 통지 머리(보고차수)."""

    __tablename__ = "wk_progress_report"
    __table_args__ = (UniqueConstraint("pjt_seq", "period_no"),)
    report_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    period_no: Mapped[str] = mapped_column(Str(8))  # `2027-01W`
    period_from: Mapped[date] = mapped_column(D)  # 월
    period_to: Mapped[date] = mapped_column(D)  # 일
    status: Mapped[str] = mapped_column(NStr(4), default="열림")  # `열림` / `마감`
    report_date: Mapped[date | None] = mapped_column(D)  # 열림: 마지막 승인일. 마감: period_to
    reporter_seq: Mapped[int | None] = mapped_column(Int)  # 열림: 마지막 승인자. 마감: PM
    plan_rate: Mapped[Decimal | None] = pct()
    rate: Mapped[Decimal | None] = pct()
    current_stage: Mapped[str | None] = mapped_column(NStr(100))
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    last_queued_at: Mapped[datetime | None] = mapped_column(DT)  # 마지막으로 01 송신 대기열에 넣은 시각


class WkProgressReportRow(Base, AuditMixin):
    """진척 통지 작업별."""

    __tablename__ = "wk_progress_report_row"
    report_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_progress_report.report_seq"), primary_key=True, autoincrement=False)
    task_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    task_key: Mapped[str] = mapped_column(Str(36))
    plan_rate: Mapped[Decimal | None] = pct()
    rate: Mapped[Decimal | None] = pct()
    done_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 승인된 100
    act_from: Mapped[date | None] = mapped_column(D)
    act_to: Mapped[date | None] = mapped_column(D)
    changed_at: Mapped[datetime | None] = mapped_column(DT)
    sent_yn: Mapped[bool] = mapped_column(Bit, default=False)  # 바뀐 뒤 송신 대기열에 넣었는가


# ---------------------------------------------------------------- 6.7 일반 작업과 일정 (2차)


class WkGeneralTask(Base, AuditMixin):
    """일반 작업 (2차)."""

    __tablename__ = "wk_general_task"
    gtask_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    user_seq: Mapped[int] = mapped_column(Int)
    kind_cd: Mapped[str] = code_col()  # 3130
    title: Mapped[str] = mapped_column(NStr(200))
    from_date: Mapped[date | None] = mapped_column(D)
    to_date: Mapped[date | None] = mapped_column(D)
    rate: Mapped[int] = mapped_column(Int, default=0)
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 관련 프로젝트. 비워도 된다
    memo: Mapped[str | None] = mapped_column(NStr(2000))


class WkSchedule(Base, AuditMixin):
    """일정 (2차)."""

    __tablename__ = "wk_schedule"
    sched_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    owner_seq: Mapped[int] = mapped_column(Int)
    kind_cd: Mapped[str] = code_col()  # 3140
    title: Mapped[str] = mapped_column(NStr(200))
    start_at: Mapped[datetime] = mapped_column(DT)
    end_at: Mapped[datetime] = mapped_column(DT)
    all_day_yn: Mapped[bool] = mapped_column(Bit, default=False)
    repeat_rule: Mapped[str | None] = mapped_column(Str(100))  # `W;MO,WE;2027-03-31` 꼴
    place: Mapped[str | None] = mapped_column(NStr(200))
    memo: Mapped[str | None] = mapped_column(NStr(2000))
    task_seq: Mapped[int | None] = mapped_column(Int)  # 관련 작업
    gtask_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("wk_general_task.gtask_seq"))


class WkScheduleAttendee(Base, AuditMixin):
    """일정 참가자 (2차)."""

    __tablename__ = "wk_schedule_attendee"
    sched_seq: Mapped[int] = mapped_column(Int, ForeignKey("wk_schedule.sched_seq"), primary_key=True, autoincrement=False)
    user_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
