"""자재(mt) 테이블 — MES 03 6.5~6.7절. 7개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(sy/models.py 머리말).
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.5 자재 출고 통지


class MtIssue(Base, AuditMixin):
    """자재 출고 통지 수신본(IF-MES-09)."""

    __tablename__ = "mt_issue"
    __table_args__ = (UniqueConstraint("erp_out_no", "erp_out_serl"),)
    issue_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    erp_out_no = req(Str(20))
    erp_out_serl = req(Int)
    out_kind = req(Code)  # 3510
    seq_no = req(Int)
    out_date = req(D)
    wo_seq = opt(Int)  # wo_workorder
    erp_wo_no = opt(Str(20))
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    item_seq = req(Int)  # md_item
    lot_no = req(Str(40))
    heat_no = opt(Str(40))
    mill_cert_no = opt(Str(40))
    qty = req(Qty)
    unit_cd = req(Str(10))
    out_wh_cd = req(Str(10))
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    attach_group_seq = opt(Int)  # sy_attach_group
    file_count = req(Int, default=0)
    recv_kind = req(Code)  # 3518
    prod_lot_seq = opt(Int)  # mt_prod_lot
    recv_status = req(Code)  # 3509
    received_by = opt(Int)
    received_at = opt(DT)
    tagged_qty = req(Qty, default=0)
    canceled_at = opt(DT)
    first_recv_at = req(DT)
    last_recv_at = req(DT)
    if_request_id = req(Char(36))
    remark = opt(NStr(200))


class MtIssueLog(Base, AuditMixin):
    """출고 통지 수신 기록(기록 테이블)."""

    __tablename__ = "mt_issue_log"
    log_seq = pk(BigId, auto=True)
    request_id = req(Char(36))
    erp_out_no = req(Str(20))
    erp_out_serl = req(Int)
    issue_seq = opt(Int)
    seq_no = req(Int)
    out_kind = req(Code)  # 3510
    result = req(Str(4))  # 반영·경고·무시·보류·거부
    changed_cols = opt(NStr(500))
    message = opt(NStr(1000))
    received_at = req(DT)


# ---------------------------------------------------------------- 6.6 식별표·절단·피스


class MtIdtag(Base, AuditMixin):
    """자재식별표."""

    __tablename__ = "mt_idtag"
    tag_seq = pk(Int, auto=True)
    tag_no = req(Str(20), unique=True)  # MI + 발행일 YYYYMMDD + 4
    plant_seq = req(Int)
    issue_seq = req(Int)  # mt_issue
    item_seq = req(Int)
    lot_no = req(Str(40))
    heat_no = req(Str(40))
    mill_cert_no = opt(Str(40))
    qty = req(Qty)
    unit_cd = req(Str(10))
    used_qty = req(Qty, default=0)
    remain_qty = req(Qty)
    status = req(Code)  # 3511
    wo_seq = opt(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    location = opt(NStr(50))
    issued_by = req(Int)
    issued_at = req(DT)
    issue_term_seq = opt(Int)
    print_count = req(Int, default=0)
    last_printed_at = opt(DT)
    stamp_heat_no = opt(Str(40))
    cert_heat_no = opt(Str(40))
    verify_result = opt(Code)  # 3512
    verified_by = opt(Int)
    verified_at = opt(DT)
    verify_attach_group_seq = opt(Int)
    mismatch_note = opt(NStr(500))
    released_by = opt(Int)
    released_at = opt(DT)
    release_reason = opt(NStr(500))
    ncr_no = opt(Str(20))
    voided_by = opt(Int)
    voided_at = opt(DT)
    void_reason = opt(NStr(200))
    id_seq_no = opt(Int)
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512


class MtCut(Base, AuditMixin):
    """절단 기록."""

    __tablename__ = "mt_cut"
    cut_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    src_kind = req(Str(4))  # 식별표·피스
    tag_seq = req(Int)
    src_piece_seq = opt(Int)
    stock_length_mm = opt(Int)
    consumed_qty = req(Qty)
    kerf_mm = req(Int, default=0)
    loss_qty = req(Qty, default=0)
    result_seq = req(Int)
    wo_seq = req(Int)
    crew_seq = req(Int)
    term_seq = req(Int)
    cut_by = req(Int)
    cut_at = req(DT)
    remark = opt(NStr(200))


class MtPiece(Base, AuditMixin):
    """피스. 04 이음의 모재 A·B가 `piece_seq`를 가리킨다."""

    __tablename__ = "mt_piece"
    piece_seq = pk(Int, auto=True)
    piece_no = req(Str(24), unique=True)  # 식별표 번호 + - + 2자리
    plant_seq = req(Int)
    tag_seq = req(Int)
    cut_seq = req(Int)
    parent_piece_seq = opt(Int)
    item_seq = req(Int)
    lot_no = req(Str(40))
    heat_no = req(Str(40))
    qty = req(Qty)
    unit_cd = req(Str(10))
    length_mm = opt(Int)
    dims_text = opt(NStr(100))
    is_remnant = flag()
    status = req(Code)  # 3514
    transfer_method = req(Code)  # 3513
    transfer_mark = req(NStr(100))
    transfer_by = req(Int)
    transfer_at = req(DT)
    verified_by = opt(Int)
    verified_at = opt(DT)
    location = opt(NStr(50))
    hold_reason = opt(NStr(200))
    scrap_reason = opt(NStr(200))
    scrapped_by = opt(Int)
    scrapped_at = opt(DT)
    print_count = req(Int, default=0)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))


# ---------------------------------------------------------------- 6.7 자재투입·생산 Lot


class MtInput(Base, AuditMixin):
    """자재투입."""

    __tablename__ = "mt_input"
    __table_args__ = (
        Index("ix_mt_input_wo_status", "wo_seq", "status"),
        Index("ix_mt_input_result", "result_seq"),
        Index("ix_mt_input_piece", "piece_seq"),
        Index("ix_mt_input_prod_lot", "prod_lot_seq"),
        Index("ix_mt_input_lot_no", "lot_no"),
    )
    input_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    result_seq = req(Int)
    wo_seq = req(Int)
    input_kind = req(Code)  # 3515
    tag_seq = opt(Int)
    piece_seq = opt(Int)
    prod_lot_seq = opt(Int)
    issue_seq = req(Int)
    item_seq = req(Int)
    lot_no = req(Str(40))
    heat_no = opt(Str(40))
    qty = req(Qty)
    unit_cd = req(Str(10))
    status = req(Code)  # 3516
    other_wo = flag()
    input_by = req(Int)
    input_at = req(DT)
    term_seq = opt(Int)
    canceled_by = opt(Int)
    canceled_at = opt(DT)
    cancel_reason = opt(NStr(200))
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))


class MtProdLot(Base, AuditMixin):
    """생산 Lot."""

    __tablename__ = "mt_prod_lot"
    prod_lot_seq = pk(Int, auto=True)
    lot_no = req(Str(40), unique=True)  # 생산계획번호 + - + 2자리
    plant_seq = req(Int)
    plan_seq = req(Int)  # wo_plan
    item_seq = req(Int)
    qty = req(Qty)
    is_default = flag()
    status = req(Code)  # 3517
    split_reason = opt(NStr(200))
    last_wo_seq = opt(Int)
    done_result_seq = opt(Int)
    done_at = opt(DT)
    in_target_seq_no = opt(Int)
    used_input_seq = opt(Int)
    used_wo_seq = opt(Int)
    remark = opt(NStr(200))
