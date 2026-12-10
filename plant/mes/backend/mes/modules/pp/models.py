"""POP 실적(pp) 테이블 — MES 03 6.2~6.4절. 8개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(sy/models.py 머리말).
- `pp_panel_map`의 "사용 중인 것만 고유"는 `use_yn = 1`인 행에만 거는 부분 고유 색인이다(SQLite·SQL Server 모두 지원).
"""

from __future__ import annotations

from sqlalchemy import Index, text

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 실적


class PpResult(Base, AuditMixin):
    __tablename__ = "pp_result"
    __table_args__ = (
        Index("ix_pp_result_wo_status", "wo_seq", "status"),
        Index("ix_pp_result_crew_work_date", "crew_seq", "work_date"),
        Index("ix_pp_result_status_start", "status", "start_at"),  # 자동 종료
        Index("ix_pp_result_plan", "plan_seq"),
    )
    result_seq = pk(Int, auto=True)
    result_no = req(Str(20), unique=True)  # WR + 작업일 YYYYMMDD + 4
    plant_seq = req(Int)
    wo_seq = req(Int)  # wo_workorder
    plan_seq = req(Int)  # wo_plan
    proc_seq = req(Int)
    item_seq = req(Int)
    wc_seq = req(Int)
    crew_seq = req(Int)
    term_seq = opt(Int)  # 관리 화면에서 추가한 실적은 NULL
    work_date = req(D)
    shift_kind = opt(Code)  # 1506
    is_overtime = flag()
    status = req(Code)  # 3501
    close_kind = opt(Code)  # 3502
    start_at = req(DT)
    end_at = opt(DT)
    break_min = req(Int, default=0)
    worked_break = flag()
    stop_min = req(Int, default=0)
    work_min = req(Int, default=0)
    worker_cnt = req(Int, default=0)
    labor_hr = req(Qty, default=0)
    rep_worker_seq = req(Int)
    prod_qty = req(Qty, default=0)
    good_qty = req(Qty, default=0)
    bad_qty = req(Qty, default=0)
    defect_type_seq = opt(Int)  # md_defect_type
    is_proc_done = flag()
    prod_lot_seq = req(Int)  # mt_prod_lot
    lot_no = req(Str(40))
    seq_no = req(Int, default=0)  # 0 = 아직 보내지 않음
    in_target_seq_no = opt(Int)
    started_by = req(Int)  # worker_seq
    closed_by = opt(Int)
    confirmed_by = opt(Int)
    confirmed_at = opt(DT)
    canceled_by = opt(Int)
    canceled_at = opt(DT)
    cancel_reason = opt(NStr(200))
    last_activity_at = req(DT)
    src_kind = req(Str(10))  # POP·관리화면·배치
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    remark = opt(NStr(200))


class PpResultWorker(Base, AuditMixin):
    """실적 작업자. 열린 실적에서 한 사람은 `to_at`이 NULL인 행을 하나만 가진다(처리가 지킨다)."""

    __tablename__ = "pp_result_worker"
    __table_args__ = (Index("ix_pp_result_worker_worker_to", "worker_seq", "to_at"),)
    result_seq = pk(Int)
    serl = pk(Int)
    worker_seq = req(Int)  # md_worker
    role = req(Code)  # 2506
    is_rep = flag()
    other_crew = flag()
    from_at = req(DT)
    to_at = opt(DT)
    break_min = req(Int, default=0)
    stop_min = req(Int, default=0)
    work_min = req(Int, default=0)
    labor_hr = req(Qty, default=0)
    leave_reason = opt(NStr(100))
    added_by = req(Int)


class PpResultHist(Base, AuditMixin):
    """실적 정정 이력(기록 테이블)."""

    __tablename__ = "pp_result_hist"
    hist_seq = pk(BigId, auto=True)
    result_seq = req(Int)
    seq_no = req(Int)
    act = req(Code)  # 3503
    before_json = req(NText)
    after_json = req(NText)
    reason = opt(NStr(500))
    src_kind = req(Str(10))  # POP·관리화면·배치·수신
    worker_seq = opt(Int)
    user_seq = opt(Int)
    confirm_worker_seq = opt(Int)
    occurred_at = req(DT)


# ---------------------------------------------------------------- 6.3 작업정지·관리자호출·작업이력


class PpStop(Base, AuditMixin):
    __tablename__ = "pp_stop"
    stop_seq = pk(Int, auto=True)
    result_seq = req(Int)
    wo_seq = req(Int)
    crew_seq = req(Int)
    term_seq = req(Int)
    stop_reason = req(Code)  # 3504
    memo = opt(NStr(200))
    from_at = req(DT)
    to_at = opt(DT)
    stop_min = req(Int, default=0)
    end_kind = opt(Str(10))  # 해제·실적종료·자동종료·강제종료
    started_by = req(Int)
    ended_by = opt(Int)
    long_alerted = flag()


class PpCall(Base, AuditMixin):
    __tablename__ = "pp_call"
    call_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    crew_seq = req(Int)
    term_seq = req(Int)
    wo_seq = opt(Int)
    result_seq = opt(Int)
    call_kind = req(Code)  # 3505
    call_reason = req(Code)  # 3506
    memo = opt(NStr(200))
    status = req(Code)  # 3507
    called_by = req(Int)
    called_at = req(DT)
    recv_worker_seq = opt(Int)
    recv_user_seq = opt(Int)
    recv_at = opt(DT)
    done_by_worker_seq = opt(Int)
    done_by_user_seq = opt(Int)
    done_at = opt(DT)
    action_note = opt(NStr(500))
    canceled_at = opt(DT)
    escalated_at = opt(DT)


class PpEvent(Base, AuditMixin):
    """작업이력(기록 테이블)."""

    __tablename__ = "pp_event"
    event_seq = pk(BigId, auto=True)
    occurred_at = req(DT)
    plant_seq = req(Int)
    crew_seq = req(Int)
    term_seq = opt(Int)
    src_kind = req(Str(10))  # POP·관리화면·배치·수신
    worker_seq = opt(Int)
    user_seq = opt(Int)
    event_kind = req(Code)  # 3503
    wo_seq = opt(Int)
    result_seq = opt(Int)
    ref_table = opt(Str(30))
    ref_seq = opt(BigId)
    good_qty = opt(Qty)
    bad_qty = opt(Qty)
    detail = opt(NStr(500))


# ---------------------------------------------------------------- 6.4 POP 설정


class PpPanelMap(Base, AuditMixin):
    """공정별 패널. 사용 중인 (공장, 공정, 자리)는 하나."""

    __tablename__ = "pp_panel_map"
    __change_log__ = True
    __table_args__ = (
        Index(
            "ux_pp_panel_map_active", "plant_seq", "proc_seq", "slot", unique=True,
            sqlite_where=text("use_yn = 1"), mssql_where=text("use_yn = 1"),
        ),
    )
    map_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    proc_seq = req(Int)  # md_proc
    slot = req(Code)  # 3508
    panel_cd = req(Str(20))
    owner_doc = req(Char(2))
    sort_no = req(Int, default=0)
    use_yn = flag(True)
    remark = opt(NStr(200))


class PpTermWo(Base, AuditMixin):
    """단말의 고른 작업지시. 단말 하나에 한 줄."""

    __tablename__ = "pp_term_wo"
    term_seq = pk(Int)  # sy_pop_terminal
    wo_seq = opt(Int)
    selected_by = req(Int)
    selected_at = req(DT)
