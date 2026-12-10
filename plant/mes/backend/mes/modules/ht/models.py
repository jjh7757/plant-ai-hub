"""PWHT(ht) 테이블 — MES 04 6.7절. 4개.

- 공통 컬럼은 `AuditMixin`(04 6.0절). 외래 키는 걸지 않는다.
- `ht_charge_log`는 기록 테이블이다(넣기·읽기만, 6.0절).
"""

from __future__ import annotations

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Bit, Code, DT, Int, NStr, Str

from ...db import Base
from ..cols import opt, pk, req


class HtCharge(Base, AuditMixin):
    """PWHT 차지."""

    __tablename__ = "ht_charge"
    charge_seq = pk(Int, auto=True)
    charge_no = req(Str(20), unique=True)
    plant_seq = req(Int)
    ht_kind = req(Code)  # 4515
    status = req(Code)  # 4514
    furnace_gauge_no = req(Str(30))  # 05 계측기 번호
    recorder_gauge_no = req(Str(30))
    procedure_ref = opt(NStr(100))
    plan_load_at = req(DT)
    tgt_temp_min_c = req(Int)
    tgt_temp_max_c = req(Int)
    tgt_hold_min = req(Int)
    tgt_rate_from_c = opt(Int)
    tgt_heat_rate_max = opt(Int)
    tgt_cool_rate_max = opt(Int)
    tgt_load_max_c = opt(Int)
    load_start_at = opt(DT)
    load_end_at = opt(DT)
    heat_start_at = opt(DT)
    hold_start_at = opt(DT)
    hold_end_at = opt(DT)
    act_hold_min = opt(Int)
    act_temp_min_c = opt(Int)
    act_temp_max_c = opt(Int)
    act_heat_rate_max = opt(Int)
    act_cool_rate_max = opt(Int)
    unload_end_at = opt(DT)
    tc_count = req(Int, default=0)
    chart_attach_group_seq = opt(Int)
    auto_ok = opt(Bit)
    auto_detail = opt(NStr(500))
    chart_by = opt(Int)
    chart_at = opt(DT)
    judge = opt(Code)  # ERP 6034
    judged_by = opt(Int)
    judged_at = opt(DT)
    judge_note = opt(NStr(500))
    ncr_no = opt(Str(20))
    sec_grade = req(Code)
    remark = opt(NStr(200))


class HtChargeItem(Base, AuditMixin):
    """장입 목록."""

    __tablename__ = "ht_charge_item"
    ci_seq = pk(Int, auto=True)
    charge_seq = req(Int)
    line_no = req(Int)
    wo_seq = req(Int)  # P60 작업지시
    item_seq = req(Int)
    joint_seq = opt(Int)  # 국부 열처리의 이음
    position = req(NStr(50))
    load_result_seq = opt(Int)
    unload_result_seq = opt(Int)
    loaded_at = opt(DT)
    unloaded_at = opt(DT)
    loaded_by = opt(Int)
    unloaded_by = opt(Int)
    load_temp_c = opt(Int)
    unload_temp_c = opt(Int)
    pjt_no = req(Str(20))
    unit_no = req(Str(30))
    remark = req(NStr(200), default="")


class HtTc(Base, AuditMixin):
    """열전대."""

    __tablename__ = "ht_tc"
    tc_seq = pk(Int, auto=True)
    charge_seq = req(Int)
    tc_no = req(Str(10))  # TC1
    channel = req(Str(10))
    location = req(NStr(100))
    ci_seq = opt(Int)
    hold_min_c = opt(Int)
    hold_max_c = opt(Int)
    remark = req(NStr(200), default="")


class HtChargeLog(Base, AuditMixin):
    """차지 기록."""

    __tablename__ = "ht_charge_log"
    log_seq = pk(BigId, auto=True)
    charge_seq = req(Int)
    event = req(Code)  # 4524
    at = req(DT)
    by_worker = opt(Int)
    by_user = opt(Int)
    result_seq = opt(Int)
    term_seq = opt(Int)
    detail = req(NStr(500), default="")
