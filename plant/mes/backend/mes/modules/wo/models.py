"""작업지시(wo) 테이블 — MES 02 6절. 8개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 문서·모듈의 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(sy/models.py 머리말).
- 코드값 칸의 `# nnnn`은 사용자정의코드 대분류(02 3절).
- `wo_assign`의 "배정상태가 해제가 아닌 것만 고유"는 해제 코드 값이 seed가 정하는 값이라 DB 제약으로 두지 못했다.
  같은 칸의 일반 색인만 두고, 중복 거절은 배정 처리가 한다.
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, Qty, SmallInt, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 생산계획 수신본


class WoPlan(Base, AuditMixin):
    """생산계획 수신본. IF-MES-02가 실어 온 값으로 만든다."""

    __tablename__ = "wo_plan"
    __table_args__ = (UniqueConstraint("plant_seq", "erp_plan_no"),)
    plan_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    erp_plan_no = req(Str(24))  # ERP 키
    item_seq = req(Int)  # md_item
    routing_seq = req(Int)  # md_routing
    plan_qty = req(Qty)
    pjt_no = opt(Str(20))
    pjt_name = opt(NStr(200))
    cust_name = opt(NStr(100))
    unit_no = opt(Str(30))
    unit_name = opt(NStr(200))
    unit_due_date = opt(D)
    wbs_key = opt(Char(36))
    wbs_no = opt(Str(30))
    wbs_name = opt(NStr(200))
    drawing_no = opt(NStr(50))
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    first_recv_at = req(DT)
    last_recv_at = req(DT)
    if_request_id = req(Char(36))


# ---------------------------------------------------------------- 6.3 작업지시


class WoWorkorder(Base, AuditMixin):
    __tablename__ = "wo_workorder"
    __table_args__ = (
        Index("ix_wo_workorder_crew_status_sort", "crew_seq", "status", "sort_no"),
        Index("ix_wo_workorder_plan_step", "plan_seq", "step_no"),
        Index("ix_wo_workorder_status_plan_start", "status", "plan_start"),
        Index("ix_wo_workorder_orig_wo", "orig_wo_seq"),
        Index("ix_wo_workorder_ncr_no", "ncr_no"),
    )
    wo_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    erp_wo_no = req(Str(20), unique=True)  # ERP 키
    plan_seq = req(Int)  # wo_plan
    step_no = opt(Int)
    rework_step = opt(Int)
    is_last_proc = flag()
    proc_seq = req(Int)  # md_proc
    routing_seq = req(Int)  # md_routing
    item_seq = req(Int)  # md_item
    erp_wc_seq = req(Int)
    prod_dept_cd = req(Str(10))
    work_kind = req(Code)  # ERP 6011
    wo_qty = req(Qty)
    unit_cd = req(Str(10))
    wo_date = req(D)
    erp_work_date = req(D)
    due_date = opt(D)
    erp_status = opt(Code)  # ERP 6012
    is_stopped = flag()
    stopped_at = opt(DT)
    status = req(Code)  # 2501
    status_at = req(DT)
    orig_wo_seq = opt(Int)
    ncr_no = opt(Str(20))
    ncr_seq = opt(Int)  # 05 부적합
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    last_seq_no = req(Int, default=0)
    if_request_id = req(Char(36))
    first_recv_at = req(DT)
    disp_wc_seq = opt(Int)
    crew_seq = opt(Int)  # md_crew
    plan_start = opt(D)
    plan_end = opt(D)
    plan_shift = opt(Code)  # 2505
    sort_no = opt(Int)
    dispatch_note = opt(NStr(200))
    dispatched_at = opt(DT)
    dispatched_by = opt(Int)
    started_at = opt(DT)
    proc_done_at = opt(DT)
    done_at = opt(DT)
    canceled_at = opt(DT)
    remark = opt(NStr(200))


# ---------------------------------------------------------------- 6.4 상태 이력


class WoStatusHist(Base, AuditMixin):
    """작업지시 상태 이력(기록 테이블)."""

    __tablename__ = "wo_status_hist"
    hist_seq = pk(BigId, auto=True)
    wo_seq = req(Int)
    event_kind = req(Code)  # 2502
    from_status = opt(Code)  # 2501
    to_status = opt(Code)  # 2501
    stop_before = flag()
    stop_after = flag()
    src_kind = req(Str(10))  # 수신·관리화면·POP·배치
    user_seq = opt(Int)
    worker_seq = opt(Int)
    term_seq = opt(Int)
    result_no = opt(Str(20))
    if_request_id = opt(Char(36))
    reason = opt(NStr(500))
    occurred_at = req(DT)


# ---------------------------------------------------------------- 6.5 수신 기록


class WoRecvLog(Base, AuditMixin):
    """작업지시 수신 기록. 거부·보류는 `wo_seq`가 없을 수 있다."""

    __tablename__ = "wo_recv_log"
    recv_seq = pk(BigId, auto=True)
    if_no = req(Str(12))
    request_id = req(Char(36))
    plant_seq = opt(Int)
    erp_wo_no = req(Str(20))
    wo_seq = opt(Int)
    seq_no = req(Int)
    recv_kinds = req(Str(100))  # 2503 코드를 쉼표로
    result = req(Code)  # 2504
    http_status = req(SmallInt)
    err_code = opt(Str(30))
    message = opt(NStr(1000))
    changed_cols = opt(NStr(500))
    received_at = req(DT)


# ---------------------------------------------------------------- 6.6 배분


class WoProcWc(Base, AuditMixin):
    """공정별 배분 가능 워크센터."""

    __tablename__ = "wo_proc_wc"
    __table_args__ = (UniqueConstraint("plant_seq", "proc_seq", "wc_seq"),)
    proc_wc_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    proc_seq = req(Int)  # md_proc
    wc_seq = req(Int)  # md_workcenter
    is_erp = flag()
    sort_no = req(Int, default=0)
    use_yn = flag(True)
    reason = opt(NStr(200))


class WoDispatchLog(Base, AuditMixin):
    """배분 이력(기록 테이블)."""

    __tablename__ = "wo_dispatch_log"
    log_seq = pk(BigId, auto=True)
    wo_seq = req(Int)
    act = req(Code)  # 2509
    wc_before = opt(Int)
    wc_after = opt(Int)
    crew_before = opt(Int)
    crew_after = opt(Int)
    start_before = opt(D)
    start_after = opt(D)
    end_before = opt(D)
    end_after = opt(D)
    shift_before = opt(Code)  # 2505
    shift_after = opt(Code)  # 2505
    sort_before = opt(Int)
    sort_after = opt(Int)
    reason = opt(NStr(500))
    acted_by = req(Int)  # sy_user
    acted_at = req(DT)


# ---------------------------------------------------------------- 6.7 배정 인원과 자격 확인


class WoAssign(Base, AuditMixin):
    __tablename__ = "wo_assign"
    # 설계서: (wo_seq, worker_seq, role) 고유, 배정상태가 `해제`가 아닌 행만. 위 머리말 참고.
    __table_args__ = (Index("ix_wo_assign_wo_worker_role", "wo_seq", "worker_seq", "role"),)
    assign_seq = pk(Int, auto=True)
    wo_seq = req(Int)
    worker_seq = req(Int)  # md_worker
    role = req(Code)  # 2506
    is_lead = flag()
    from_other_crew = flag()
    assign_status = req(Code)  # 2508
    check_result = opt(Code)  # 2507
    last_check_seq = opt(BigId)  # wo_assign_check
    assigned_by = req(Int)
    assigned_at = req(DT)
    released_by = opt(Int)
    released_at = opt(DT)
    release_reason = opt(NStr(200))


class WoAssignCheck(Base, AuditMixin):
    """배정 자격 확인 기록(기록 테이블). 차단된 시도도 남는다."""

    __tablename__ = "wo_assign_check"
    check_seq = pk(BigId, auto=True)
    try_key = req(Char(36))
    wo_seq = req(Int)
    worker_seq = req(Int)
    role = req(Code)  # 2506
    assign_seq = opt(Int)
    trigger = req(Code)  # 2511
    joint_count = req(Int, default=0)
    weld_process = req(Str(10))
    wps_no = req(Str(30))
    wps_rev = req(Str(5))
    check_from = req(D)
    check_to = req(D)
    welder_result = req(Str(10))
    welder_result_end = req(Str(10))
    qual_no = opt(Str(30))
    expire_date = opt(D)
    last_used_date = opt(D)
    result = req(Code)  # 2507
    message = req(NStr(500))
    checked_by = opt(Int)
    job_run_seq = opt(BigId)  # sy_job_run
    checked_at = req(DT)
