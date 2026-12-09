"""02가 소유하는 전표유형의 원천 화면 (05 3.5절 표, ac/NEEDS.md 5절). 05의 전표유형 seed(620)와 02의 메뉴 seed(605) 뒤에 돈다.

프로젝트비용입력·출고매출·세금계산서청구·세금계산서매출·진행률매출·입금 여섯 칸이다. 프로그램ID는 `s605_pj_menus.py`가 정했다.
"""

from __future__ import annotations

from ...ac.origin import set_origin_programs

ORDER = 625

ORIGIN_PROGRAMS = {
    "프로젝트비용입력": "FrmWPJCost",
    "출고매출": "FrmWPJInvoice",  # 프로젝트거래명세서 [매출전표처리]
    "세금계산서청구": "FrmWPJTaxBillBill",
    "세금계산서매출": "FrmWPJTaxBillSales",
    "진행률매출": "FrmWPJProgSales",
    "입금": "FrmWPJReceipt",
}


def run(s) -> None:
    set_origin_programs(s, ORIGIN_PROGRAMS, who="02 프로젝트")
