"""프로젝트 기준정보 견본 (ERP 02 3.2·3.4·3.5·3.7절). 프로젝트·문서 견본(시연)은 넣지 않는다.

넣는 것: 공수단위 3, 포지션 6, 자격등급 6, 예산분류 4 + 예산과목 10, 품목생성기본값(공장 사업단위마다 6), 주차 진척보고 주기(공장 사업단위마다 2026~2027년).

넣지 않는 것(다른 모듈의 seed가 먼저 있어야 한다):
- 프로젝트유형 4개: 코스트센터분류·비용구분이 06의 코드(대분류 8001 등)라 06 seed 뒤에 채운다.
- 예산구조(예산과목 ← 원가계정 10행)와 비용항목: 05의 `ac_account`가 필요하다.
- 품목생성기본값의 기본 공정흐름유형(`routing_seq`): 04의 `pd_routing_type`.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaBizUnit, DaItemAsset, DaItemClass, DaUnit
from ..models import PjBudgetAcct, PjGrade, PjItemDefault, PjMhUnit, PjPosition, PjReportPeriod

ORDER = 619

MH_UNITS = [("Man/Hour", 1, 1, True), ("Man/Day", 8, 1, False), ("Man/Month", 160, 1, False)]  # 3.4절. 환산값은 [자체]
POSITIONS = [("PM", "PM"), ("설계", "설계"), ("구매", "구매"), ("제작관리", "제작"), ("품질", "품질"), ("시운전", "시운")]
GRADES = ["특급", "고급", "중급", "초급", "기능장", "기능사"]

# 3.5절: (1레벨, [2레벨 예산과목]). 모든 2레벨은 진행률매출여부가 켜져 있다
BUDGET_TREE = [
    ("재료비", ["직접재료비", "간접재료비"]),
    ("노무비", ["직접노무비", "간접노무비"]),
    ("경비", ["여비교통비", "운반비", "검사비", "기타경비"]),
    ("외주비", ["외주가공비", "외주용역비"]),
]

# 3.2절 품목생성기본값 견본: (품목자산분류, 품목소분류, Lot 관리)
ITEM_DEFAULTS = [
    ("프로젝트제품", "배열회수보일러", False),
    ("프로젝트제품", "보조기기", False),
    ("원자재", "구매품(전용)", True),
    ("원자재", "구매품(공용)", True),
    ("반제품", "사내제작 모듈", True),
    ("원자재", "가공품", True),
]

PERIOD_START = date(2025, 12, 29)  # 3.7절. 월요일
PERIOD_LAST_START = date(2027, 12, 27)


def week_name(start: date) -> str:
    """주차 이름 `YYYY-nW`. 연도는 그 주 목요일이 속한 해(ISO 주차)다(3.7절)."""
    y, w, _ = start.isocalendar()
    return f"{y}-{w:02d}W"


def run(s) -> None:
    for name, num, den, base in MH_UNITS:
        s.add(PjMhUnit(unit_name=name, conv_num=num, conv_den=den, is_base=base, is_unused=False))
    for name, short in POSITIONS:
        s.add(PjPosition(position_name=name, short_name=short, is_unused=False))
    for name in GRADES:
        s.add(PjGrade(grade_name=name, is_unused=False))
    n = 0
    for top, subs in BUDGET_TREE:
        n += 1
        parent = PjBudgetAcct(acct_name=top, acct_level=1, progress_sales_yn=False, sort_no=n, is_unused=False)
        s.add(parent)
        s.flush()
        for sub in subs:
            n += 1
            s.add(PjBudgetAcct(acct_name=sub, parent_seq=parent.budget_acct_seq, acct_level=2, progress_sales_yn=True,
                               sort_no=n, is_unused=False))
    s.flush()

    factories = list(s.scalars(select(DaBizUnit).where(DaBizUnit.is_factory == True).order_by(DaBizUnit.biz_unit_cd)))  # noqa: E712
    unit_ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).first()
    for bu in factories:
        for asset_name, class_name, lot in ITEM_DEFAULTS:
            a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == asset_name)).first()
            c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == class_name)).first()
            if a is None or c is None or unit_ea is None:
                raise RuntimeError(f"02 seed: 품목생성기본값의 자산분류 '{asset_name}'·소분류 '{class_name}'·단위 EA 중 01 seed에 없는 것이 있습니다. "
                                   "01의 기준정보 seed(da/seed/s200_item_base.py)가 먼저 돌아야 합니다.")
            s.add(PjItemDefault(biz_unit_seq=bu.biz_unit_seq, asset_seq=a.asset_seq, class_s_seq=c.class_seq,
                                stock_unit_seq=unit_ea.unit_seq, item_status_cd=code("1105", "사용", session=s),
                                in_out_cd=code("1106", "내자", session=s), lot_yn=lot,
                                vat_kind_cd=code("1108", "일반과세율", session=s), vat_type_cd=code("1109", "과세", session=s),
                                sale_vat_incl_yn=False, pur_vat_incl_yn=False, is_unused=False))
        kind = code("7013", "주차", session=s)
        d = PERIOD_START
        while d <= PERIOD_LAST_START:
            s.add(PjReportPeriod(biz_unit_seq=bu.biz_unit_seq, period_kind_cd=kind, period_name=week_name(d),
                                 from_date=d, to_date=d + timedelta(days=6)))
            d += timedelta(days=7)
    s.flush()
