"""04 기준정보 화면 테스트의 공통 도우미: 시험용 사내제작 품목 만들기."""

from sqlalchemy import select

from erp.modules.da.models import DaItem, DaItemAsset, DaItemClass, DaUnit
from erp.modules.da.services import create_item


def make_item(s, item_no: str, name: str = "시험 사내제작 품목", proc_type: str = "사내제작") -> int:
    """시연 seed의 자산분류·소분류·단위를 찾아 품목을 만든다(IF-MES-01 대기열에는 쌓지 않는다). `item_seq`를 돌려준다."""
    a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "원자재")).one()
    c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == "강관")).one()
    u = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one()
    return create_item(s, asset_seq=a.asset_seq, class_s_seq=c.class_seq, item_name=name, item_no=item_no, spec="시험 규격",
                       proc_type=proc_type, base_unit_seq=u.unit_seq, item_status="사용", dom_imp="내자",
                       vat_kind="일반과세율", vat_type="과세", notify_mes=False)


def item_no_of(s, item_seq: int) -> str:
    return s.get(DaItem, item_seq).item_no
