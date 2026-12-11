"""기준정보 견본 2: 품목 (MES 01 7.16절, 개요 10.2·10.4절, 03 7.16절).

수신본 행(`if_request_id` = `SEED`, 작성자 `SYSTEM-ERP`). 프로젝트 `HRS-260302-001`의 코일·헤더·드럼 품목과 그 자재다.

- 2호기 셋: `HRS-260302-001-02-HPSH` [2호기] 고압 과열기 코일, `…-HPEV` [2호기] 고압 증발기 코일, `…-HPHD` [2호기] 고압 헤더 조립체
  (7.16절). 프로젝트번호 `HRS-260302-001`, 호기순번 2, 등급 대외비(프로젝트 등급, 시나리오 4.1절), 약호 `HPSH`·`HPEV`·`HPHD`.
- 1호기 데이터북·도면 견본에 필요한 호기 품목(7.16절 "표준류·도면"과 약호 문단): 1호기 `HPEV1`·`HPSH1`·`HPDR1`(드럼 `…-01-HPDR`은 04 7.18절의 품번),
  3호기 `HPEV3`·`HPSH3`, 4호기 `HPEV4`·`HPSH4`. 약호는 호기를 담아 짓는다(2호기만 호기 없는 약호).
- 자재(03 7.16절): 보일러 튜브 `RM-TB-213T22-3840`(SA-213 T22), `RM-TB-210A1-3832`(SA-210 Gr.A1)와 용접재료 `CM-ER90SB3-24`·`CM-ER70S2-24`
  (04 7.18절·03 7.16절이 품번만 적었다).
- **문서에 없어 이 seed가 정한 값**: 코일·헤더·드럼의 규격·재질(비움), 품목자산분류·소분류(반제품 / 사내제작 모듈, ERP 04 3.2절의 사내제작 품목
  분류), 프로젝트품목구분(재료자원품목), 용접재료의 품명·규격·단위, 자재의 등급(사내).
- 도면번호는 ERP가 실제로 보내는 값을 따른다: `HPEV`·`HPSH`(`D-HRS260302-HPEV-001`·`D-HRS260302-HPSH-001`)와 헤더 `HPHD`(`D-HRS260302-HPHD-001`).
  `HPDR`(드럼)은 도면번호가 없다. 도면 행(`md_drawing`)은 표준류·도면 seed의 몫이고 `HPEV`·`HPSH`만 만든다(`HPHD` 도면은 ERP 품목에만 있다).
- **호기순번(`unit_order`)은 비운다.** ERP 01 문서(`unit_order`: "호기품목만")와 ERP 품목 검사가 호기순번을 호기품목(`HRS-260302-001-02` 같은 호기 자체)에만
  허용하고, 호기 아래 품목 셋(`…-02-HPSH` 등)은 보내지 않는다. 호기 자체 품목과 호기순번은 `s895_erp_master.py`가 ERP 본문으로 넣는다.
- 공정약명·공정품명·공정품번 같은 ERP 선택 입력 칸도 ERP seed에 값이 없어 빈 글이다(`s220_process.py`).
- 2호기 품목 셋의 공정흐름·워크센터는 `s220_process.py`가 넣는다.
"""

from __future__ import annotations

from plant_common.codes import code

from ..models import MdItem
from ..seedkit import as_erp, received

ORDER = 210

PJT_NO = "HRS-260302-001"
DRAWINGS = {"HPEV": "D-HRS260302-HPEV-001", "HPSH": "D-HRS260302-HPSH-001", "HPHD": "D-HRS260302-HPHD-001"}

# (호기, 품번 끝 마디, 품명 꼴, 약호)
UNIT_ITEMS = [
    (1, "HPEV", "고압 증발기 코일", "HPEV1"), (1, "HPSH", "고압 과열기 코일", "HPSH1"), (1, "HPDR", "고압 증기 드럼", "HPDR1"),
    (2, "HPSH", "고압 과열기 코일", "HPSH"), (2, "HPEV", "고압 증발기 코일", "HPEV"), (2, "HPHD", "고압 헤더 조립체", "HPHD"),
    (3, "HPEV", "고압 증발기 코일", "HPEV3"), (3, "HPSH", "고압 과열기 코일", "HPSH3"),
    (4, "HPEV", "고압 증발기 코일", "HPEV4"), (4, "HPSH", "고압 과열기 코일", "HPSH4"),
]

# (품번, 품명, 규격, 자산분류, 소분류, 단위, 재질, Lot관리, 약호)
MATERIALS = [
    ("RM-TB-213T22-3840", "보일러 튜브", "SA-213 T22 Ø38.1×4.0t×12,000L", "원자재", "구매품(전용)", "M", "SA-213 T22", True, "3840"),
    ("RM-TB-210A1-3832", "보일러 튜브", "SA-210 Gr.A1 Ø38.1×3.2t×12,000L", "원자재", "구매품(전용)", "M", "SA-210 Gr.A1", True, "3832"),
    ("CM-ER90SB3-24", "용접봉 ER90S-B3", "ER90S-B3 Ø2.4×1000", "부자재", "구매품(공용)", "KG", "ER90S-B3", True, "90SB3"),
    ("CM-ER70S2-24", "용접봉 ER70S-2", "ER70S-2 Ø2.4×1000", "부자재", "구매품(공용)", "KG", "ER70S-2", True, "70S2"),
]


def run(s):
    with as_erp(s):
        for unit, tail, name, abbr in UNIT_ITEMS:
            s.add(MdItem(**received(
                item_no=f"{PJT_NO}-{unit:02d}-{tail}", item_name=f"[{unit}호기] {name}", spec="", asset_name="반제품",
                item_class_name="사내제작 모듈", base_unit_cd="EA", base_unit_name="EA",
                proc_type=code("1107", "사내제작", session=s), is_lot=True, material="", drawing_no=DRAWINGS.get(tail),
                item_status=code("1105", "사용", session=s), erp_pjt_no=PJT_NO,
                pjt_item_kind=code("1114", "재료자원품목", session=s),
                sec_grade=code("1511", "대외비", session=s), data_origin=code("1512", "자사", session=s), item_abbr=abbr)))
        for no, name, spec, asset, klass, unit, material, lot, abbr in MATERIALS:
            s.add(MdItem(**received(
                item_no=no, item_name=name, spec=spec, asset_name=asset, item_class_name=klass, base_unit_cd=unit,
                base_unit_name=unit, proc_type=code("1107", "구매", session=s), is_lot=lot, material=material,
                item_status=code("1105", "사용", session=s), sec_grade=code("1511", "사내", session=s),
                data_origin=code("1512", "자사", session=s), item_abbr=abbr)))
        s.flush()
