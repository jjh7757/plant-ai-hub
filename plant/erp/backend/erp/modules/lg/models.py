"""물류(lg) 테이블 — ERP 04 6.6(수불 원장·현재고·Lot)·6.7(물류 문서)절.

- 이름·칸·형식은 설계서 글자 그대로. 다른 모듈을 가리키는 칸은 정수 칸만 두고 외래 키를 걸지 않는다.
  같은 폴더 안의 머리 → 명세만 외래 키를 건다.
- `lg_stock_ledger`는 02·03·04가 `services.record_ledger`로만 쓴다(직접 INSERT하지 않는다). 화면에서 고치지 않는다.
- `lg_stock`의 "없는 축은 0"(Lot·프로젝트·호기)은 기본 키에 NULL을 둘 수 없어서다.
- 요청·대체·실사처럼 머리 테이블이 따로 없는 문서(`lg_pjt_transfer_req`, `lg_pjt_transfer`)는 같은 번호의 행에 머리 값을 함께 둔다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Amount, BigId, Bit, Code, D, DT, Int, NStr, Price, Qty, SmallInt, Str, YearMonth

from ...db import Base

_NO = Str(20)
_TEXT = NStr(1000)


def _pk(autoincrement: bool = False):
    return mapped_column(Int, primary_key=True, autoincrement=autoincrement)


# ---------------------------------------------------------------- 6.6 수불 원장·현재고·Lot


class LgStockLedger(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """수불 원장. 고유 (`src_kind`, `src_seq`, `src_serl`, `io_dir`)."""

    __tablename__ = "lg_stock_ledger"
    __table_args__ = (
        UniqueConstraint("src_kind", "src_seq", "src_serl", "io_dir"),
        Index("ix_lg_ledger_item", "item_seq", "wh_seq", "io_date"),
        Index("ix_lg_ledger_ym", "ym"),
        Index("ix_lg_ledger_pjt", "pjt_seq", "unit_seq"),
    )
    ledger_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    io_date: Mapped[date] = mapped_column(D)
    ym: Mapped[str] = mapped_column(YearMonth)
    io_kind: Mapped[str] = mapped_column(Code)  # 6020 입출고종류
    io_dir: Mapped[int] = mapped_column(SmallInt)  # +1 입고, -1 출고
    wh_seq: Mapped[int] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 공용재고
    unit_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 호기 공통
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    qty: Mapped[object] = mapped_column(Qty)  # 기준단위, 항상 양수
    unit_price: Mapped[object | None] = mapped_column(Price)
    amount: Mapped[int | None] = mapped_column(Amount)
    is_valued: Mapped[bool] = mapped_column(Bit, default=True)
    is_stocked: Mapped[bool] = mapped_column(Bit, default=True)
    src_kind: Mapped[str] = mapped_column(Str(10))
    src_seq: Mapped[int] = mapped_column(Int, default=0)
    src_serl: Mapped[int] = mapped_column(Int, default=0)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    cust_seq: Mapped[int | None] = mapped_column(Int)
    dept_seq: Mapped[int | None] = mapped_column(Int)
    cc_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(200))


class LgStock(Base, CompanyMixin, AuditMixin):
    """현재고. `qty`는 `is_stocked = 1`인 원장 행의 합계와 항상 같다."""

    __tablename__ = "lg_stock"
    biz_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    wh_seq: Mapped[int] = _pk()
    item_seq: Mapped[int] = _pk()
    lot_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)  # 0 = Lot 없음
    pjt_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)  # 0 = 공용
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False, default=0)  # 0 = 호기 공통
    qty: Mapped[object] = mapped_column(Qty, default=0)
    last_io_date: Mapped[date | None] = mapped_column(D)


class LgLot(Base, CompanyMixin, AuditMixin):
    """Lot·용해번호. (품목, LotNo)로 처음 나타날 때 `services.register_lot`가 한 번 만든다."""

    __tablename__ = "lg_lot"
    __table_args__ = (UniqueConstraint("item_seq", "lot_no"), Index("ix_lg_lot_heat", "heat_no"))
    lot_seq: Mapped[int] = _pk(True)
    item_seq: Mapped[int] = mapped_column(Int)
    lot_no: Mapped[str] = mapped_column(Str(40))
    heat_no: Mapped[str | None] = mapped_column(Str(40))
    mill_cert_no: Mapped[str | None] = mapped_column(Str(40))
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 01 sy_attach_group
    maker_name: Mapped[str | None] = mapped_column(NStr(100))
    cust_seq: Mapped[int | None] = mapped_column(Int)
    first_in_date: Mapped[date | None] = mapped_column(D)
    valid_date: Mapped[date | None] = mapped_column(D)
    parent_lot_seq: Mapped[int | None] = mapped_column(Int)
    src_kind: Mapped[str | None] = mapped_column(Str(10))
    src_seq: Mapped[int | None] = mapped_column(Int)
    src_serl: Mapped[int | None] = mapped_column(Int)
    mes_tag_no: Mapped[str | None] = mapped_column(Str(40))
    mes_tag_seq_no: Mapped[int | None] = mapped_column(Int)
    heat_checked: Mapped[bool | None] = mapped_column(Bit)
    mes_verify_result: Mapped[str | None] = mapped_column(Str(10))
    mes_cert_heat_no: Mapped[str | None] = mapped_column(Str(40))
    mes_verified_emp_seq: Mapped[int | None] = mapped_column(Int)
    mes_verified_at: Mapped[datetime | None] = mapped_column(DT)
    mes_out_seq: Mapped[int | None] = mapped_column(Int)
    mes_out_serl: Mapped[int | None] = mapped_column(Int)
    is_hold: Mapped[bool] = mapped_column(Bit, default=False)


# ---------------------------------------------------------------- 6.7 물류 문서


class LgMove(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """자재이동 머리(5.6.6, 2차). 표준품 자재출고입력(5.3.5)도 `move_kind` = 생산출고로 이 표에 쓴다."""

    __tablename__ = "lg_move"
    __table_args__ = (UniqueConstraint("company_seq", "move_no"),)
    move_seq: Mapped[int] = _pk(True)
    move_no: Mapped[str] = mapped_column(_NO)
    move_date: Mapped[date] = mapped_column(D)
    move_kind: Mapped[str] = mapped_column(Code)  # 6022 이동구분
    out_wh_seq: Mapped[int] = mapped_column(Int)
    in_wh_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class LgMoveRow(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """자재이동 명세. 수불 원장 원천 `LGMOV`(`move_seq`, `serl`)."""

    __tablename__ = "lg_move_row"
    move_seq: Mapped[int] = mapped_column(Int, ForeignKey("lg_move.move_seq"), primary_key=True, autoincrement=False)
    serl: Mapped[int] = _pk()
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[object] = mapped_column(Qty)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class LgEtcInout(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """기타입출고 머리(5.6.7). `io_dir` +1 기타입고, -1 기타출고."""

    __tablename__ = "lg_etc_inout"
    __table_args__ = (UniqueConstraint("company_seq", "etc_no"),)
    etc_seq: Mapped[int] = _pk(True)
    etc_no: Mapped[str] = mapped_column(_NO)
    io_date: Mapped[date] = mapped_column(D)
    io_dir: Mapped[int] = mapped_column(SmallInt)
    etc_kind: Mapped[str] = mapped_column(Code)  # 6023 기타출고구분 또는 6021 기타입고구분
    use_dept_seq: Mapped[int | None] = mapped_column(Int)
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_cost_center
    emp_seq: Mapped[int | None] = mapped_column(Int)
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip. 06이 `set_etc_slip`으로 채운다
    remark: Mapped[str | None] = mapped_column(_TEXT)


class LgEtcInoutRow(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """기타입출고 명세. 수불 원장 원천 `LGETC`(`etc_seq`, `serl`). 출고 단가·금액은 06이 되쓴다."""

    __tablename__ = "lg_etc_inout_row"
    etc_seq: Mapped[int] = mapped_column(Int, ForeignKey("lg_etc_inout.etc_seq"), primary_key=True,
                                         autoincrement=False)
    serl: Mapped[int] = _pk()
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[object] = mapped_column(Qty)
    wh_seq: Mapped[int] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    unit_price: Mapped[object | None] = mapped_column(Price)
    amount: Mapped[int | None] = mapped_column(Amount)
    ncr_seq: Mapped[int | None] = mapped_column(Int)  # qc_ncr(불량폐기)
    from_kind: Mapped[str | None] = mapped_column(Str(10))  # 'SLSVC' + 05 sl_service_hist 등
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class LgPjtTransferReq(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 자재대체요청(5.6.11, 2차). 머리 값은 같은 요청번호의 행에 함께 둔다."""

    __tablename__ = "lg_pjt_transfer_req"
    __table_args__ = (Index("ix_lg_pjt_transfer_req_no", "tr_req_no"),)
    tr_req_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    tr_req_no: Mapped[str] = mapped_column(_NO)
    req_date: Mapped[date] = mapped_column(D)
    req_dept_seq: Mapped[int | None] = mapped_column(Int)
    req_emp_seq: Mapped[int | None] = mapped_column(Int)
    to_pjt_seq: Mapped[int | None] = mapped_column(Int)
    to_unit_seq: Mapped[int | None] = mapped_column(Int)
    reason: Mapped[str | None] = mapped_column(_TEXT)
    item_seq: Mapped[int] = mapped_column(Int)
    req_qty: Mapped[object] = mapped_column(Qty)
    from_pjt_seq: Mapped[int | None] = mapped_column(Int)  # NULL = 공용재고
    wh_seq: Mapped[int | None] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    done_qty: Mapped[object] = mapped_column(Qty, default=0)
    progress: Mapped[str | None] = mapped_column(Code)  # 작성·완료·중단. 설계서 6.7절은 대분류를 따로 두지 않아 6016(작성·완료·중단) 값을 쓴다


