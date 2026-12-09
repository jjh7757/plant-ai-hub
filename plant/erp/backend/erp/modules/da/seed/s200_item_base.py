"""품목자산분류(3.4절), 단위(5.47절), 품목대중소분류(5.45절) 기준 seed.

처리계정(재고자산계정 등)은 05의 계정과목(`ac_account`)이 생긴 뒤 05의 seed가 채운다.
"""

from __future__ import annotations

from plant_common.codes import code

from ..models import DaItemAsset, DaItemClass, DaUnit

ORDER = 200

# 이름, 제상품/자재, 평가구분, 재고관리, 구매, 영업, 생산, 외주, 물류, 자재, BOM, 투입, 프로젝트, 시스템
ASSETS = [
    ("제품", "제상품", "제품", 1, 0, 1, 1, 1, 1, 0, 1, 0, 0, 0),
    ("반제품", "제상품", "제품", 1, 0, 0, 1, 1, 1, 0, 1, 1, 1, 0),
    ("상품", "제상품", "상품", 1, 1, 1, 0, 0, 1, 0, 0, 0, 1, 0),
    ("원자재", "자재", "자재", 1, 1, 0, 0, 1, 1, 1, 1, 1, 1, 0),
    ("부자재", "자재", "자재", 1, 1, 0, 0, 1, 1, 1, 1, 1, 1, 0),
    ("저장품", "자재", "자재", 1, 1, 0, 0, 0, 1, 1, 0, 1, 1, 0),
    ("재공품", "제상품", "제품", 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0),
    ("프로젝트제품", "제상품", "제품", 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 1),
]

UNITS = [("EA", "EA", 0), ("SET", "SET", 0), ("KG", "KG", 3), ("TON", "TON", 3), ("M", "M", 3), ("M2", "M2", 3),
         ("L", "L", 3), ("LOT", "LOT", 0)]

# 대분류 → 중분류 → 소분류 (5.45절)
CLASSES = [
    ("프로젝트제품", "보일러", ["배열회수보일러", "발전용보일러", "보조기기"]),
    ("반제품", "사내제작", ["사내제작 모듈"]),
    ("원자재", "구매자재", ["구매품(전용)", "구매품(공용)", "가공품"]),
    ("원자재", "강재", ["강판", "강관", "단조품"]),
    ("부자재", "용접·소모", ["용접재료", "소모품"]),
    ("상품", "구매품", ["밸브", "계기", "펌프"]),
]


def run(s):
    for i, row in enumerate(ASSETS, start=1):
        name, grp, ev, stock, pur, sal, prod, os_, log, mat, bom, inp, pjt, system = row
        s.add(DaItemAsset(asset_name=name, item_group=code("1115", grp, session=s), eval_group=code("1116", ev, session=s),
                          is_stock=bool(stock), help_purchase=bool(pur), help_sales=bool(sal), help_prod=bool(prod),
                          help_os=bool(os_), help_logis=bool(log), help_mat=bool(mat), help_bom=bool(bom),
                          help_input=bool(inp), help_pjt=bool(pjt), is_system=bool(system), sort_order=i, use_yn=True))
    for cd, name, dec in UNITS:
        s.add(DaUnit(unit_cd=cd, unit_name=name, dec_places=dec, use_yn=True))
    s.flush()
    large: dict[str, DaItemClass] = {}
    n = 0
    for l_name, m_name, smalls in CLASSES:
        if l_name not in large:
            n += 1
            large[l_name] = DaItemClass(class_level=1, class_cd=f"L{n:02d}", class_name=l_name, sort_order=n, use_yn=True)
            s.add(large[l_name])
            s.flush()
        n += 1
        mid = DaItemClass(class_level=2, class_cd=f"M{n:02d}", class_name=m_name, up_class_seq=large[l_name].class_seq,
                          sort_order=n, use_yn=True)
        s.add(mid)
        s.flush()
        for sm in smalls:
            n += 1
            s.add(DaItemClass(class_level=3, class_cd=f"S{n:02d}", class_name=sm, up_class_seq=mid.class_seq,
                              sort_order=n, use_yn=True))
    s.flush()
