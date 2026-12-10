"""추적(tr) 테이블 — MES 06 6.2~6.3절. 7개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(01 모델과 같다).
- `tr_node`·`tr_edge`·`tr_sync_state`·`tr_index_run`·`tr_diff`는 읽기 전용 색인이다. `TR.INDEX.SYNC`·`RP.DAILY`·[재색인]만 쓴다.
- 설계서 표에 "NULL"이 적히지 않은 칸은 NOT NULL이다. 숫자 칸은 기본값 0, 비트 칸은 기본값 0이다.
- `@audited` 대상 테이블은 이 약칭에 없다(자기 이력 `tr_index_run`이 있다).
"""

from __future__ import annotations

from sqlalchemy import Index, Numeric, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 계보 색인


class TrNode(Base, AuditMixin):
    """계보 마디."""

    __tablename__ = "tr_node"
    __table_args__ = (
        UniqueConstraint("node_kind", "node_key", "plant_seq", name="ux_tr_node_kind_key_plant"),
        Index("ix_tr_node_kind_key", "node_kind", "node_key"),
        Index("ix_tr_node_unit_kind", "unit_no", "node_kind"),
        Index("ix_tr_node_ref", "ref_table", "ref_seq"),
    )
    node_seq = pk(BigId, auto=True)
    node_kind = req(Code)  # 6501
    node_key = req(Str(60))
    plant_seq = req(Int)
    ref_table = opt(Str(30))
    ref_seq = opt(BigId)
    item_seq = opt(Int)  # md_item
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    label = req(NStr(200))
    state_text = opt(NStr(40))
    sec_grade = req(Code)  # 1511
    src_updated_at = opt(DT)
    synced_at = req(DT)
    run_seq = req(Int)  # tr_index_run
    is_void = flag()


class TrEdge(Base, AuditMixin):
    """계보 간선."""

    __tablename__ = "tr_edge"
    __table_args__ = (
        UniqueConstraint("src_table", "src_seq", "edge_kind", "src_sub", name="ux_tr_edge_src"),
        Index("ix_tr_edge_from", "from_node", "edge_class", "is_void"),
        Index("ix_tr_edge_to", "to_node", "edge_class", "is_void"),
    )
    edge_seq = pk(BigId, auto=True)
    from_node = req(BigId)  # tr_node
    to_node = req(BigId)  # tr_node
    edge_kind = req(Code)  # 6502
    edge_class = req(Code)  # 6503 계보·기록
    repair_rev = opt(Int)
    qty = opt(Qty)
    unit_cd = opt(Str(10))
    at = opt(DT)
    at_end = opt(DT)  # 묶은 간선(같은 이음·차수·용접사의 패스)의 마지막 패스 시작. 기간 거르기가 묶음 안의 어느 패스든 보게 한다(2026-12-10)
    src_table = req(Str(30))
    src_seq = req(BigId)
    src_sub = req(Str(10), default="-")
    attr = opt(Str(20))
    is_void = flag()
    synced_at = req(DT)
    run_seq = req(Int)  # tr_index_run


class TrSyncState(Base, AuditMixin):
    """원천 워터마크."""

    __tablename__ = "tr_sync_state"
    src_table = pk(Str(30))
    owner_doc = req(Char(2))
    last_updated_at = req(DT)
    last_key = req(BigId, default=0)
    last_run_at = opt(DT)
    last_rows = req(Int, default=0)
    lag_min = req(Int, default=0)


class TrIndexRun(Base, AuditMixin):
    """색인 실행 기록."""

    __tablename__ = "tr_index_run"
    run_seq = pk(Int, auto=True)
    run_kind = req(Code)  # 6504
    scope_kind = req(Str(6))  # 전체·프로젝트·호기·원천
    scope_key = opt(Str(30))
    started_at = req(DT)
    ended_at = opt(DT)
    result = req(Code)  # 1519
    node_upserts = req(Int, default=0)
    edge_upserts = req(Int, default=0)
    edge_voids = req(Int, default=0)
    diff_found = req(Int, default=0)
    diff_resolved = req(Int, default=0)
    job_run_seq = opt(BigId)  # sy_job_run
    run_by = opt(Int)
    message = opt(NStr(1000))


class TrDiff(Base, AuditMixin):
    """색인 차이."""

    __tablename__ = "tr_diff"
    diff_seq = pk(Int, auto=True)
    run_seq = req(Int)  # tr_index_run
    diff_kind = req(Code)  # 6505
    src_table = req(Str(30))
    src_seq = req(BigId)
    node_seq = opt(BigId)
    edge_seq = opt(BigId)
    unit_no = opt(Str(30))
    detail = req(NStr(500))
    status = req(Code)  # 6506
    found_at = req(DT)
    resolved_run_seq = opt(Int)
    ignore_reason = opt(NStr(200))
    ignored_by = opt(Int)


# ---------------------------------------------------------------- 6.3 추적조사


class TrCase(Base, AuditMixin):
    """추적조사."""

    __tablename__ = "tr_case"
    case_seq = pk(Int, auto=True)
    case_no = req(Str(20), unique=True)  # TC-YYYY-4
    plant_seq = req(Int)
    trigger = req(Code)  # 6507
    recv_date = req(D)
    notifier_cust_cd = opt(Str(20))  # md_cust
    notifier_text = opt(NStr(100))
    notice_text = req(NStr(1000))
    notice_attach_group_seq = opt(Int)
    start_kind = req(Code)  # 6501
    start_key = req(Str(60))
    from_date = opt(D)
    to_date = opt(D)
    owner_worker_seq = req(Int)
    status = req(Code)  # 6508
    saved_at = opt(DT)
    index_as_of = opt(DT)
    conclusion = opt(NStr(1000))
    closed_by = opt(Int)
    closed_at = opt(DT)
    reopen_reason = opt(NStr(200))
    result_attach_group_seq = opt(Int)
    sec_grade = req(Code)  # 1511


class TrCaseItem(Base, AuditMixin):
    """추적조사 대상."""

    __tablename__ = "tr_case_item"
    case_seq = pk(Int)
    line_no = pk(Int)
    node_kind = req(Code)  # 6501
    node_key = req(Str(60))
    ref_table = opt(Str(30))
    ref_seq = opt(BigId)
    item_seq = opt(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    state_text = opt(NStr(40))
    book_no = opt(Str(40))
    book_status = opt(Code)
    book_rev = opt(Int)
    action = req(Code)  # 6509
    reason = opt(NStr(500))
    follow_no = opt(Str(20))
    acted_by = opt(Int)
    acted_at = opt(DT)
    added_by_recalc = flag()
