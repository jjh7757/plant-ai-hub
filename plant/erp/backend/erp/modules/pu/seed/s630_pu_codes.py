"""구매·외주 사용자정의코드 대분류와 소분류 (ERP 03 3.2절). 대분류 5001~5013(5004는 04의 `6030` 검사구분을 쓰므로 비운다).

소분류코드 = 대분류 4자리 + 순번 3자리(표의 순서대로 001부터). 외주계약유형(5010)·프로젝트지급조건(5011)은 외주 모듈이 쓰지만
대분류 표가 03 설계서 한 곳에 있어 구매 seed가 함께 넣는다. 증빙은 05 소유, 검사구분은 04 소유라 넣지 않는다.
"""

from sqlalchemy import select

from erp.modules.sy.models import SyMinorCode
from erp.modules.sy.seed.s100_codes import add_majors

ORDER = 630

# (대분류, 대분류명, [소분류], 콤보고정, 시스템)
MAJORS: list[tuple[str, str, list[str], bool, bool]] = [
    ("5001", "구매요청구분", ["프로젝트재료자원", "기타요청"], True, True),
    ("5002", "구매요청유형", ["일반", "긴급"], False, False),
    ("5003", "내외자구분", ["내수", "로컬", "직수입"], False, False),
    ("5005", "진행상태(구매요청)", ["작성", "완료", "중단"], True, True),
    ("5006", "진행상태(품의·발주)", ["미완료", "완료"], True, True),
    ("5007", "입고진행상태(납품)", ["미입고", "입고완료"], True, True),
    ("5008", "정산여부(입고·지급예정)", ["미정산", "정산"], True, True),
    ("5009", "납기변경사유", ["협력사 생산 지연", "원소재 입고 지연", "사양 변경", "당사 요청", "기타"], False, False),
    ("5010", "외주계약유형", ["외주제작", "외주용역"], True, True),
    ("5011", "프로젝트지급조건", ["선급금", "중도금", "잔금"], True, True),
    ("5012", "입고구분", ["일반", "납품자동", "검사자동"], True, True),
    ("5013", "출납방법", ["외상", "현금", "어음"], False, False),
]

UNUSED = ["5003003"]  # 직수입은 만들지 않으므로 사용 안 함(3.2절)


def run(s):
    add_majors(s, MAJORS, variant_of=lambda major: "구매")
    for cd in UNUSED:
        s.scalars(select(SyMinorCode).where(SyMinorCode.minor_cd == cd)).one().use_yn = False
    s.flush()
