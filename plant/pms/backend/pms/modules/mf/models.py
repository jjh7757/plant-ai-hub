"""제조확장(mf) 테이블 12개 — PMS 설계서 05 6절(6.2~6.13절, 6.14절 목록과 같다). 컬럼 이름·형식·색인은 설계서 그대로다. 모두 1차다.

- 공통 컬럼(6절 머리말): 업무 테이블은 `AuditMixin`(created_*·updated_*). 한 번 쌓으면 고치지 않는 이력(`mf_unit_hist`, `mf_ncr_log`,
  `mf_mat_due_hist`)은 `CreatedMixin`(created_at만)이다. `company_seq`·`biz_unit_seq`는 없고 `__change_log__`도 켜지 않는다.
- 코드값 칸(`…_cd`, char(7))은 `sy_code.code_cd`를 외래 키로 건다. 괄호 안은 대분류(3.1절).
- 이 모듈 안의 테이블끼리는 외래 키를 건다. 다른 모듈의 테이블(`sy_user`, `pj_project`, `wb_task`, `is_issue`)을 가리키는 칸과
  작업 키(`task_key`, GUID 문자열)는 외래 키 없이 정수·문자열 칸으로만 둔다(모듈을 따로 만들 수 있게).
- `mf_ncr.issue_seq`(04 이슈)·`module_seq`·`task_key`·`mf_insp.task_key`는 외래 키가 없다. 모듈 행은 지움 표시로만 남지만 설계서가 "연결 작업에서 올라가 찾은 값"이라
  적어 정수 칸으로 두었다.
- 수량 칸은 설계서가 `decimal(18,3)`으로 적었으나 ERP 개요 4.7절(수량 소수 5자리)과 공용 타입 `Qty`(19,5)를 따랐다(05 12절).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, CreatedMixin
from plant_common.db.types import Bit, Char, Code, D, DT, Int, NStr, Qty, SmallInt, Str

from ...db import Base


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


# ---------------------------------------------------------------- 6.2~6.4 호기와 납품품목


class MfUnit(Base, AuditMixin):
    """호기(설비). 개요 6.1절의 `unit_seq`."""

    __tablename__ = "mf_unit"
    __table_args__ = (UniqueConstraint("pjt_seq", "erp_unit_no"),)
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)  # 02 pj_project
    erp_unit_no: Mapped[str] = mapped_column(NStr(40))  # `프로젝트번호-NN`. 받은 값 그대로
    unit_order: Mapped[int | None] = mapped_column(SmallInt)
    unit_name: Mapped[str | None] = mapped_column(NStr(100))
    spec: Mapped[str | None] = mapped_column(NStr(100))
    orig_deliv_date: Mapped[date | None] = mapped_column(D)  # 처음 받은 납품예정일. 다시 바뀌지 않는다
    deliv_plan_date: Mapped[date | None] = mapped_column(D)  # 현재 납품예정일. IF-PMS-03으로 바뀐다
    ship_status: Mapped[str] = mapped_column(Char(1), default="N")  # N 미납품, Y 납품
    deliv_date: Mapped[date | None] = mapped_column(D)
    deliv_inv_no: Mapped[str | None] = mapped_column(NStr(30))
    base_due_date: Mapped[date | None] = mapped_column(D)  # 기준 납기. 납품 때 고정(7.7절)
    ship_ms_key: Mapped[str | None] = mapped_column(Str(36))  # 출하 마일스톤 task_key(guid)
    judge_ship_date: Mapped[date | None] = mapped_column(D)
    judge_float_days: Mapped[int | None] = mapped_column(Int)
    due_judge_cd: Mapped[str | None] = code_col(nullable=True)  # 5008 납기 판정
    judged_at: Mapped[datetime | None] = mapped_column(DT)
    last_rev: Mapped[str | None] = mapped_column(Char(2))  # IF-PMS-02/03의 프로젝트 차수
    sec_grade: Mapped[str] = code_col()  # 1008. 받은 값보다 낮출 수 없다
    data_origin: Mapped[str] = code_col()  # 1009
    if_request_id: Mapped[str | None] = mapped_column(Char(36))


class MfUnitHist(Base, CreatedMixin):
    """호기 변경 이력. 지우거나 고치지 않는다."""

    __tablename__ = "mf_unit_hist"
    unit_hist_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))
    pjt_rev: Mapped[str | None] = mapped_column(Char(2))
    change_kind: Mapped[str] = mapped_column(Str(20))  # CREATE, DELIV_DATE, NAME, SPEC, SHIP, SHIP_CANCEL
    before_val: Mapped[str | None] = mapped_column(NStr(200))
    after_val: Mapped[str | None] = mapped_column(NStr(200))
    if_no: Mapped[str | None] = mapped_column(Str(12))  # IF-PMS-02, IF-PMS-03, IF-PMS-09
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class MfDelivItem(Base, AuditMixin):
    """납품품목. ERP `pj_deliv_item`의 현재 차수 행만 둔다."""

    __tablename__ = "mf_deliv_item"
    __table_args__ = (UniqueConstraint("pjt_seq", "erp_serl"),)
    deliv_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    erp_serl: Mapped[int] = mapped_column(Int)  # ERP 납품품목 행 번호. 차수가 바뀌어도 같은 행은 같은 번호
    unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))  # 호기 없는 납품품목(예비품 등)은 비움
    deliv_kind_name: Mapped[str | None] = mapped_column(NStr(50))  # ERP 납품구분(7005) 이름 그대로
    item_no: Mapped[str | None] = mapped_column(NStr(40))
    item_name: Mapped[str | None] = mapped_column(NStr(200))
    spec: Mapped[str | None] = mapped_column(NStr(100))
    qty_unit: Mapped[str | None] = mapped_column(NStr(20))
    qty: Mapped[Decimal | None] = mapped_column(Qty)
    deliv_plan_date: Mapped[date | None] = mapped_column(D)
    orig_deliv_date: Mapped[date | None] = mapped_column(D)
    delivered_qty: Mapped[Decimal] = mapped_column(Qty, default=0)  # IF-PMS-09 출고 − 출고취소의 합. PMS가 센다
    last_deliv_date: Mapped[date | None] = mapped_column(D)
    is_unit_item: Mapped[bool] = mapped_column(Bit, default=False)  # 호기가 달린 행 중 품번이 호기번호(또는 프로젝트 품목 품번)와 같은 행
    non_sales_yn: Mapped[bool] = mapped_column(Bit, default=False)
    is_gone: Mapped[bool] = mapped_column(Bit, default=False)  # 다음 차수에서 오지 않은 행. 지우지 않는다


# ---------------------------------------------------------------- 6.5 모듈


class MfModule(Base, AuditMixin):
    """모듈. 모듈 작업 하나에 한 행."""

    __tablename__ = "mf_module"
    __table_args__ = (UniqueConstraint("task_key"), UniqueConstraint("unit_seq", "module_no"))
    module_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_seq: Mapped[int] = mapped_column(Int)  # 02 wb_task
    task_key: Mapped[str] = mapped_column(Str(36))  # 02 모듈 작업의 키(guid)
    unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))
    module_no: Mapped[str] = mapped_column(Str(10))  # `MOD-01` 식. 호기 안 순번. 지워진 번호는 다시 쓰지 않는다
    module_kind_cd: Mapped[str | None] = code_col(nullable=True)  # 5001
    erp_item_no: Mapped[str | None] = mapped_column(NStr(40))
    erp_item_name: Mapped[str | None] = mapped_column(NStr(200))
    route_memo: Mapped[str | None] = mapped_column(NStr(50))
    memo: Mapped[str | None] = mapped_column(NStr(500))
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.6~6.8 검사와 부적합


class MfInsp(Base, AuditMixin):
    """검사 결과. IF-PMS-08 품질 부분의 검사 하나에 한 행."""

    __tablename__ = "mf_insp"
    __table_args__ = (UniqueConstraint("pjt_seq", "insp_no"),)
    insp_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    insp_no: Mapped[str] = mapped_column(NStr(30))  # MES 번호
    recv_task_key: Mapped[str | None] = mapped_column(Str(36))
    task_key: Mapped[str | None] = mapped_column(Str(36))  # 찾은 작업. 못 찾으면 비움
    unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))
    proc_name: Mapped[str | None] = mapped_column(NStr(50))
    judge_cd: Mapped[str | None] = code_col(nullable=True)  # 5002
    judge_raw: Mapped[str | None] = mapped_column(NStr(20))
    insp_date: Mapped[date | None] = mapped_column(D)
    insp_party: Mapped[str | None] = mapped_column(NStr(20))
    report_no: Mapped[str | None] = mapped_column(NStr(40))
    repair_rev: Mapped[str | None] = mapped_column(Str(5))
    ncr_no: Mapped[str | None] = mapped_column(NStr(30))
    is_gone: Mapped[bool] = mapped_column(Bit, default=False)  # ERP에서 없어짐(검사 취소. 7.3절 6). 지우지 않는다
    last_batch_id: Mapped[str | None] = mapped_column(Str(30))  # 이 줄을 마지막으로 반영한 본문의 배치 번호(`QC{YYYYMMDD}-{순번}`). 없는 본문이면 비움
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class MfNcr(Base, AuditMixin):
    """공정 부적합."""

    __tablename__ = "mf_ncr"
    __table_args__ = (UniqueConstraint("pjt_seq", "ncr_no"),)
    ncr_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    ncr_no: Mapped[str] = mapped_column(NStr(30))  # MES 번호
    found_insp_no: Mapped[str | None] = mapped_column(NStr(30))
    recv_task_key: Mapped[str | None] = mapped_column(Str(36))
    task_key: Mapped[str | None] = mapped_column(Str(36))  # 연결된 작업
    link_src: Mapped[str] = mapped_column(Char(1), default="N")  # A 자동, M 수동, N 미연결
    link_by: Mapped[int | None] = mapped_column(Int)  # sy_user. 수동일 때만
    link_at: Mapped[datetime | None] = mapped_column(DT)
    link_dept_seq: Mapped[int | None] = mapped_column(Int)  # dept_of()
    module_seq: Mapped[int | None] = mapped_column(Int)  # 연결 작업의 가장 가까운 모듈 조상. 없으면 비움
    unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))
    proc_name: Mapped[str | None] = mapped_column(NStr(50))
    disp_kind_cd: Mapped[str | None] = code_col(nullable=True)  # 5003. 아직 정해지지 않았으면 비움
    status_cd: Mapped[str | None] = code_col(nullable=True)  # 5004. 모르는 글자면 비우고 `status_raw`를 보인다(7.1절)
    status_raw: Mapped[str | None] = mapped_column(NStr(20))
    is_open: Mapped[bool] = mapped_column(Bit, default=True)  # 미결 여부. 모르는 상태값이면 미결
    issue_date: Mapped[date | None] = mapped_column(D)
    content: Mapped[str | None] = mapped_column(NStr(1000))
    target_desc: Mapped[str | None] = mapped_column(NStr(200))
    defect_type: Mapped[str | None] = mapped_column(NStr(50))
    defect_cause: Mapped[str | None] = mapped_column(NStr(50))
    repair_rev: Mapped[str | None] = mapped_column(Str(5))
    qty: Mapped[Decimal | None] = mapped_column(Qty)
    rework_wo_no: Mapped[str | None] = mapped_column(NStr(30))
    closed_date: Mapped[date | None] = mapped_column(D)
    issue_seq: Mapped[int | None] = mapped_column(Int)  # 04 issue_create가 돌려준 번호
    gr_blocker: Mapped[bool] = mapped_column(Bit, default=False)
    if_seq_no: Mapped[int | None] = mapped_column(Int)  # ERP 통지 순번. 처리한 순번보다 작은 것은 무시
    is_gone: Mapped[bool] = mapped_column(Bit, default=False)  # ERP에서 없어짐(부적합 취소. 7.3절 6). 지우지 않고 미결만 끈다
    last_batch_id: Mapped[str | None] = mapped_column(Str(30))  # 이 줄을 마지막으로 반영한 본문의 배치 번호(`QC{YYYYMMDD}-{순번}`). 없는 본문이면 비움
    sec_grade: Mapped[str] = code_col()  # 1008
    data_origin: Mapped[str] = code_col()  # 1009
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class MfNcrLog(Base, CreatedMixin):
    """부적합 상태 이력. 상태나 처리유형이 바뀐 수신마다 한 줄. 지우거나 고치지 않는다."""

    __tablename__ = "mf_ncr_log"
    ncr_log_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    ncr_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_ncr.ncr_seq"))
    status_cd: Mapped[str | None] = code_col(nullable=True)  # 5004
    disp_kind_cd: Mapped[str | None] = code_col(nullable=True)  # 5003
    issue_action: Mapped[str | None] = mapped_column(Str(10))  # CREATE, UPDATE, CLOSE, REOPEN, 없음이면 비움
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.9~6.12 조달


class MfMat(Base, AuditMixin):
    """조달 자재(자재 × 호기). 호기 공통 줄은 `erp_unit_no`를 빈 문자열로 둔다."""

    __tablename__ = "mf_mat"
    __table_args__ = (UniqueConstraint("pjt_seq", "erp_bom_serl", "erp_unit_no"),)
    mat_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    erp_bom_serl: Mapped[int] = mapped_column(Int)
    erp_unit_no: Mapped[str] = mapped_column(NStr(40), default="")
    unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))  # 호기 공통이면 비움
    supply_kind_cd: Mapped[str | None] = code_col(nullable=True)  # 5006
    item_no: Mapped[str | None] = mapped_column(NStr(40))
    item_name: Mapped[str | None] = mapped_column(NStr(200))
    spec: Mapped[str | None] = mapped_column(NStr(100))
    qty_unit: Mapped[str | None] = mapped_column(NStr(20))
    need_qty: Mapped[Decimal | None] = mapped_column(Qty)
    stage_cd: Mapped[str | None] = code_col(nullable=True)  # 5005
    req_qty: Mapped[Decimal | None] = mapped_column(Qty)
    appr_qty: Mapped[Decimal | None] = mapped_column(Qty)
    po_qty: Mapped[Decimal | None] = mapped_column(Qty)
    dlv_qty: Mapped[Decimal | None] = mapped_column(Qty)
    in_qty: Mapped[Decimal | None] = mapped_column(Qty)
    last_po_no: Mapped[str | None] = mapped_column(NStr(30))
    vendor_name: Mapped[str | None] = mapped_column(NStr(100))
    orig_due_date: Mapped[date | None] = mapped_column(D)
    cur_due_date: Mapped[date | None] = mapped_column(D)
    due_shift_days: Mapped[int | None] = mapped_column(Int)  # 현재 − 최초. PMS가 계산
    erp_delay_days: Mapped[int | None] = mapped_column(Int)
    alert_level: Mapped[int] = mapped_column(SmallInt, default=0)  # 0 정상, 1 주의, 2 경고, 9 확인함(7.5절)
    is_gone: Mapped[bool] = mapped_column(Bit, default=False)  # ERP에서 없어짐(7.4절)
    last_batch_id: Mapped[str | None] = mapped_column(Str(30))
    sec_grade: Mapped[str] = code_col()  # 1008
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class MfMatDueHist(Base, CreatedMixin):
    """자재 납품예정일 변경 이력. 받은 현재 납품예정일이 지난 값과 다를 때 한 줄."""

    __tablename__ = "mf_mat_due_hist"
    due_hist_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    mat_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_mat.mat_seq"))
    before_date: Mapped[date | None] = mapped_column(D)
    after_date: Mapped[date | None] = mapped_column(D)
    shift_days: Mapped[int | None] = mapped_column(Int)  # 뒤 − 전
    po_no: Mapped[str | None] = mapped_column(NStr(30))
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class MfMatLink(Base, AuditMixin):
    """자재 ↔ 작업 연결. 자재 하나에 한 행(키 = `mat_seq`)."""

    __tablename__ = "mf_mat_link"
    mat_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_mat.mat_seq"), primary_key=True)
    proc_task_key: Mapped[str | None] = mapped_column(Str(36))  # 조달 작업
    use_task_key: Mapped[str | None] = mapped_column(Str(36))  # 소요 작업
    linked_by: Mapped[int | None] = mapped_column(Int)  # sy_user
    linked_at: Mapped[datetime | None] = mapped_column(DT)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # dept_of()
    note: Mapped[str | None] = mapped_column(NStr(200))


class MfMatAlert(Base, AuditMixin):
    """조달 경고 한 번. 풀리면 닫고 다시 잡히면 새 줄을 연다."""

    __tablename__ = "mf_mat_alert"
    __table_args__ = (UniqueConstraint("mat_seq", "alert_kind_cd", "opened_at"),)
    alert_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    mat_seq: Mapped[int] = mapped_column(Int, ForeignKey("mf_mat.mat_seq"))
    alert_kind_cd: Mapped[str] = code_col()  # 5007
    opened_at: Mapped[date] = mapped_column(D)
    cur_days: Mapped[int | None] = mapped_column(Int)
    max_days: Mapped[int | None] = mapped_column(Int)
    notified_at: Mapped[datetime | None] = mapped_column(DT)
    notified_days: Mapped[int | None] = mapped_column(Int)
    ack_by: Mapped[int | None] = mapped_column(Int)
    ack_at: Mapped[datetime | None] = mapped_column(DT)
    ack_dept_seq: Mapped[int | None] = mapped_column(Int)
    ack_memo: Mapped[str | None] = mapped_column(NStr(300))
    ack_days: Mapped[int | None] = mapped_column(Int)
    closed_at: Mapped[date | None] = mapped_column(D)  # 비어 있으면 열린 경고


# ---------------------------------------------------------------- 6.13 출하


class MfShipment(Base, AuditMixin):
    """출하 실적. IF-PMS-09의 연동 키(거래명세서번호 + 행 + 구분 순번)와 같다."""

    __tablename__ = "mf_shipment"
    __table_args__ = (UniqueConstraint("inv_no", "inv_serl", "seq_no"),)
    ship_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pjt_seq: Mapped[int] = mapped_column(Int)
    inv_no: Mapped[str] = mapped_column(NStr(30))
    inv_serl: Mapped[int] = mapped_column(Int)
    seq_no: Mapped[int] = mapped_column(Int)
    ship_kind_cd: Mapped[str] = code_col()  # 5009
    unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_unit.unit_seq"))
    deliv_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("mf_deliv_item.deliv_seq"))
    item_no: Mapped[str | None] = mapped_column(NStr(40))
    item_name: Mapped[str | None] = mapped_column(NStr(200))
    deliv_date: Mapped[date | None] = mapped_column(D)
    qty: Mapped[Decimal | None] = mapped_column(Qty)  # 출고취소도 양수로 받고 구분 부호로 뺀다
    if_request_id: Mapped[str | None] = mapped_column(Char(36))
    recv_at: Mapped[datetime | None] = mapped_column(DT)
