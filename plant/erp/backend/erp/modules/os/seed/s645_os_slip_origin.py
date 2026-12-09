"""03(외주)이 소유하는 전표유형의 원천 화면 (05 3.5절 표, ac/NEEDS.md 5절). 05의 전표유형 seed(620)와 외주 메뉴 seed(640) 뒤에 돈다.

외주정산처리(2차 전표유형, 사용여부 끔)의 원천 화면은 프로젝트외주정산처리입력이다. 전표유형을 켜는 것은 그 화면을 만드는 단계의 일이다.
"""

from __future__ import annotations

from ...ac.origin import set_origin_programs

ORDER = 645

ORIGIN_PROGRAMS = {"외주정산처리": "FrmWOSSettle"}


def run(s) -> None:
    set_origin_programs(s, ORIGIN_PROGRAMS, who="03 외주")
