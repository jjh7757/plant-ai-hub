"""현황 집계(rp) 테이블 — MES 06 6.7절. 5개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- `RP.DAILY`가 전일 끝 시각의 값으로 만든다. `@purge(table, 'work_date', 'rp.keep_years')`가 지운다.
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다.
- 설계서에 "NULL"이 적히지 않은 칸은 NOT NULL이다. 숫자 칸은 기본값 0이다.
"""

from __future__ import annotations

from sqlalchemy import Numeric

from plant_common.db import AuditMixin
from plant_common.db.types import Char, Code, D, DT, Int, NStr, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

D51 = Numeric(5, 1)  # 비율(%)


def n():
    """NOT NULL 건수 칸."""
    return req(Int, default=0)


class RpCrewDay(Base, AuditMixin):
    """작업반 일 집계."""

    __tablename__ = "rp_crew_day"
    work_date = pk(D)
    crew_seq = pk(Int)  # md_crew
    plant_seq = req(Int)
    wc_seq = req(Int)
    shift_text = req(NStr(20))
    wo_dispatched = n()
    wo_in_progress = n()
    wo_proc_done_day = n()
    wo_done_day = n()
    late_start = n()
    late_end = n()
    stopped = n()
    hold_wait = n()
    assign_blocked = n()
    result_cnt = n()
    work_mh = req(Qty, default=0)
    stop_min = n()
    open_results = n()
    calls_open = n()
    calls_done = n()
    built_at = req(DT)
    rebuilt = flag()


class RpWoDay(Base, AuditMixin):
    """작업지시 일 스냅샷."""

    __tablename__ = "rp_wo_day"
    work_date = pk(D)
    wo_seq = pk(Int)  # wo_workorder
    plant_seq = req(Int)
    crew_seq = opt(Int)
    plan_seq = req(Int)  # wo_plan
    unit_no = req(Str(30))
    status = req(Str(4))  # 02 상태 이름
    stopped = flag()
    late_kind = req(Code)  # 2510
    late_days = n()
    hold_wait = flag()
    is_rework = flag()
    joint_total = opt(Int)
    joint_welded = opt(Int)
    nde_target = opt(Int)
    nde_judged = opt(Int)
    progress_pct = req(D51, default=0)
    result_cnt = n()
    work_mh = req(Qty, default=0)
    built_at = req(DT)


class RpPlanDay(Base, AuditMixin):
    """생산계획 일 집계."""

    __tablename__ = "rp_plan_day"
    work_date = pk(D)
    plan_seq = pk(Int)  # wo_plan
    plant_seq = req(Int)
    unit_no = req(Str(30))
    wbs_key = opt(Char(36))
    wo_total = n()
    wo_done = n()
    wo_rework = n()
    joint_total = n()
    joint_welded = n()
    joint_judged = n()
    joint_pass = n()
    joint_fail = n()
    open_ncr = n()
    trv_status = opt(Str(6))  # 05 trv_get
    prod_lot_status = opt(Code)  # 3517
    progress_pct = req(D51, default=0)
    built_at = req(DT)


class RpUnitDay(Base, AuditMixin):
    """호기 일 집계."""

    __tablename__ = "rp_unit_day"
    work_date = pk(D)
    plant_seq = pk(Int)
    unit_no = pk(Str(30))
    pjt_no = req(Str(20))
    plan_cnt = n()
    wo_total = n()
    wo_done = n()
    wo_in_progress = n()
    wo_dispatched = n()
    wo_received = n()
    wo_rework = n()
    joint_total = n()
    joint_welded = n()
    joint_judged = n()
    joint_pass = n()
    joint_fail = n()
    open_ncr = n()
    book_status = opt(Code)
    book_block_cnt = opt(Int)
    progress_pct = req(D51, default=0)
    built_at = req(DT)


class RpQiDay(Base, AuditMixin):
    """품질검사 일 집계."""

    __tablename__ = "rp_qi_day"
    work_date = pk(D)
    plant_seq = pk(Int)
    req_waiting = n()
    notice_overdue = n()
    hold_wait_wo = n()
    ncr_issued = n()
    ncr_in_process = n()
    ncr_retest = n()
    joints_judged = n()
    joints_pass = n()
    joints_fail = n()
    pass_rate = opt(D51)
    gauges_due = n()
    gauges_expired = n()
    built_at = req(DT)
