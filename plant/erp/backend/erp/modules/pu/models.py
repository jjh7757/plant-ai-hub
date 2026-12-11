"""구매(pu) 테이블 — ERP 03 6.1~6.14절 (14개).

- 이름과 형식은 설계서 6절 그대로다. 공통 컬럼(`company_seq`, 작성·수정 사용자와 시각)은 믹스인이 붙인다. 사업단위(`biz_unit_seq`)는
  머리 테이블과 구매단가에 둔다(명세는 머리를 따른다).
- 다른 모듈(02 `pj_*`, 04 `lg_*`·`qc_*`, 05 `ac_*`)을 가리키는 칸은 정수 칸만 둔다(외래 키 없음). 설계서가 `FK`라고 적은
  01의 마스터(`da_item`, `da_cust`, `da_dept`, `da_wh`, `hr_emp`)만 외래 키를 건다.
- 코드값 칸은 `char(7)` 사용자정의코드다(5001~5013은 `seed/s630_pu_base.py`, 결재상태 1008은 01).
- 설계서와 다르게 한 곳: 단위 칸(`pu_unit`, `unit_code`)은 설계서가 `char(7)`이라 적었으나 02(6절 첫머리)와 01의 단위 테이블이
  `da_unit.unit_seq`(int)이므로 같은 키를 담는 `int`로 둔다. 이름은 그대로다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin, CreatedByMixin
from plant_common.db.types import Amount, Bit, Char, Code, D, DT, Int, NStr, Price, Qty, Str

from ...db import Base

VatRate = Numeric(5, 2)


# ---------------------------------------------------------------- 공통 칸 묶음 (설계서 6절 "공통 약속"·6.4절의 `…`)


class _ProjectCols:
    """명세 행의 프로젝트·호기·WBS (ERP 개요 4.4절). 02 `pj_project`·`pj_unit`·`pj_wbs`를 정수로 가리킨다."""

    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 호기(pj_unit). 단위(da_unit)가 아니다
    wbs_key: Mapped[str | None] = mapped_column(Str(50))


class _PjtUnitCols:
    """프로젝트·호기만(WBS 없음). 입고정산 명세, 외주정산 명세 등에서 쓴다."""

    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)


class _FromCols:
    """앞 단계 행(원천). `from_kind`는 개요 4.2절의 대문자 약칭."""

    from_kind: Mapped[str | None] = mapped_column(Str(10))
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)


class _StopCols:
    is_stopped: Mapped[bool] = mapped_column(Bit, default=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DT)
    stopped_by: Mapped[int | None] = mapped_column(Int)


class _ApprCols:
    """결재상태(개요 4.5절). 1차는 구매품의(`ApprovalReqPMS`)만 쓰고 요청·발주는 2차."""

    appr_status: Mapped[str | None] = mapped_column(Code)  # 1008
    appr_doc_id: Mapped[str | None] = mapped_column(Str(50))
    appr_round: Mapped[int | None] = mapped_column(Int)


class _HeadAmounts:
    """머리의 금액정보. 저장 때 행 합계로 서버가 다시 계산한다(7.3절)."""

    amt_sum: Mapped[Decimal] = mapped_column(Price, default=0)
    vat_sum: Mapped[Decimal] = mapped_column(Price, default=0)
    tot_sum: Mapped[Decimal] = mapped_column(Price, default=0)
    krw_amt_sum: Mapped[int] = mapped_column(Amount, default=0)
    krw_vat_sum: Mapped[int] = mapped_column(Amount, default=0)
    krw_tot_sum: Mapped[int] = mapped_column(Amount, default=0)


class _RowAmounts:
    """명세의 단가·금액·부가세·원화 금액(7.3절)."""

    price: Mapped[Decimal] = mapped_column(Price, default=0)
    amt: Mapped[Decimal] = mapped_column(Price, default=0)
    is_vat_incl: Mapped[bool] = mapped_column(Bit, default=False)
    vat_rate: Mapped[Decimal] = mapped_column(VatRate, default=0)
    vat_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    tot_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    krw_amt: Mapped[int] = mapped_column(Amount, default=0)
    krw_vat: Mapped[int] = mapped_column(Amount, default=0)


# ---------------------------------------------------------------- 6.1 구매단가


class PuPrice(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """구매단가. 설계서가 변경 이력을 정하지 않았으나 가격 기준정보라 `__change_log__`를 켠다([자체])."""

    __tablename__ = "pu_price"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("item_seq", "cust_seq", "cur_code", "valid_from"),)
    price_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    item_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_item.item_seq"))
    cust_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))
    cur_code: Mapped[str] = mapped_column(Char(3))
    pu_unit: Mapped[int] = mapped_column(Int)  # 구매단위 = da_unit.unit_seq (위 머리말)
    price: Mapped[Decimal] = mapped_column(Price, default=0)
    is_vat_incl: Mapped[bool] = mapped_column(Bit, default=False)
    valid_from: Mapped[date] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)  # 비면 무기한
    is_default: Mapped[bool] = mapped_column(Bit, default=False)  # 기본거래처
    maker: Mapped[str | None] = mapped_column(NStr(100))
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    is_unused: Mapped[bool] = mapped_column(Bit, default=False)
    remark: Mapped[str | None] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.2·6.3 구매요청


class PuReq(Base, CompanyMixin, BizUnitMixin, AuditMixin, _ApprCols):
    __tablename__ = "pu_req"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "req_no"),)
    req_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    req_no: Mapped[str] = mapped_column(Str(30))  # PUPOReq…
    doc_kind: Mapped[str] = mapped_column(Char(3))  # GEN / PJT (1.4절)
    req_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    emp_seq: Mapped[int] = mapped_column(Int, ForeignKey("hr_emp.emp_seq"))
    req_kind: Mapped[str] = mapped_column(Code)  # 5001
    req_type: Mapped[str | None] = mapped_column(Code)  # 5002
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class PuReqRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _StopCols, _FromCols):
    __tablename__ = "pu_req_row"
    __change_log__ = True
    __table_args__ = (Index("ix_pu_req_row_from", "from_kind", "from_seq", "from_serl"),)
    req_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_req.req_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    unit_code: Mapped[int] = mapped_column(Int)  # 단위 = da_unit.unit_seq
    req_qty: Mapped[Decimal] = mapped_column(Qty)
    due_req_date: Mapped[date] = mapped_column(D)
    in_out_kind: Mapped[str] = mapped_column(Code)  # 5003
    wh_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_wh.wh_seq"))
    cust_seq: Mapped[int | None] = mapped_column(Int)  # 희망 거래처
    maker: Mapped[str | None] = mapped_column(NStr(100))
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_budget_acct
    appro_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # 품의진행수량. 품의 저장·삭제 때 갱신(7.1절)
    progress: Mapped[str] = mapped_column(Code)  # 5005 작성 / 완료. 화면의 `중단`은 is_stopped
    remark: Mapped[str | None] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.4·6.5 구매품의


class PuAppro(Base, CompanyMixin, BizUnitMixin, AuditMixin, _ApprCols, _HeadAmounts):
    __tablename__ = "pu_appro"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "appro_no"),)
    appro_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    appro_no: Mapped[str] = mapped_column(Str(30))  # PUApproReq…
    doc_kind: Mapped[str] = mapped_column(Char(3))  # GEN → ApprovalReq(2차), PJT → ApprovalReqPMS(1차)
    appro_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)  # 구매품의확정(7.9절)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    confirm_fail_msg: Mapped[str | None] = mapped_column(NStr(500))  # 확정 실패 사유(연동 계약 5.1절)
    remark: Mapped[str | None] = mapped_column(NStr(1000))
    attach_group_seq: Mapped[int | None] = mapped_column(Int)  # 견적비교표 등 첨부(03 5.5절). IF-GW-02 `attachments`로 그룹웨어에 간다 (2026-12-11 반영)


class PuApproRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _RowAmounts, _StopCols, _FromCols):
    __tablename__ = "pu_appro_row"
    __change_log__ = True
    __table_args__ = (Index("ix_pu_appro_row_from", "from_kind", "from_seq", "from_serl"),)
    appro_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_appro.appro_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    pu_unit: Mapped[int] = mapped_column(Int)  # 구매단위 = da_unit.unit_seq
    in_out_kind: Mapped[str] = mapped_column(Code)
    cust_seq: Mapped[int] = mapped_column(Int)
    maker: Mapped[str | None] = mapped_column(NStr(100))
    due_req_date: Mapped[date] = mapped_column(D)
    appro_qty: Mapped[Decimal] = mapped_column(Qty)
    cur_code: Mapped[str] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal] = mapped_column(Price, default=1)
    wh_seq: Mapped[int | None] = mapped_column(Int)
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)  # 06 품의 단계 집계와 예산 통제가 읽는다
    po_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    progress: Mapped[str] = mapped_column(Code)  # 5006 미완료 / 완료


# ---------------------------------------------------------------- 6.6~6.8 구매발주


class PuPo(Base, CompanyMixin, BizUnitMixin, AuditMixin, _ApprCols, _HeadAmounts):
    __tablename__ = "pu_po"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "po_no"),)
    po_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    po_no: Mapped[str] = mapped_column(Str(30))  # PUPO…
    doc_kind: Mapped[str] = mapped_column(Char(3))
    po_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)
    in_out_kind: Mapped[str] = mapped_column(Code)
    cust_seq: Mapped[int] = mapped_column(Int)
    cur_code: Mapped[str] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal] = mapped_column(Price, default=1)
    amd_rev: Mapped[int] = mapped_column(Int, default=0)  # 1차는 0 고정
    is_bulk: Mapped[bool] = mapped_column(Bit, default=False)  # 일괄 생성 발주. [프로젝트구매발주삭제]로만 삭제
    supply_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # 공급수량 = 발주수량 합
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class PuPoRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _RowAmounts, _StopCols, _FromCols):
    __tablename__ = "pu_po_row"
    __change_log__ = True
    __table_args__ = (Index("ix_pu_po_row_from", "from_kind", "from_seq", "from_serl"),)
    po_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_po.po_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    unit_code: Mapped[int] = mapped_column(Int)  # 단위 = da_unit.unit_seq
    maker: Mapped[str | None] = mapped_column(NStr(100))
    due_date: Mapped[date] = mapped_column(D)  # 납품예정일(현재 값). 06 구매납기준수율이 입고일과 비교한다
    orig_due_date: Mapped[date] = mapped_column(D)  # 최초납품예정일. 첫 저장 값이고 바뀌지 않는다
    po_qty: Mapped[Decimal] = mapped_column(Qty)
    wh_seq: Mapped[int | None] = mapped_column(Int)  # 납품 창고 기본값
    budget_acct_seq: Mapped[int | None] = mapped_column(Int)
    delv_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    in_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    delv_progress: Mapped[str] = mapped_column(Code)  # 5006 미완료 / 완료
    in_progress: Mapped[str] = mapped_column(Code)  # 5006
    delay_reason: Mapped[str | None] = mapped_column(NStr(500))  # 최근 값. 이력은 pu_po_due_hist


class PuPoDueHist(Base, CompanyMixin, BizUnitMixin, CreatedByMixin):
    """발주 납기 변경 이력. 이 테이블은 수정·삭제하지 않는다(`updated_*` 없음)."""

    __tablename__ = "pu_po_due_hist"
    __table_args__ = (
        ForeignKeyConstraint(["po_seq", "po_serl"], ["pu_po_row.po_seq", "pu_po_row.serl"]),
        UniqueConstraint("po_seq", "po_serl", "chg_no"),
    )
    hist_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    po_seq: Mapped[int] = mapped_column(Int)
    po_serl: Mapped[int] = mapped_column(Int)
    chg_no: Mapped[int] = mapped_column(Int)  # 변경순번. 행마다 1부터
    before_due_date: Mapped[date | None] = mapped_column(D)  # 사유만 넣은 줄은 변경전 = 변경후
    after_due_date: Mapped[date] = mapped_column(D)
    chg_reason: Mapped[str] = mapped_column(Code)  # 5009
    vendor_reply_date: Mapped[date | None] = mapped_column(D)
    delay_reason: Mapped[str | None] = mapped_column(NStr(500))
    entry_screen: Mapped[str] = mapped_column(Str(30))  # 발주입력 / 납기정보등록


# ---------------------------------------------------------------- 6.9·6.10 구매납품


class PuDelv(Base, CompanyMixin, BizUnitMixin, AuditMixin, _HeadAmounts):
    __tablename__ = "pu_delv"
    __table_args__ = (UniqueConstraint("company_seq", "delv_no"),)
    delv_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    delv_no: Mapped[str] = mapped_column(Str(30))  # PUDelv…
    doc_kind: Mapped[str] = mapped_column(Char(3))
    delv_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)
    cust_seq: Mapped[int] = mapped_column(Int)
    in_out_kind: Mapped[str] = mapped_column(Code)
    cur_code: Mapped[str] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal] = mapped_column(Price, default=1)
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class PuDelvRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _RowAmounts, _FromCols):
    __tablename__ = "pu_delv_row"
    __table_args__ = (Index("ix_pu_delv_row_from", "from_kind", "from_seq", "from_serl"),)
    delv_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_delv.delv_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    unit_code: Mapped[int] = mapped_column(Int)  # 단위 = da_unit.unit_seq
    maker: Mapped[str | None] = mapped_column(NStr(100))  # Lot이 있으면 lg_lot.maker_name에도 넘긴다
    delv_qty: Mapped[Decimal] = mapped_column(Qty)
    wh_seq: Mapped[int] = mapped_column(Int)
    evid_code: Mapped[str | None] = mapped_column(Code)  # 증빙(05 소유 대분류)
    lot_seq: Mapped[int | None] = mapped_column(Int)  # 04 lg_lot. 용해번호·자재성적서번호는 lg_lot에 있다
    split_from_serl: Mapped[int | None] = mapped_column(Int)  # Lot분할로 나뉜 행이면 나뉘기 전 행 번호
    insp_kind: Mapped[str] = mapped_column(Code)  # 04 6030 무검사 / 미검사
    insp_req_seq: Mapped[int | None] = mapped_column(Int)  # 04 qc_insp_req (src_kind = 'PUDELV')
    pass_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # 검사결과. 구매입고 생성 처리가 채운다(7.6절)
    fail_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    in_qty: Mapped[Decimal] = mapped_column(Qty, default=0)
    in_progress: Mapped[str] = mapped_column(Code)  # 5007 미입고 / 입고완료
    remark: Mapped[str | None] = mapped_column(NStr(500))


# ---------------------------------------------------------------- 6.11·6.12 구매입고


class PuIn(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "pu_in"
    __table_args__ = (UniqueConstraint("company_seq", "in_no"),)
    in_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    in_no: Mapped[str] = mapped_column(Str(30))  # PUIn…
    doc_kind: Mapped[str] = mapped_column(Char(3))
    in_date: Mapped[date] = mapped_column(D)
    dept_seq: Mapped[int] = mapped_column(Int)
    emp_seq: Mapped[int] = mapped_column(Int)
    cust_seq: Mapped[int] = mapped_column(Int)
    in_out_kind: Mapped[str | None] = mapped_column(Code)
    cur_code: Mapped[str | None] = mapped_column(Char(3))
    ex_rate: Mapped[Decimal | None] = mapped_column(Price)
    in_kind: Mapped[str] = mapped_column(Code)  # 5012 일반 / 납품자동 / 검사자동
    remark: Mapped[str | None] = mapped_column(NStr(1000))


class PuInRow(Base, CompanyMixin, AuditMixin, _ProjectCols, _FromCols):
    """구매입고 명세. 수불 키는 두지 않는다 — 04 `lg_stock_ledger`가 (`PUIN`, in_seq, serl)을 원천 키로 가진다."""

    __tablename__ = "pu_in_row"
    __table_args__ = (
        Index("ix_pu_in_row_from", "from_kind", "from_seq", "from_serl"),
        Index("ix_pu_in_row_delv", "delv_seq", "delv_serl"),
        Index("ix_pu_in_row_settle", "settle_seq", "settle_serl"),
    )
    in_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_in.in_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    item_seq: Mapped[int] = mapped_column(Int)
    unit_code: Mapped[int] = mapped_column(Int)  # 단위 = da_unit.unit_seq
    in_qty: Mapped[Decimal] = mapped_column(Qty)
    in_price: Mapped[Decimal] = mapped_column(Price, default=0)
    in_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    vat_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    tot_amt: Mapped[Decimal] = mapped_column(Price, default=0)
    krw_amt: Mapped[int] = mapped_column(Amount, default=0)  # 수불 금액·정산 금액(같은 값)
    krw_vat: Mapped[int] = mapped_column(Amount, default=0)
    wh_seq: Mapped[int] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)  # 납품 행의 Lot을 승계
    settle_status: Mapped[str] = mapped_column(Code)  # 5008 미정산 / 정산
    settle_seq: Mapped[int | None] = mapped_column(Int)  # pu_settle_row. 06이 이 키로 정산·전표를 찾는다
    settle_serl: Mapped[int | None] = mapped_column(Int)
    # from_kind: PUDELV 또는 QCINSP(검사자동)
    delv_seq: Mapped[int | None] = mapped_column(Int)  # 검사자동 행도 바로 납품 행을 찾도록 함께 둔다
    delv_serl: Mapped[int | None] = mapped_column(Int)


# ---------------------------------------------------------------- 6.13·6.14 입고정산


class PuSettle(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "pu_settle"
    __table_args__ = (UniqueConstraint("company_seq", "settle_no"),)
    settle_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    settle_no: Mapped[str] = mapped_column(Str(30))  # PUSettle…
    doc_kind: Mapped[str] = mapped_column(Char(3))
    acc_date: Mapped[date] = mapped_column(D)
    cust_seq: Mapped[int] = mapped_column(Int)
    tax_inv_date: Mapped[date] = mapped_column(D)  # 머리 기본값. 행에서 다를 수 있다
    evid_code: Mapped[str] = mapped_column(Code)
    pay_due_date: Mapped[date | None] = mapped_column(D)
    pay_method: Mapped[str | None] = mapped_column(Code)  # 5013
    settle_unit: Mapped[str] = mapped_column(Code)  # 정산단위 건별 / 구매처별 — 대분류는 설계서가 정하지 않았다(NEEDS 어긋남)
    krw_amt_sum: Mapped[int] = mapped_column(Amount, default=0)
    krw_vat_sum: Mapped[int] = mapped_column(Amount, default=0)
    summary: Mapped[str | None] = mapped_column(NStr(200))
    slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip. 전표유형 구매매입정산처리
    slip_no: Mapped[str | None] = mapped_column(Str(30))
    is_canceled: Mapped[bool] = mapped_column(Bit, default=False)  # 정산취소


class PuSettleRow(Base, CompanyMixin, AuditMixin, _PjtUnitCols, _FromCols):
    """입고정산 명세. 입고 행의 금액 그대로이고 정산 단가를 따로 두지 않는다(7.6절)."""

    __tablename__ = "pu_settle_row"
    settle_seq: Mapped[int] = mapped_column(Int, ForeignKey("pu_settle.settle_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    # from_kind = 'PUIN', from_seq = in_seq, from_serl = 입고 행 번호
    item_seq: Mapped[int] = mapped_column(Int)
    qty: Mapped[Decimal] = mapped_column(Qty)
    krw_amt: Mapped[int] = mapped_column(Amount, default=0)
    krw_vat: Mapped[int] = mapped_column(Amount, default=0)
    tax_inv_date: Mapped[date] = mapped_column(D)
