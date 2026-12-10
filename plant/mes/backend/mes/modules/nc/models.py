"""부적합(nc) 테이블 — MES 05 6.6절. 4개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다.
- NULL 여부는 설계서 표대로다. `ncr_no`는 초안일 때 NULL이고 고유는 NULL을 여럿 허용한다.
- `nc_ncr`의 `status`(ERP 6036)는 초안일 때 NULL이다.
- `@audited` 대상은 없다(자기 이력 `nc_ncr_hist`가 있다).
"""

from __future__ import annotations

from sqlalchemy import Index

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, Qty, Str

from ...db import Base
from ..cols import opt, pk, req


class NcNcr(Base, AuditMixin):
    """부적합."""

    __tablename__ = "nc_ncr"
    __table_args__ = (
        Index("ix_nc_ncr_status_plant", "status", "plant_seq"),
        Index("ix_nc_ncr_wo", "wo_seq"),
        Index("ix_nc_ncr_unit_status", "unit_no", "status"),
        Index("ix_nc_ncr_found_insp", "found_insp_seq"),
    )
    ncr_seq = pk(Int, auto=True)
    ncr_no = opt(Str(20))
    plant_seq = req(Int)
    status = opt(Code)  # ERP 6036
    detail_step = req(Code)  # 5515
    issue_date = opt(D)
    issued_by = opt(Int)
    drafted_by = req(Int)
    drafted_at = req(DT)
    wo_seq = req(Int)
    proc_seq = req(Int)
    found_wo_seq = opt(Int)
    found_insp_seq = opt(Int)
    found_via = req(Code)  # 5517
    target_text = req(NStr(200))
    content = req(NStr(1000))
    defect_type_seq = req(Int)
    defect_cause_seq = opt(Int)
    proposed_disp = opt(Code)  # ERP 6035
    disp_kind = opt(Code)  # ERP 6035
    disp_basis = opt(NStr(1000))
    decided_by = opt(Int)
    decided_at = opt(DT)
    repair_rev = opt(Int)
    decide_rev = opt(Int)  # 처리유형 결정 회차(결정이 새로 내려질 때마다 +1) — 동의는 그 회차에 묶는다(구현에서 더함, 7.12절 "동의를 다시 받는다")
    lot_no = opt(Str(30))
    qty = req(Qty)
    rework_wo_seq = opt(Int)
    scrap_note = opt(NStr(100))
    close_kind = opt(Code)  # 5520
    closed_date = opt(D)
    closed_by = opt(Int)
    last_seq_no = opt(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)
    data_origin = req(Code)
    attach_group_seq = opt(Int)


# 고유 `ncr_no`(발행 뒤): 초안은 NULL이 여럿이므로 NULL이 아닌 행에만 거는 필터 고유 색인으로 둔다.
Index(
    "ux_nc_ncr_no",
    NcNcr.ncr_no,
    unique=True,
    sqlite_where=NcNcr.ncr_no.isnot(None),
    mssql_where=NcNcr.ncr_no.isnot(None),
)


class NcNcrTarget(Base, AuditMixin):
    """부적합 대상."""

    __tablename__ = "nc_ncr_target"
    ncr_seq = pk(Int)
    serl = pk(Int)
    target_kind = req(Code)  # 5516
    joint_seq = opt(Int)
    piece_seq = opt(Int)
    tag_seq = opt(Int)
    prod_lot_seq = opt(Int)
    item_seq = opt(Int)
    charge_seq = opt(Int)
    target_no = req(Str(40))
    defect_rev = opt(Int)
    qty = req(Qty)
    rework_wo_seq = opt(Int)
    repair_seq = opt(Int)
    retest_insp_seq = opt(Int)
    retest_judge = opt(Code)


class NcConsent(Base, AuditMixin):
    """동의·승인."""

    __tablename__ = "nc_consent"
    consent_seq = pk(Int, auto=True)
    ncr_seq = req(Int)
    kind = req(Code)  # 5518
    witness_seq = req(Int)
    disp_kind = req(Code)  # ERP 6035
    repair_rev = opt(Int)
    decide_rev = opt(Int)  # 이 동의가 걸린 처리유형 결정 회차(`nc_ncr.decide_rev`)
    asked_at = req(DT)
    ask_method = req(Code)  # 5507
    answer = req(Code)  # 5519
    answered_at = opt(DT)
    conditions = opt(NStr(500))
    proxy_by = opt(Int)
    sign_method = req(Str(4))  # 대리·직접
    attach_group_seq = opt(Int)


class NcNcrHist(Base, AuditMixin):
    """부적합 이력. 응용 계정은 넣기·읽기만(01 7.15절)."""

    __tablename__ = "nc_ncr_hist"
    hist_seq = pk(BigId, auto=True)
    ncr_seq = req(Int)
    event = req(Code)  # 5521
    from_status = opt(Code)
    to_status = opt(Code)
    from_step = opt(Code)
    to_step = opt(Code)
    changes = opt(NText)
    reason = opt(NStr(200))
    seq_no = opt(Int)
    ref_text = opt(NStr(100))
    by_user = opt(Int)
    by_worker = opt(Int)
    src = req(Str(10))  # POP·관리화면·02·배치
    at = req(DT)
