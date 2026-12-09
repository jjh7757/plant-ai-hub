"""04(생산)이 소유하는 전표유형의 원천 화면 (05 3.5절 표, ac/NEEDS.md 5절). 05의 전표유형 seed(620)와 생산 메뉴 seed(650) 뒤에 돈다.

외주용역비전표처리(2차 전표유형, 사용여부 끔)의 원천 화면은 외주용역비전표처리다.
"""

from __future__ import annotations

from ...ac.origin import set_origin_programs

ORDER = 655

ORIGIN_PROGRAMS = {"외주용역비전표처리": "FrmWPDOsSlip"}


def run(s) -> None:
    set_origin_programs(s, ORIGIN_PROGRAMS, who="04 생산")
