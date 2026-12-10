"""품질(qc) 테이블 — ERP 04 6.2(품질 기준정보)·6.5(품질 결과)절.

- 이름·칸·형식은 설계서 글자 그대로. 다른 모듈(01·02·03·pd·lg)을 가리키는 칸은 정수 칸만 두고 외래 키를 걸지 않는다.
  같은 폴더 안의 기준 → 하위 행만 외래 키를 건다(`qc_defect_type.insp_item_seq` 등은 비워 둘 수 있어 걸지 않는다).
- 수입검사·최종검사는 머리 테이블이 없다. 머리 값은 같은 `insp_no`의 행에 함께 둔다(6.5절).
- `sec_grade`·`data_origin`은 정수(구현 공통 지시 4절 7항).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Bit, Char, Code, D, DT, Int, NStr, NText, Qty, Str

from ...db import Base

_NO = Str(20)
_NAME = NStr(100)
_TEXT = NStr(1000)


def _pk(autoincrement: bool = False):
    return mapped_column(Int, primary_key=True, autoincrement=autoincrement)


# ---------------------------------------------------------------- 6.2 품질 기준정보


class QcInspItem(Base, CompanyMixin, AuditMixin):
    """검사항목(5.2.1 탭 1). 검사종류는 체크 세 칸."""

    __tablename__ = "qc_insp_item"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "insp_item_cd"),)
    insp_item_seq: Mapped[int] = _pk(True)
    insp_item_cd: Mapped[str] = mapped_column(Str(10))
    insp_item_name: Mapped[str] = mapped_column(_NAME)
    is_incoming: Mapped[bool] = mapped_column(Bit, default=False)
    is_process: Mapped[bool] = mapped_column(Bit, default=False)
    is_final: Mapped[bool] = mapped_column(Bit, default=False)
    method: Mapped[str | None] = mapped_column(NStr(50))
    judge_kind: Mapped[str | None] = mapped_column(Char(1))  # P 합부, N 수치
    std_value: Mapped[str | None] = mapped_column(NStr(50))
    lower_limit: Mapped[object | None] = mapped_column(Qty)
    upper_limit: Mapped[object | None] = mapped_column(Qty)
    unit_name: Mapped[str | None] = mapped_column(NStr(20))
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class QcProcInspItem(Base, CompanyMixin, AuditMixin):
    """공정별검사항목(5.2.2). `proc_seq`는 `pd_proc`(공정검사여부가 켜진 공정)이다.

    키는 (`proc_seq`, `insp_item_seq`, `insp_party`)다(6.2절, 2026-12-09). 같은 공정·검사항목에 검사주체가 둘 이상일 수 있다(7.6절).
    """

    __tablename__ = "qc_proc_insp_item"
    __change_log__ = True
    proc_seq: Mapped[int] = _pk()
    insp_item_seq: Mapped[int] = _pk()
    insp_party: Mapped[str] = mapped_column(Code, primary_key=True)  # 6032 검사주체
    sort_no: Mapped[int | None] = mapped_column(Int)
    witness_kind: Mapped[str | None] = mapped_column(Code)  # 6033 입회구분
    is_required: Mapped[bool] = mapped_column(Bit, default=False)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class QcDefectType(Base, CompanyMixin, AuditMixin):
    """불량유형(5.2.1 탭 2). 코드는 MES의 불량코드와 같다."""

    __tablename__ = "qc_defect_type"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "defect_type_cd"),)
    defect_type_seq: Mapped[int] = _pk(True)
    defect_type_cd: Mapped[str] = mapped_column(Str(10))
    defect_type_name: Mapped[str] = mapped_column(_NAME)
    insp_item_seq: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class QcDefectCause(Base, CompanyMixin, AuditMixin):
    """불량원인(5.2.1 탭 3)."""

    __tablename__ = "qc_defect_cause"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "defect_cause_cd"),)
    defect_cause_seq: Mapped[int] = _pk(True)
    defect_cause_cd: Mapped[str] = mapped_column(Str(10))
    defect_cause_name: Mapped[str] = mapped_column(_NAME)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


# ---------------------------------------------------------------- 6.5 품질 결과


class QcInspReq(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """검사의뢰. 이 테이블은 `qc.services.create_insp_req`로만 만든다(6.5절)."""

    __tablename__ = "qc_insp_req"
    __table_args__ = (UniqueConstraint("company_seq", "insp_req_no"),
                      Index("ix_qc_insp_req_src", "src_kind", "src_seq", "src_serl"))
    insp_req_seq: Mapped[int] = _pk(True)
    insp_req_no: Mapped[str] = mapped_column(_NO)
    req_date: Mapped[date] = mapped_column(D)
    insp_kind: Mapped[str] = mapped_column(Code)  # 6031 검사종류(수입검사·최종검사)
    src_kind: Mapped[str] = mapped_column(Str(10))  # 'PUDELV'(03 pu_delv_row) 또는 'PDRES'(pd_work_result)
    src_seq: Mapped[int] = mapped_column(Int)
    src_serl: Mapped[int | None] = mapped_column(Int)
    cust_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    req_qty: Mapped[object] = mapped_column(Qty)
    insp_qty: Mapped[object] = mapped_column(Qty, default=0)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    insp_status: Mapped[str | None] = mapped_column(Code)  # 6030 검사구분(미검사·합격·불합격)


class QcIncomingInsp(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """수입검사(5.5.2). 키 (`insp_seq`, `serl`), 머리 값은 같은 `insp_no`의 행에 함께 둔다."""

    __tablename__ = "qc_incoming_insp"
    __table_args__ = (Index("ix_qc_incoming_insp_no", "insp_no"), Index("ix_qc_incoming_insp_req", "insp_req_seq"))
    insp_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    insp_no: Mapped[str] = mapped_column(_NO)
    insp_date: Mapped[date] = mapped_column(D)
    insp_dept_seq: Mapped[int | None] = mapped_column(Int)
    inspector_seq: Mapped[int | None] = mapped_column(Int)
    insp_req_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    insp_qty: Mapped[object] = mapped_column(Qty)
    pass_qty: Mapped[object] = mapped_column(Qty, default=0)
    fail_qty: Mapped[object] = mapped_column(Qty, default=0)
    judge: Mapped[str | None] = mapped_column(Code)  # 6034 판정
    lot_seq: Mapped[int | None] = mapped_column(Int)
    mtr_checked: Mapped[bool] = mapped_column(Bit, default=False)
    defect_type_seq: Mapped[int | None] = mapped_column(Int)
    defect_cause_seq: Mapped[int | None] = mapped_column(Int)
    item_results: Mapped[str | None] = mapped_column(NText)  # 항목별 측정값 JSON
    pu_in_ref: Mapped[str | None] = mapped_column(Str(40))  # 03 구매입고 생성 처리가 돌려준 입고 행 키
    remark: Mapped[str | None] = mapped_column(_TEXT)


class QcFinalInsp(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """최종검사(5.5.3). 구성은 수입검사와 같다."""

    __tablename__ = "qc_final_insp"
    __table_args__ = (Index("ix_qc_final_insp_no", "insp_no"), Index("ix_qc_final_insp_req", "insp_req_seq"))
    insp_seq: Mapped[int] = _pk()
    serl: Mapped[int] = _pk()
    insp_no: Mapped[str] = mapped_column(_NO)
    insp_date: Mapped[date] = mapped_column(D)
    insp_dept_seq: Mapped[int | None] = mapped_column(Int)
    inspector_seq: Mapped[int | None] = mapped_column(Int)
    insp_req_seq: Mapped[int | None] = mapped_column(Int)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    result_seq: Mapped[int | None] = mapped_column(Int)
    item_seq: Mapped[int] = mapped_column(Int)
    insp_qty: Mapped[object] = mapped_column(Qty)
    pass_qty: Mapped[object] = mapped_column(Qty, default=0)
    fail_qty: Mapped[object] = mapped_column(Qty, default=0)
    judge: Mapped[str | None] = mapped_column(Code)  # 6034
    proc_insp_judge: Mapped[str | None] = mapped_column(Code)  # 저장 시점의 공정검사 최종판정
    open_ncr_cnt: Mapped[int] = mapped_column(Int, default=0)
    lot_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    defect_type_seq: Mapped[int | None] = mapped_column(Int)
    defect_cause_seq: Mapped[int | None] = mapped_column(Int)
    item_results: Mapped[str | None] = mapped_column(NText)
    prod_in_seq: Mapped[int | None] = mapped_column(Int)
    prod_in_serl: Mapped[int | None] = mapped_column(Int)
    remark: Mapped[str | None] = mapped_column(_TEXT)


class QcProcInsp(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """프로젝트 공정검사 결과(MES 수신, IF-MES-07). 한 줄은 검사 하나의 검사항목 하나다."""

    __tablename__ = "qc_proc_insp"
    __table_args__ = (UniqueConstraint("company_seq", "mes_insp_no", "insp_item_seq"),
                      Index("ix_qc_proc_insp_wo", "wo_seq"), Index("ix_qc_proc_insp_plan", "plan_seq", "proc_seq"))
    proc_insp_seq: Mapped[int] = _pk(True)
    mes_insp_no: Mapped[str] = mapped_column(_NO)
    insp_date: Mapped[date | None] = mapped_column(D)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    plan_seq: Mapped[int | None] = mapped_column(Int)
    proc_seq: Mapped[int | None] = mapped_column(Int)
    insp_kind: Mapped[str | None] = mapped_column(Code)  # 6031
    insp_item_seq: Mapped[int] = mapped_column(Int)
    result_value: Mapped[str | None] = mapped_column(NStr(50))
    item_judge: Mapped[str | None] = mapped_column(Code)  # 6034
    insp_judge: Mapped[str | None] = mapped_column(Code)  # 6034
    insp_party: Mapped[str | None] = mapped_column(Code)  # 6032
    witness_kind: Mapped[str | None] = mapped_column(Code)  # 6033
    inspector_name: Mapped[str | None] = mapped_column(_NAME)
    inspector_seq: Mapped[int | None] = mapped_column(Int)
    report_no: Mapped[str | None] = mapped_column(Str(40))
    repair_rev: Mapped[str | None] = mapped_column(Str(5))
    ncr_seq: Mapped[int | None] = mapped_column(Int)
    link_insp_no: Mapped[str | None] = mapped_column(_NO)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    mes_seq_no: Mapped[int | None] = mapped_column(Int)
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class QcProcInspSeq(Base, CompanyMixin, AuditMixin):
    """검사번호별 마지막으로 받은 통지 순번(IF-MES-07). 줄이 없는 검사번호의 취소(항목 0줄)도 순번을 남겨, 뒤늦게 온 더 작은 순번의 정정이 취소를 되살리지 못하게 한다.

    판정·차단 조건·PMS 본문은 이 테이블을 세지 않는다(검사 줄 `qc_proc_insp`만 센다).
    """

    __tablename__ = "qc_proc_insp_seq"
    __table_args__ = (UniqueConstraint("company_seq", "mes_insp_no"),)
    seq_id: Mapped[int] = _pk(True)
    mes_insp_no: Mapped[str] = mapped_column(_NO)
    mes_seq_no: Mapped[int] = mapped_column(Int)
    is_canceled: Mapped[bool] = mapped_column(Bit, default=False)


class QcNcr(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    """부적합(MES 수신, IF-MES-07). 내용·처리유형·상태는 MES가 원천이고 ERP는 고치지 않는다."""

    __tablename__ = "qc_ncr"
    __table_args__ = (UniqueConstraint("company_seq", "ncr_no"), Index("ix_qc_ncr_unit", "unit_seq"),
                      Index("ix_qc_ncr_wo", "wo_seq"))
    ncr_seq: Mapped[int] = _pk(True)
    ncr_no: Mapped[str] = mapped_column(_NO)
    issue_date: Mapped[date | None] = mapped_column(D)
    wo_seq: Mapped[int | None] = mapped_column(Int)
    proc_seq: Mapped[int | None] = mapped_column(Int)
    found_insp_no: Mapped[str | None] = mapped_column(_NO)
    target_desc: Mapped[str | None] = mapped_column(NStr(200))
    lot_seq: Mapped[int | None] = mapped_column(Int)
    content: Mapped[str | None] = mapped_column(_TEXT)
    defect_type_seq: Mapped[int | None] = mapped_column(Int)
    defect_cause_seq: Mapped[int | None] = mapped_column(Int)
    disp_kind: Mapped[str | None] = mapped_column(Code)  # 6035 부적합처리유형
    disp_confirmed: Mapped[bool] = mapped_column(Bit, default=False)
    repair_rev: Mapped[str | None] = mapped_column(Str(5))
    qty: Mapped[object | None] = mapped_column(Qty)
    status: Mapped[str | None] = mapped_column(Code)  # 6036 부적합상태
    closed_date: Mapped[date | None] = mapped_column(D)
    close_kind: Mapped[str | None] = mapped_column(Str(20))
    rework_wo_seq: Mapped[int | None] = mapped_column(Int)
    scrap_etc_seq: Mapped[int | None] = mapped_column(Int)
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    unit_seq: Mapped[int | None] = mapped_column(Int)
    wbs_key: Mapped[str | None] = mapped_column(Str(36))
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    mes_seq_no: Mapped[int | None] = mapped_column(Int)
    recv_at: Mapped[datetime | None] = mapped_column(DT)


class QcNcrRework(Base, CompanyMixin, AuditMixin):
    """부적합별 재작업지시 이력. 부적합 하나에 보수 차수(R1, R2 …)마다 재작업지시를 하나씩 열 수 있어 어느 차수의 재작업지시인지 기억한다.
    `repair_rev`는 재작업지시를 만들 때의 `qc_ncr.repair_rev` 숫자(`R2` → 2, 비어 있으면 0). `wo_seq`는 그 재작업지시의 첫 작업지시다.
    `qc_ncr.rework_wo_seq`는 이 이력의 가장 최근 줄을 가리킨다(ERP가 채움)."""

    __tablename__ = "qc_ncr_rework"
    __table_args__ = (UniqueConstraint("ncr_seq", "repair_rev"),)
    ncr_rework_seq: Mapped[int] = _pk(True)
    ncr_seq: Mapped[int] = mapped_column(Int)
    repair_rev: Mapped[int] = mapped_column(Int, default=0)
    wo_seq: Mapped[int] = mapped_column(Int)
