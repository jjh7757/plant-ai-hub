"""회계가 쓰는 사용자정의코드 대분류와 소분류 (ERP 05 3.3·3.4절). 대분류 3001~3013.

3001~3008은 설계서 3.4절의 표 그대로다. 3009~3013은 설계서가 칸(`acct_class`, `cost_acct_kind`, `vat_kind`,
`deposit_kind`, `io_use`)에 코드값을 담으라고 했으나 대분류를 주지 않은 것이라 같은 대역에 더했다. [자체]
입금구분(3005)의 `계정과목` 추가 열과 세금계산서종류(3006)의 `기본 증빙` 추가 열의 정의는 여기서, 값은 계정과목이 생긴 뒤
`s610_ac_accounts.py`가 채운다.
"""

from sqlalchemy import select

from erp.modules.sy.models import SyMajorCode
from erp.modules.sy.seed.s100_codes import add_majors

ORDER = 600

# (대분류, 대분류명, [소분류], 콤보고정, 시스템)
MAJORS = [
    ("3001", "(회계)_비용 구분", ["제조", "판관"], True, True),
    ("3002", "전표유형종류", ["일반관리", "결산관리", "인사관리", "구매관리", "영업관리", "프로젝트관리", "원가관리"], True, True),
    ("3003", "전표분개방법", ["수기분개", "자동분개", "시스템분개"], True, True),
    ("3004", "원가항목", ["프로젝트", "호기", "품목"], True, True),
    ("3005", "입금구분", ["보통예금", "현금", "받을어음"], False, False),
    ("3006", "세금계산서종류", ["세금계산서(일반)", "세금계산서(영세)", "계산서(면세)", "영수증"], False, False),
    ("3007", "증빙", ["전자세금계산서(일반과세)", "전자세금계산서(영세율)", "전자계산서(면세)", "신용카드", "현금영수증",
                    "영수증(불공제)", "증빙없음"], False, False),
    ("3008", "매출구분", ["프로젝트매출", "일반매출"], False, False),
    ("3009", "계정대분류", ["자산", "부채", "자본", "수익", "비용"], True, True),
    ("3010", "원가관리계정유형", ["재료비", "노무비", "경비", "판매관리비", "매출액"], True, True),
    ("3011", "증빙부가세구분", ["과세", "영세", "면세", "불공제", "없음"], True, True),
    ("3012", "예금종류", ["보통예금", "당좌예금", "정기예금"], False, False),
    ("3013", "입출금용도", ["입금", "출금", "공용"], True, True),
]


def run(s):
    add_majors(s, MAJORS, variant_of=lambda m: "회계")
    m5 = s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd == "3005")).one()
    m5.attr1_name, m5.attr1_type = "계정과목", "account"
    m6 = s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd == "3006")).one()
    m6.attr1_name, m6.attr1_type, m6.attr1_ref = "기본 증빙", "code", "3007"
