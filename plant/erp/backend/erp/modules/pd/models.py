"""생산(pd) 테이블 — ERP 04 6.1(생산 기준정보)·6.3(의뢰·계획·작업지시)·6.4(실적·투입·입고)절.

- 테이블 이름·칸 이름·형식은 설계서 글자 그대로다. 2차 화면용 테이블(`pd_item_proc_mat`, `pd_bom`)과 칸도 모두 둔다.
- 다른 모듈(01 `da_*`·`hr_*`, 02 `pj_*`, 05 `ac_*`, 06 `co_*`)을 가리키는 칸은 정수 칸만 두고 외래 키를 걸지 않는다.
  같은 폴더 안의 머리·명세, 기준과 하위 행만 외래 키를 건다. 품질(`qc_*`)·물류(`lg_*`)를 가리키는 칸도 정수 칸이다.
- 형식 약어(6.0절): 번호 `varchar(20)`, 이름 `nvarchar(100)`, 글 `nvarchar(1000)`, 코드 `char(7)`.
- `sec_grade`·`data_origin`은 설계서가 `코드`로 적었으나 구현 공통 지시 4절 7항이 정수로 정했으므로 정수다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Bit, Code, D, DT, Int, NStr, Qty, Str

from ...db import Base

# 6.0절 형식 약어
_NO = Str(20)
_NAME = NStr(100)
_TEXT = NStr(1000)


def _pk(autoincrement: bool = False):
    return mapped_column(Int, primary_key=True, autoincrement=autoincrement)


# ---------------------------------------------------------------- 6.1 생산 기준정보


class PdProc(Base, CompanyMixin, AuditMixin):
    """공정(5.1.1). 변경내역을 남긴다."""

    __tablename__ = "pd_proc"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "proc_cd"),)
    proc_seq: Mapped[int] = _pk(True)
    proc_cd: Mapped[str] = mapped_column(Str(10))
    proc_name: Mapped[str] = mapped_column(_NAME)
    proc_abbr: Mapped[str | None] = mapped_column(NStr(20))
    is_proc_insp: Mapped[bool] = mapped_column(Bit, default=False)
    is_last_default: Mapped[bool] = mapped_column(Bit, default=False)
    sort_no: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class PdRoutingType(Base, CompanyMixin, AuditMixin):
    """공정흐름유형(차수). 유형 + 차수 한 줄이 한 행이다."""

    __tablename__ = "pd_routing_type"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "routing_cd", "routing_rev"),)
    routing_seq: Mapped[int] = _pk(True)
    routing_cd: Mapped[str] = mapped_column(Str(10))
    routing_name: Mapped[str] = mapped_column(_NAME)
    routing_rev: Mapped[str] = mapped_column(Str(2))  # char(2): 01부터
    rev_name: Mapped[str | None] = mapped_column(_NAME)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class PdRoutingStep(Base, CompanyMixin, AuditMixin):
    """유형·차수별 공정 순서. 차수의 마지막 순서에 `is_last`가 자동으로 켜진다(5.1.2)."""

    __tablename__ = "pd_routing_step"
    __change_log__ = True
    routing_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_routing_type.routing_seq"), primary_key=True,
                                             autoincrement=False)
    step_no: Mapped[int] = _pk()
    proc_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_proc.proc_seq"))
    is_last: Mapped[bool] = mapped_column(Bit, default=False)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class PdItemRouting(Base, CompanyMixin, AuditMixin):
    """품목별공정흐름유형(5.1.3). 품목 하나에 기본은 하나."""

    __tablename__ = "pd_item_routing"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("item_seq", "routing_seq"),)
    item_routing_seq: Mapped[int] = _pk(True)
    item_seq: Mapped[int] = mapped_column(Int)  # 01 da_item
    routing_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_routing_type.routing_seq"))
    is_default: Mapped[bool] = mapped_column(Bit, default=False)


class PdItemProcMat(Base, CompanyMixin, AuditMixin):
    """제품별공정별소요자재(5.1.4, 2차). `unit_cd`는 칸 이름만 설계서 그대로이고 값은 01 `da_unit.unit_seq`(int)다(설계서 6절 첫머리)."""

    __tablename__ = "pd_item_proc_mat"
    item_proc_mat_seq: Mapped[int] = _pk(True)
    item_seq: Mapped[int] = mapped_column(Int)
    routing_seq: Mapped[int] = mapped_column(Int)
    step_no: Mapped[int] = mapped_column(Int)
    mat_item_seq: Mapped[int] = mapped_column(Int)
    unit_cd: Mapped[int | None] = mapped_column(Int)  # 01 da_unit.unit_seq
    qty_numer: Mapped[object] = mapped_column(Qty, default=1)
    qty_denom: Mapped[object] = mapped_column(Qty, default=1)  # 0 불가(저장 검사)
    loss_rate: Mapped[object | None] = mapped_column(Numeric(9, 4))  # % (decimal(9,4))
    out_wh_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_wh


class PdWorkcenter(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """워크센터(5.1.5). `cc_seq`는 06 코스트센터 생성 처리가 돌려준 키다."""

    __tablename__ = "pd_workcenter"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "wc_cd"),)
    wc_seq: Mapped[int] = _pk(True)
    wc_cd: Mapped[str] = mapped_column(Str(10))
    wc_name: Mapped[str] = mapped_column(_NAME)
    wc_kind: Mapped[str] = mapped_column(Code)  # 6010 워크센터구분
    prod_dept_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_dept
    os_cust_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_cust
    field_wh_seq: Mapped[int | None] = mapped_column(Int)  # 01 da_wh (창고종류 현장창고)
    cc_seq: Mapped[int | None] = mapped_column(Int)  # 06 co_cost_center
    day_capa_min: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class PdItemProcWc(Base, CompanyMixin, AuditMixin):
    """제품별공정별워크센터(5.1.6)."""

    __tablename__ = "pd_item_proc_wc"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("item_seq", "routing_seq", "step_no", "wc_seq"),)
    item_proc_wc_seq: Mapped[int] = _pk(True)
    item_seq: Mapped[int] = mapped_column(Int)
    routing_seq: Mapped[int] = mapped_column(Int)
    step_no: Mapped[int] = mapped_column(Int)
    wc_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_workcenter.wc_seq"))
    is_default: Mapped[bool] = mapped_column(Bit, default=False)
    proc_item_name: Mapped[str | None] = mapped_column(_NAME)
    proc_item_no: Mapped[str | None] = mapped_column(Str(50))
    std_time_min: Mapped[int | None] = mapped_column(Int)


class PdSiteItem(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """생산사업장별생산품목(5.1.7). `biz_unit_seq`가 생산사업장이다."""

    __tablename__ = "pd_site_item"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("biz_unit_seq", "item_seq"),)
    site_item_seq: Mapped[int] = _pk(True)
    item_seq: Mapped[int] = mapped_column(Int)
    routing_seq: Mapped[int | None] = mapped_column(Int)
    prod_dept_seq: Mapped[int | None] = mapped_column(Int)
    in_wh_seq: Mapped[int | None] = mapped_column(Int)
    is_final_insp: Mapped[bool] = mapped_column(Bit, default=True)
    is_auto_in: Mapped[bool] = mapped_column(Bit, default=True)


class PdBom(Base, CompanyMixin, AuditMixin):
    """표준 BOM(5.1.8, 2차)."""

    __tablename__ = "pd_bom"
    __table_args__ = (UniqueConstraint("parent_item_seq", "bom_rev", "serl"),)
    bom_seq: Mapped[int] = _pk(True)
    parent_item_seq: Mapped[int] = mapped_column(Int)
    bom_rev: Mapped[str] = mapped_column(Str(2))  # char(2)
    serl: Mapped[int] = mapped_column(Int)
    child_item_seq: Mapped[int] = mapped_column(Int)
    unit_cd: Mapped[int | None] = mapped_column(Int)  # 01 da_unit.unit_seq
    qty_numer: Mapped[object] = mapped_column(Qty, default=1)
    qty_denom: Mapped[object] = mapped_column(Qty, default=1)
    valid_from: Mapped[date | None] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)
    remark: Mapped[str | None] = mapped_column(_TEXT)


# ---------------------------------------------------------------- 6.3 생산의뢰·계획·작업지시


class PdReq(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """생산의뢰 머리(5.3.1). `biz_unit_seq`가 생산사업장."""

    __tablename__ = "pd_req"
    __table_args__ = (UniqueConstraint("company_seq", "req_no"),)
    req_seq: Mapped[int] = _pk(True)
    req_no: Mapped[str] = mapped_column(_NO)
    req_date: Mapped[date] = mapped_column(D)
    req_dept_seq: Mapped[int | None] = mapped_column(Int)
    req_emp_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class PdReqRow(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """생산의뢰 명세. 원천은 `from_kind = 'PJBOM'` + 02 `pj_bom` 키(`from_seq` = pjt_seq, `from_serl` = serl)."""

    __tablename__ = "pd_req_row"
    __table_args__ = (Index("ix_pd_req_row_from", "from_kind", "from_seq", "from_serl"),)
    req_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_req.req_seq"), primary_key=True, autoincrement=False)
    serl: Mapped[int] = _pk()
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_project. 비면 표준품 의뢰
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 02 pj_unit(호기)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    item_seq: Mapped[int] = mapped_column(Int)
    unit_cd: Mapped[int | None] = mapped_column(Int)  # 01 da_unit.unit_seq
    req_qty: Mapped[object] = mapped_column(Qty)
    due_date: Mapped[date | None] = mapped_column(D)
    plan_qty: Mapped[object] = mapped_column(Qty, default=0)  # 계획에 반영된 누계
    progress: Mapped[str | None] = mapped_column(Code)  # 6016 생산의뢰진행상태
    bom_level: Mapped[str | None] = mapped_column(Str(30))
    from_kind: Mapped[str | None] = mapped_column(Str(10))
    from_seq: Mapped[int | None] = mapped_column(Int)
    from_serl: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class PdPlan(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """주간생산계획(5.3.3). 확정·작업지시생성·생산중단 체크를 변경내역에 남긴다."""

    __tablename__ = "pd_plan"
    __change_log__ = True
    __table_args__ = (Index("ix_pd_plan_no", "plan_no"),)
    plan_seq: Mapped[int] = _pk(True)
    plan_no: Mapped[str] = mapped_column(Str(24))  # 반제품은 -001 가지
    parent_plan_seq: Mapped[int | None] = mapped_column(Int)
    is_semi_target: Mapped[bool] = mapped_column(Bit, default=False)
    src_kind: Mapped[str | None] = mapped_column(Code)  # 6017 원천구분(생산계획)
    req_seq: Mapped[int | None] = mapped_column(Int)
    req_serl: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    routing_seq: Mapped[int | None] = mapped_column(Int)
    plan_qty: Mapped[object] = mapped_column(Qty)
    plan_start: Mapped[date | None] = mapped_column(D)
    plan_end: Mapped[date | None] = mapped_column(D)
    due_date: Mapped[date | None] = mapped_column(D)
    prod_dept_seq: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)
    is_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DT)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    is_wo_created: Mapped[bool] = mapped_column(Bit, default=False)
    is_stopped: Mapped[bool] = mapped_column(Bit, default=False)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    src_changed: Mapped[bool] = mapped_column(Bit, default=False)  # 재료자원변경확인


class PdWorkorder(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """작업지시(5.3.4). 공정 하나에 한 건. IF-MES-02·08 통지 순번은 `mes_notice_seq` 한 열이다."""

    __tablename__ = "pd_workorder"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "wo_no"), Index("ix_pd_workorder_plan", "plan_seq", "step_no"))
    wo_seq: Mapped[int] = _pk(True)
    wo_no: Mapped[str] = mapped_column(_NO)
    wo_date: Mapped[date | None] = mapped_column(D)
    plan_seq: Mapped[int | None] = mapped_column(Int)
    step_no: Mapped[int | None] = mapped_column(Int)
    proc_seq: Mapped[int | None] = mapped_column(Int)
    routing_seq: Mapped[int | None] = mapped_column(Int)
    is_last_proc: Mapped[bool] = mapped_column(Bit, default=False)
    wc_seq: Mapped[int | None] = mapped_column(Int)
    mes_wc_cd: Mapped[str | None] = mapped_column(Str(10))
    prod_dept_seq: Mapped[int | None] = mapped_column(Int)
    work_kind: Mapped[str | None] = mapped_column(Code)  # 6011 작업구분
    item_seq: Mapped[int] = mapped_column(Int)
    wo_qty: Mapped[object] = mapped_column(Qty)
    work_date: Mapped[date | None] = mapped_column(D)
    due_date: Mapped[date | None] = mapped_column(D)
    status: Mapped[str | None] = mapped_column(Code)  # 6012 작업지시진행상태
    is_stopped: Mapped[bool] = mapped_column(Bit, default=False)
    good_qty_sum: Mapped[object] = mapped_column(Qty, default=0)
    is_proc_done: Mapped[bool] = mapped_column(Bit, default=False)
    orig_wo_seq: Mapped[int | None] = mapped_column(Int)
    ncr_seq: Mapped[int | None] = mapped_column(Int)  # qc_ncr
    # 불량 실적에서 만든 재작업 작업지시의 원 불량 실적(재작업 잔량 계산용, 설계서 6절 표에 없는 칸). 재작업 한 번(공정마다 작업지시 하나)에서 첫 공정의 작업지시에만 적는다
    src_result_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    mes_status: Mapped[str | None] = mapped_column(Code)  # 6014 MES전송상태
    mes_sent_at: Mapped[datetime | None] = mapped_column(DT)
    mes_notice_seq: Mapped[int] = mapped_column(Int, default=0)


# ---------------------------------------------------------------- 6.4 실적·투입·입고


class PdWorkResult(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """작업실적(5.4.1). MES 수신 건(`source` MES)은 ERP에서 고치지 않는다."""

    __tablename__ = "pd_work_result"
    __table_args__ = (UniqueConstraint("company_seq", "result_no"), Index("ix_pd_work_result_wo", "wo_seq"),
                      Index("ix_pd_work_result_date", "work_date"))
    result_seq: Mapped[int] = _pk(True)
    result_no: Mapped[str] = mapped_column(_NO)
    source: Mapped[str] = mapped_column(Code)  # 6013 실적원천
    work_date: Mapped[date] = mapped_column(D)
    result_dept_seq: Mapped[int | None] = mapped_column(Int)
    wo_seq: Mapped[int] = mapped_column(Int)
    wc_seq: Mapped[int | None] = mapped_column(Int)
    proc_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    prod_qty: Mapped[object] = mapped_column(Qty, default=0)
    good_qty: Mapped[object] = mapped_column(Qty, default=0)
    bad_qty: Mapped[object] = mapped_column(Qty, default=0)
    defect_type_seq: Mapped[int | None] = mapped_column(Int)  # qc_defect_type
    start_at: Mapped[datetime | None] = mapped_column(DT)
    end_at: Mapped[datetime | None] = mapped_column(DT)
    work_min: Mapped[int | None] = mapped_column(Int)
    worker_cnt: Mapped[int | None] = mapped_column(Int)
    labor_hr: Mapped[object | None] = mapped_column(Qty)
    rep_emp_seq: Mapped[int | None] = mapped_column(Int)
    lot_no: Mapped[str | None] = mapped_column(Str(40))
    valid_date: Mapped[date | None] = mapped_column(D)
    is_proc_done: Mapped[bool] = mapped_column(Bit, default=False)
    mes_seq_no: Mapped[int | None] = mapped_column(Int)
    close_kind: Mapped[str | None] = mapped_column(Str(10))
    mes_in_seq_no: Mapped[int | None] = mapped_column(Int)
    final_insp_yn: Mapped[bool] = mapped_column(Bit, default=False)
    in_status: Mapped[str | None] = mapped_column(Code)  # 6015 입고상태
    in_qty: Mapped[object] = mapped_column(Qty, default=0)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    os_slip_seq: Mapped[int | None] = mapped_column(Int)  # 05 ac_slip
    mes_recv_at: Mapped[datetime | None] = mapped_column(DT)
    is_canceled: Mapped[bool] = mapped_column(Bit, default=False)


class PdWorkLabor(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """작업공수. 06이 배부기준 "프로젝트 공수"로 직접 읽는다(6.4절)."""

    __tablename__ = "pd_work_labor"
    __table_args__ = (Index("ix_pd_work_labor_pjt", "pjt_seq", "unit_seq"), Index("ix_pd_work_labor_date", "work_date"))
    result_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_work_result.result_seq"), primary_key=True,
                                            autoincrement=False)
    emp_seq: Mapped[int] = _pk()  # 01 hr_emp
    work_min: Mapped[int | None] = mapped_column(Int)
    labor_hr: Mapped[object | None] = mapped_column(Qty)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    wc_seq: Mapped[int | None] = mapped_column(Int)
    work_date: Mapped[date | None] = mapped_column(D)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    mes_seq_no: Mapped[int | None] = mapped_column(Int)


class PdMatInput(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """자재투입. 프로젝트 작업지시의 투입은 추적용이고 수불을 만들지 않는다(4.2절, `ledger_yn` = 0)."""

    __tablename__ = "pd_mat_input"
    result_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_work_result.result_seq"), primary_key=True,
                                            autoincrement=False)
    serl: Mapped[int] = _pk()
    mat_item_seq: Mapped[int] = mapped_column(Int)
    unit_cd: Mapped[int | None] = mapped_column(Int)  # 01 da_unit.unit_seq
    req_qty: Mapped[object | None] = mapped_column(Qty)
    input_qty: Mapped[object] = mapped_column(Qty, default=0)
    lot_seq: Mapped[int | None] = mapped_column(Int)  # lg_lot
    field_wh_seq: Mapped[int | None] = mapped_column(Int)
    source: Mapped[str | None] = mapped_column(Code)  # 6013
    out_kind: Mapped[str | None] = mapped_column(Str(10))  # 'PJOUT' 또는 'PDMAT'
    out_seq: Mapped[int | None] = mapped_column(Int)
    out_serl: Mapped[int | None] = mapped_column(Int)
    ledger_yn: Mapped[bool] = mapped_column(Bit, default=False)
    mes_seq_no: Mapped[int | None] = mapped_column(Int)
    mes_ref_text: Mapped[str | None] = mapped_column(NStr(200))
    remark: Mapped[str | None] = mapped_column(_TEXT)


class PdMesSeq(Base, CompanyMixin, AuditMixin):
    """MES 통지별 마지막으로 받은 순번(IF-MES-03·06, 연동 계약 6절 "순서"). `qc_proc_insp_seq`와 같은 꼴이다.

    - `seq_kind` `RESULT`: 키는 실적번호. 받은 적 없는 실적의 취소도 순번이 남아, 취소보다 늦게 온 더 작은 순번의 원본 실적이 살아나지 않는다.
    - `seq_kind` `INPUT`: 키는 `실적번호|자재번호|LotNo`. 투입수량 0으로 지운 뒤 늦게 온 더 작은 순번의 옛 통지가 투입을 되살리지 못한다.
    집계·판정·원가는 이 테이블을 세지 않는다.
    """

    __tablename__ = "pd_mes_seq"
    __table_args__ = (UniqueConstraint("company_seq", "seq_kind", "if_key"),)
    seq_id: Mapped[int] = _pk(True)
    seq_kind: Mapped[str] = mapped_column(Str(10))
    if_key: Mapped[str] = mapped_column(Str(120))
    mes_seq_no: Mapped[int] = mapped_column(Int)
    is_canceled: Mapped[bool] = mapped_column(Bit, default=False)  # 취소(RESULT)·0으로 지움(INPUT)으로 받은 순번


class PdProdIn(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """생산입고 머리(5.4.10)."""

    __tablename__ = "pd_prod_in"
    __table_args__ = (UniqueConstraint("company_seq", "prod_in_no"),)
    prod_in_seq: Mapped[int] = _pk(True)
    prod_in_no: Mapped[str] = mapped_column(_NO)
    in_date: Mapped[date] = mapped_column(D)
    in_dept_seq: Mapped[int | None] = mapped_column(Int)
    in_emp_seq: Mapped[int | None] = mapped_column(Int)
    is_auto: Mapped[bool] = mapped_column(Bit, default=False)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class PdProdInRow(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """생산입고 명세. 수불 원장의 원천 `PDIN`(`prod_in_seq`, `serl`)."""

    __tablename__ = "pd_prod_in_row"
    prod_in_seq: Mapped[int] = mapped_column(Int, ForeignKey("pd_prod_in.prod_in_seq"), primary_key=True,
                                             autoincrement=False)
    serl: Mapped[int] = _pk()
    wo_seq: Mapped[int | None] = mapped_column(Int)
    result_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    in_qty: Mapped[object] = mapped_column(Qty)
    wh_seq: Mapped[int] = mapped_column(Int)
    result_dept_seq: Mapped[int | None] = mapped_column(Int)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    insp_status: Mapped[str | None] = mapped_column(Code)  # 6030 검사구분
    final_insp_seq: Mapped[int | None] = mapped_column(Int)  # qc_final_insp
    valid_date: Mapped[date | None] = mapped_column(D)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    is_valued: Mapped[bool] = mapped_column(Bit, default=False)
    remark: Mapped[str | None] = mapped_column(_TEXT)
