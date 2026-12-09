"""생산 채번 규칙(ERP 04 4.5절)과 환경설정(3.8절).

- 번호 규칙은 모두 기본 `(A)(B)`, YYYYMMDD, 4자리다. 작업실적번호는 ERP 수동 입력 몫이다(MES 실적번호는 MES 번호 그대로).
- 공정검사 번호·부적합 번호는 MES가 부여한 번호 그대로라 규칙이 없다. 생산 Lot의 `작업지시번호-2자리`는 환경설정의 형식이다.
- 환경설정 키는 설계서에 없어 정했다(키 머리는 모듈 약칭 대문자).
"""

from ...sy.seed.s140_numbering import add_rule
from ...sy.seed.s150_env import add_env

ORDER = 670

RULES = [
    ("PD_REQ", "생산의뢰번호"),
    ("PD_PLAN", "생산계획번호"),
    ("PD_WO", "작업지시번호"),
    ("PD_RESULT", "작업실적번호"),
    ("PD_PROD_IN", "생산입고번호"),
]


def run(s):
    for cd, name in RULES:
        add_rule(s, cd, name)
    add_env(s, "생산", "PD_AUTO_IN", "생산 자동입고 사용", "check", "1", owner_doc="04", sort_order=101)
    add_env(s, "생산", "PD_RESULT_MANUAL", "작업실적 수동입력 허용", "check", "1",
            description="켜 두어도 저장은 작업실적 수동입력 기능권한(Action)을 가진 사람만 한다", owner_doc="04", sort_order=102)
