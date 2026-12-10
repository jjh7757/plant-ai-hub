"""기준정보(da) 테이블 — ERP 01 6.1(사업자·회계단위·전표관리단위·사업단위·부서)·6.7절.

계정과목(05 `ac_account`)·프로젝트(02)처럼 다른 문서가 소유하는 테이블을 가리키는 칸은 정수 칸만 둔다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, BizUnitMixin, CompanyMixin
from plant_common.db.types import Bit, Char, Code, D, DT, Int, NStr, Qty, SmallInt, Str

from ...db import Base


class DaBizReg(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_biz_reg"
    __table_args__ = (UniqueConstraint("company_seq", "biz_reg_no", "sub_biz_no"),)
    biz_reg_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    biz_reg_name: Mapped[str] = mapped_column(NStr(100))
    biz_reg_no: Mapped[str] = mapped_column(Char(10))
    sub_biz_no: Mapped[str | None] = mapped_column(Char(4))
    ceo_name: Mapped[str | None] = mapped_column(NStr(50))
    biz_type: Mapped[str | None] = mapped_column(NStr(50))
    biz_item: Mapped[str | None] = mapped_column(NStr(50))
    address: Mapped[str | None] = mapped_column(NStr(200))
    tel: Mapped[str | None] = mapped_column(Str(20))
    is_main: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaAccUnit(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_acc_unit"
    __table_args__ = (UniqueConstraint("company_seq", "acc_unit_cd"),)
    acc_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_cd: Mapped[str] = mapped_column(Str(10))
    acc_unit_name: Mapped[str] = mapped_column(NStr(50))
    biz_reg_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_biz_reg.biz_reg_seq"))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaSlipUnit(Base, CompanyMixin, AuditMixin):
    """전표관리단위. 회계단위 하나에 하나(1:1, ERP 01 3.1절)."""

    __tablename__ = "da_slip_unit"
    slip_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    acc_unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"), unique=True)
    slip_unit_name: Mapped[str] = mapped_column(NStr(50))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaBizUnit(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_biz_unit"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "biz_unit_cd"),)
    biz_unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    biz_unit_cd: Mapped[str] = mapped_column(Str(10))
    biz_unit_name: Mapped[str] = mapped_column(NStr(50))
    acc_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_acc_unit.acc_unit_seq"))
    biz_reg_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_biz_reg.biz_reg_seq"))
    biz_unit_kind: Mapped[str | None] = mapped_column(Code)  # 1023
    is_factory: Mapped[bool] = mapped_column(Bit, default=False)
    address: Mapped[str | None] = mapped_column(NStr(200))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaDept(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "da_dept"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "dept_cd"),)
    dept_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    dept_cd: Mapped[str] = mapped_column(Str(10))
    dept_name: Mapped[str] = mapped_column(NStr(50))
    dept_short: Mapped[str | None] = mapped_column(NStr(20))
    up_dept_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_dept.dept_seq"))
    biz_reg_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_biz_reg.biz_reg_seq"))
    # 부서 ↔ 사원이 서로를 가리키므로 이 외래 키는 테이블을 만든 뒤 건다(use_alter)
    head_emp_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("hr_emp.emp_seq", use_alter=True))
    begin_date: Mapped[date | None] = mapped_column(D)
    end_date: Mapped[date | None] = mapped_column(D)
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


# ---------------------------------------------------------------- 6.7 기준 마스터


class DaCust(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_cust"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "cust_cd"), Index("ix_da_cust_name_key", "name_key"))
    cust_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    cust_cd: Mapped[str] = mapped_column(Str(20))
    cust_name: Mapped[str] = mapped_column(NStr(100))
    cust_short: Mapped[str | None] = mapped_column(NStr(50))
    cust_name_en: Mapped[str | None] = mapped_column(NStr(100))
    biz_reg_no: Mapped[str | None] = mapped_column(Str(10))
    corp_reg_no: Mapped[str | None] = mapped_column(Str(13))
    ceo_name: Mapped[str | None] = mapped_column(NStr(50))
    biz_type: Mapped[str | None] = mapped_column(NStr(50))
    biz_item: Mapped[str | None] = mapped_column(NStr(50))
    domestic_kind: Mapped[str | None] = mapped_column(Code)  # 1103
    country: Mapped[str | None] = mapped_column(Char(2))
    currency: Mapped[str | None] = mapped_column(Char(3))
    cust_class: Mapped[str | None] = mapped_column(Code)  # 1102
    trade_status: Mapped[str | None] = mapped_column(Code)  # 1104
    charge_dept_seq: Mapped[int | None] = mapped_column(Int)
    charge_emp_seq: Mapped[int | None] = mapped_column(Int)
    address: Mapped[str | None] = mapped_column(NStr(200))
    tel: Mapped[str | None] = mapped_column(Str(20))
    fax: Mapped[str | None] = mapped_column(Str(20))
    email: Mapped[str | None] = mapped_column(Str(100))
    name_key: Mapped[str | None] = mapped_column(NStr(100))
    is_approved: Mapped[bool] = mapped_column(Bit, default=False)  # 2차
    approved_by: Mapped[int | None] = mapped_column(Int)
    approved_at: Mapped[datetime | None] = mapped_column(DT)
    remark: Mapped[str | None] = mapped_column(NStr(500))


class DaCustKind(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_cust_kind"
    __change_log__ = True
    cust_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_cust.cust_seq"), primary_key=True)
    cust_kind: Mapped[str] = mapped_column(Code, primary_key=True)  # 1101
    remark: Mapped[str | None] = mapped_column(NStr(200))


class DaCustPerson(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_cust_person"
    __change_log__ = True
    __change_log_exclude__ = {"mobile"}  # 담당자 휴대전화는 변경 이력에 평문으로 남기지 않는다
    cust_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_cust.cust_seq"), primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)
    person_name: Mapped[str] = mapped_column(NStr(50))
    dept_name: Mapped[str | None] = mapped_column(NStr(50))
    position: Mapped[str | None] = mapped_column(NStr(50))
    tel: Mapped[str | None] = mapped_column(Str(20))
    mobile: Mapped[str | None] = mapped_column(Str(20))
    email: Mapped[str | None] = mapped_column(Str(100))
    is_main: Mapped[bool] = mapped_column(Bit, default=False)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaItemAsset(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_item_asset"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "asset_name"),)
    asset_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    asset_name: Mapped[str] = mapped_column(NStr(30))
    item_group: Mapped[str | None] = mapped_column(Code)  # 1115
    eval_group: Mapped[str | None] = mapped_column(Code)  # 1116
    is_stock: Mapped[bool] = mapped_column(Bit, default=True)
    inv_acc_seq: Mapped[int | None] = mapped_column(Int)
    sales_acc_seq: Mapped[int | None] = mapped_column(Int)
    cogs_acc_seq: Mapped[int | None] = mapped_column(Int)
    material_acc_seq: Mapped[int | None] = mapped_column(Int)
    help_purchase: Mapped[bool] = mapped_column(Bit, default=False)
    help_sales: Mapped[bool] = mapped_column(Bit, default=False)
    help_prod: Mapped[bool] = mapped_column(Bit, default=False)
    help_os: Mapped[bool] = mapped_column(Bit, default=False)
    help_logis: Mapped[bool] = mapped_column(Bit, default=False)
    help_mat: Mapped[bool] = mapped_column(Bit, default=False)
    help_bom: Mapped[bool] = mapped_column(Bit, default=False)
    help_input: Mapped[bool] = mapped_column(Bit, default=False)
    help_pjt: Mapped[bool] = mapped_column(Bit, default=False)
    is_system: Mapped[bool] = mapped_column(Bit, default=False)
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaItemClass(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_item_class"
    __change_log__ = True
    class_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    class_level: Mapped[int] = mapped_column(SmallInt)  # 1 대, 2 중, 3 소
    class_cd: Mapped[str] = mapped_column(Str(10))
    class_name: Mapped[str] = mapped_column(NStr(50))
    up_class_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item_class.class_seq"))
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaUnit(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_unit"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "unit_cd"),)
    unit_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    unit_cd: Mapped[str] = mapped_column(Str(10))
    unit_name: Mapped[str] = mapped_column(NStr(20))
    dec_places: Mapped[int] = mapped_column(SmallInt, default=0)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class DaItem(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_item"
    __change_log__ = True
    __table_args__ = (
        UniqueConstraint("company_seq", "item_no"),
        # 호기 품목: (프로젝트, 프로젝트품목구분, 호기순번) 유일 — unit_order가 있는 행만 유일하면 되나,
        # 방언 공통으로 걸 수 없어 일반 색인으로 두고 02의 품목 생성 처리가 검사한다.
        Index("ix_da_item_pjt_unit", "pjt_seq", "pjt_item_kind", "unit_order"),
    )
    item_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    item_no: Mapped[str] = mapped_column(NStr(50))
    item_name: Mapped[str] = mapped_column(NStr(200))
    spec: Mapped[str | None] = mapped_column(NStr(200))
    asset_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item_asset.asset_seq"))
    class_l_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item_class.class_seq"))
    class_m_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item_class.class_seq"))
    class_s_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_item_class.class_seq"))
    etc_class1: Mapped[str | None] = mapped_column(Code)  # 2차
    etc_class2: Mapped[str | None] = mapped_column(Code)
    etc_class3: Mapped[str | None] = mapped_column(Code)
    base_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_unit.unit_seq"))
    purchase_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_unit.unit_seq"))
    sales_unit_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_unit.unit_seq"))
    item_status: Mapped[str | None] = mapped_column(Code)  # 1105
    dom_imp: Mapped[str | None] = mapped_column(Code)  # 1106
    proc_type: Mapped[str | None] = mapped_column(Code)  # 1107
    is_stock: Mapped[bool] = mapped_column(Bit, default=True)
    is_lot: Mapped[bool] = mapped_column(Bit, default=False)
    in_insp_yn: Mapped[bool] = mapped_column(Bit, default=False)
    is_valued: Mapped[bool] = mapped_column(Bit, default=True)
    vat_kind: Mapped[str | None] = mapped_column(Code)  # 1108
    vat_type: Mapped[str | None] = mapped_column(Code)  # 1109
    sale_vat_incl: Mapped[bool] = mapped_column(Bit, default=False)
    buy_vat_incl: Mapped[bool] = mapped_column(Bit, default=False)
    material: Mapped[str | None] = mapped_column(NStr(100))
    drawing_no: Mapped[str | None] = mapped_column(NStr(50))
    drawing_url: Mapped[str | None] = mapped_column(NStr(500))
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 02 프로젝트
    pjt_item_kind: Mapped[str | None] = mapped_column(Code)  # 1114
    unit_order: Mapped[int | None] = mapped_column(SmallInt)
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    is_approved: Mapped[bool] = mapped_column(Bit, default=False)  # 2차
    approved_by: Mapped[int | None] = mapped_column(Int)
    approved_at: Mapped[datetime | None] = mapped_column(DT)
    remark: Mapped[str | None] = mapped_column(NStr(500))


class DaItemUnit(Base, CompanyMixin, AuditMixin):
    __tablename__ = "da_item_unit"
    __change_log__ = True  # 6.0절: 주요 마스터(품목)의 일부
    item_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_item.item_seq"), primary_key=True)
    unit_seq: Mapped[int] = mapped_column(Int, ForeignKey("da_unit.unit_seq"), primary_key=True)
    conv_num: Mapped[object] = mapped_column(Qty, default=1)
    conv_den: Mapped[object] = mapped_column(Qty, default=1)
    use_purchase: Mapped[bool] = mapped_column(Bit, default=False)
    use_sales: Mapped[bool] = mapped_column(Bit, default=False)


class DaWh(Base, CompanyMixin, BizUnitMixin, AuditMixin):
    __tablename__ = "da_wh"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("company_seq", "wh_cd"),)
    wh_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    wh_cd: Mapped[str] = mapped_column(Str(10))
    wh_name: Mapped[str] = mapped_column(NStr(50))
    wh_kind: Mapped[str | None] = mapped_column(Code)  # 1110
    wh_type: Mapped[str | None] = mapped_column(Code)  # 1111
    cust_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("da_cust.cust_seq"))
    charge_dept_seq: Mapped[int | None] = mapped_column(Int)
    charge_emp_seq: Mapped[int | None] = mapped_column(Int)
    is_avail: Mapped[bool] = mapped_column(Bit, default=True)
    sort_order: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


_ = date
