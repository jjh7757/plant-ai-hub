"""06(원가)이 소유하는 전표유형 여덟 개의 원천 화면 (05 3.5절 표, ac/NEEDS.md 5절). 05의 전표유형 seed(620)와 원가 메뉴 seed(610) 뒤에 돈다.

05 3.5절 표의 원천 화면 이름에 06의 프로그램을 이렇게 맞췄다.
- 기타입출고전표_자재: "결산 단계 기타입출고전표처리" = 프로젝트제조결산처리(통합)의 탭 1 단계(06 5.10절). 별도 화면이 없다.
- 프로젝트재료비대체·프로젝트원가전표·프로젝트매출원가전표: 프로젝트원가결산전표처리(06 5.14절, 전표처리구분으로 나눠 쓴다).
- 재공대체전표: 중단된프로젝트재공대체처리(2차 화면, 06 5.16절).
- 제조원가재료비대체·제조원가대체전표·제품상품매출원가전표: "표준 제조원가결산처리" = 제조원가결산처리(2차 화면, 06 5.28절).
2차 전표유형 5개(재공대체·제조원가 셋·제품상품매출원가)는 05가 사용여부를 꺼 두었다. 켜는 것은 그 화면을 만드는 단계의 일이다.
"""

from __future__ import annotations

from ...ac.origin import set_origin_programs

ORDER = 635

ORIGIN_PROGRAMS = {
    "기타입출고전표_자재": "FrmWCOPjtClose",
    "프로젝트재료비대체": "FrmWCOCloseSlip",
    "프로젝트원가전표": "FrmWCOCloseSlip",
    "프로젝트매출원가전표": "FrmWCOCloseSlip",
    "재공대체전표": "FrmWCOWipTransfer",
    "제조원가재료비대체": "FrmWCOMfgClose",
    "제조원가대체전표": "FrmWCOMfgClose",
    "제품상품매출원가전표": "FrmWCOMfgClose",
}


def run(s) -> None:
    set_origin_programs(s, ORIGIN_PROGRAMS, who="06 원가")