class LgPjtTransfer(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 자재대체(5.6.12, 2차). 한 행이 원장의 대체출고·대체입고 두 줄(원천 `LGTRF`)을 만든다."""

    __tablename__ = "lg_pjt_transfer"
    __table_args__ = (Index("ix_lg_pjt_transfer_no", "tr_no"),)
    tr_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    tr_no: Mapped[str] = mapped_column(_NO)
    tr_date: Mapped[date] = mapped_column(D)
    emp_seq: Mapped[int | None] = mapped_column(Int)
    tr_req_seq: Mapped[int | None] = mapped_column(Int)
    tr_req_serl: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[object] = mapped_column(Qty)
    wh_seq: Mapped[int] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    from_pjt_seq: Mapped[int | None] = mapped_column(Int)
    from_unit_seq: Mapped[int | None] = mapped_column(Int)
    to_pjt_seq: Mapped[int | None] = mapped_column(Int)
    to_unit_seq: Mapped[int | None] = mapped_column(Int)
    unit_price: Mapped[object | None] = mapped_column(Price)
    amount: Mapped[int | None] = mapped_column(Amount)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class LgCount(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """재고실사 머리(5.6.8, 2차). 상태는 문서상태(1018)의 작성·확정."""

    __tablename__ = "lg_count"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "count_no"),)
    count_seq: Mapped[int] = _pk(True)
    count_no: Mapped[str] = mapped_column(_NO)
    count_date: Mapped[date] = mapped_column(D)
    wh_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int | None] = mapped_column(Int)
    status: Mapped[str | None] = mapped_column(Code)  # 1018 문서상태


class LgCountRow(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """재고실사 명세. 수불 원장 원천 `LGCNT`(`count_seq`, `serl`)."""

    __tablename__ = "lg_count_row"
    count_seq: Mapped[int] = mapped_column(Int, ForeignKey("lg_count.count_seq"), primary_key=True,
                                           autoincrement=False)
    serl: Mapped[int] = _pk()
    item_seq: Mapped[int] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    book_qty: Mapped[object] = mapped_column(Qty, default=0)
    count_qty: Mapped[object | None] = mapped_column(Qty)
    diff_qty: Mapped[object | None] = mapped_column(Qty)
    diff_reason: Mapped[str | None] = mapped_column(NStr(200))


class LgClose(Base, CompanyMixin, AuditMixin):
    """수불마감. 화면은 없다. 05 업무마감이 보여 주고 05·06이 `services.close_ledger`를 부른다."""

    __tablename__ = "lg_close"
    __change_log__ = True
    biz_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    close_ym: Mapped[str] = mapped_column(YearMonth, primary_key=True)
    close_kind: Mapped[str] = mapped_column(Code, primary_key=True)  # 6040 마감구분
    is_closed: Mapped[bool] = mapped_column(Bit, default=False)
    closed_at: Mapped[datetime | None] = mapped_column(DT)
    closed_by: Mapped[int | None] = mapped_column(Int)
    reopened_at: Mapped[datetime | None] = mapped_column(DT)
    reopened_by: Mapped[int | None] = mapped_column(Int)
