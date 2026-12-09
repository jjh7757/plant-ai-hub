"""시연 창고 (ERP 01 5.55절 seed: 사업단위마다 자재창고, 제품창고, 불량창고, 외주처 창고(가공외주 협력사별)).

사업단위는 조직 시연 seed(300대)가 만든 코드(`P1`·`P2`·`P3`·`S1`)로 찾는다. 사업단위가 없으면 그 사업단위의 창고는
넣지 않고 로그에 남긴다(사업단위는 필수 칸이다). 외주처 창고의 거래처는 거래처분류가 `가공외주`이고 종류가 `외주처`인 거래처다.
IF-MES-01 대기열에는 쌓지 않는다(초기 데이터는 [전체재전송]).
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from plant_common.codes import code

from ..models import DaBizUnit, DaCust, DaCustKind, DaWh

ORDER = 520
log = logging.getLogger("erp.seed.da")
SKIPPED: list[str] = []  # 사업단위가 없어 넣지 못한 사업단위 코드(보고용)

BIZ_UNITS = ["P1", "P2", "P3", "S1"]
# (코드 접미, 이름, 창고구분, 창고종류, 가용재고포함)
KINDS = [("MAT", "자재창고", "관리창고", "자재창고", True), ("FG", "제품창고", "관리창고", "제품창고", True),
         ("NG", "불량창고", "기능창고", "불량창고", False)]


def run(s) -> None:
    outsourcers = list(s.scalars(
        select(DaCust).where(DaCust.cust_class == code("1102", "가공외주", session=s),
                             DaCust.cust_seq.in_(select(DaCustKind.cust_seq).where(
                                 DaCustKind.cust_kind == code("1101", "외주처", session=s)))).order_by(DaCust.cust_cd)))
    for bu_cd in BIZ_UNITS:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == bu_cd)).first()
        if bu is None:
            SKIPPED.append(bu_cd)
            log.warning("사업단위 %s가 없어 그 창고를 넣지 않았습니다(조직 시연 seed 필요).", bu_cd)
            continue
        order = 0
        for suffix, name, kind, wtype, avail in KINDS:
            order += 1
            _add(s, bu, f"{bu_cd}-{suffix}", f"{bu.biz_unit_name} {name}", kind, wtype, None, avail, order)
        for n, c in enumerate(outsourcers, start=1):
            order += 1
            _add(s, bu, f"{bu_cd}-OS{n:02d}", f"{c.cust_short or c.cust_name} 외주창고", "기능창고", "외주처창고", c.cust_seq,
                 True, order)
    s.flush()


def _add(s, bu, cd, name, kind, wtype, cust_seq, avail, order) -> None:
    if s.scalars(select(DaWh).where(DaWh.wh_cd == cd)).first() is not None:
        return
    s.add(DaWh(biz_unit_seq=bu.biz_unit_seq, wh_cd=cd, wh_name=name, wh_kind=code("1110", kind, session=s),
               wh_type=code("1111", wtype, session=s), cust_seq=cust_seq, is_avail=avail, sort_order=order, use_yn=True))
