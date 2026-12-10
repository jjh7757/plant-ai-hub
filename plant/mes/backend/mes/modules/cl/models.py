"""계측기·교정(cl) 테이블 — MES 05 6.7절. 5개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다.
- 6.0절 "@audited" 대상 `cl_gauge`는 `__change_log__ = True`.
"""

from __future__ import annotations

from plant_common.db import AuditMixin
from plant_common.db.types import Bit, Code, D, DT, Int, NStr, Qty, Str

from ...db import Base
from ..cols import opt, pk, req


class ClGauge(Base, AuditMixin):
    """계측기."""

    __tablename__ = "cl_gauge"
    __change_log__ = True
    gauge_seq = pk(Int, auto=True)
    gauge_no = req(Str(30), unique=True)
    gauge_name = req(NStr(100))
    gauge_kind = req(Code)  # 5525
    plant_seq = req(Int)
    maker = opt(NStr(50))
    model = opt(NStr(50))
    serial_no = opt(NStr(50))
    range_min = req(Qty)
    range_max = req(Qty)
    unit_name = req(NStr(20))
    accuracy_text = opt(NStr(50))
    wc_seq = opt(Int)
    owner_cust_seq = opt(Int)
    cycle_months = req(Int)
    last_calib_seq = opt(Int)
    calib_date = opt(D)
    due_date = opt(D)
    cert_no = opt(Str(40))
    valid_state = req(Code)  # 5528
    status = req(Code)  # 5526
    remark = opt(NStr(200))


class ClCalib(Base, AuditMixin):
    """교정 기록."""

    __tablename__ = "cl_calib"
    calib_seq = pk(Int, auto=True)
    gauge_seq = req(Int)
    calib_date = req(D)
    due_date = req(D)
    lab_kind = req(Code)  # 5529
    lab_name = opt(NStr(100))
    cert_no = req(Str(40))
    as_found_ok = req(Bit)
    judge = req(Code)  # 5527
    adjust_note = opt(NStr(200))
    entered_by = req(Int)
    approved_by = opt(Int)
    approved_at = opt(DT)
    attach_group_seq = req(Int)


class ClCalibPoint(Base, AuditMixin):
    """교정 측정점."""

    __tablename__ = "cl_calib_point"
    calib_seq = pk(Int)
    serl = pk(Int)
    point_text = req(NStr(50))
    ref_value = req(Qty)
    read_value = req(Qty)
    error_value = req(Qty)
    tolerance = req(Qty)
    judge = req(Code)  # ERP 6034


class ClOot(Base, AuditMixin):
    """교정 이탈·만료 사용 조사."""

    __tablename__ = "cl_oot"
    oot_seq = pk(Int, auto=True)
    gauge_seq = req(Int)
    trigger = req(Str(10))  # 이탈·불합격·만료사용
    period_from = req(D)
    period_to = req(D)
    calib_seq = opt(Int)
    status = req(Code)  # 5530
    finding = opt(NStr(1000))
    decided_by = opt(Int)
    decided_at = opt(DT)


class ClOotItem(Base, AuditMixin):
    """조사 대상."""

    __tablename__ = "cl_oot_item"
    oot_seq = pk(Int)
    serl = pk(Int)
    src_kind = req(Str(10))  # 검사·수압·PWHT
    insp_seq = opt(Int)
    charge_seq = opt(Int)
    use_date = req(D)
    wo_seq = opt(Int)
    item_seq = opt(Int)
    unit_no = opt(Str(30))
    action = req(Str(10))  # 영향없음·재검사·부적합
    ncr_seq = opt(Int)
    retest_req_seq = opt(Int)
