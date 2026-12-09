"""03(구매)이 소유하는 전표유형의 원천 화면 (05 3.5절 표, ac/NEEDS.md 5절). 05의 전표유형 seed(620)와 구매 메뉴 seed(631) 뒤에 돈다.

구매매입정산처리의 원천 화면은 프로젝트구매입고정산처리다(05 3.5절 표 "프로젝트구매입고정산처리 (03)"). 외주정산처리 칸은 외주 폴더(`os/seed`)가 채운다.
"""

from __future__ import annotations

from ...ac.origin import set_origin_programs

ORDER = 633

ORIGIN_PROGRAMS = {"구매매입정산처리": "FrmWPUPjtSettle"}


def run(s) -> None:
    set_origin_programs(s, ORIGIN_PROGRAMS, who="03 구매")
