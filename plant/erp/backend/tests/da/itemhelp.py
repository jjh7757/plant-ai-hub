"""품목 묶음 테스트가 같이 쓰는 도우미."""

from sqlalchemy import select

from erp.modules.da.models import DaItemAsset, DaItemClass, DaUnit
from erp.modules.ifm.models import IfOutbox


def asset(s, name):
    return s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == name)).one()


def cls(s, name):
    return s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == name)).one()


def unit(s, cd):
    return s.scalars(select(DaUnit).where(DaUnit.unit_cd == cd)).one()


def item_kw(s, no="T-001", name="시험 품목", asset_name="원자재", class_name="강판", unit_cd="KG", **over):
    kw = dict(asset_seq=asset(s, asset_name).asset_seq, class_s_seq=cls(s, class_name).class_seq, item_name=name,
              item_no=no, spec="규격A", proc_type="구매", base_unit_seq=unit(s, unit_cd).unit_seq, item_status="사용",
              dom_imp="내자", vat_kind="일반과세율", vat_type="과세")
    kw.update(over)
    return kw


def outbox_keys(s, if_no="IF-MES-01"):
    return sorted(o.if_key for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == if_no)))
