"""물류 채번 규칙(ERP 04 4.5절)과 환경설정(3.8절). 번호는 모두 기본 `(A)(B)`, YYYYMMDD, 4자리다."""

from ...sy.seed.s140_numbering import add_rule
from ...sy.seed.s150_env import add_env

ORDER = 672

RULES = [
    ("LG_MOVE", "자재이동번호"),
    ("LG_ETC", "기타입출고번호"),
    ("LG_COUNT", "재고실사번호"),
    ("LG_TR_REQ", "자재대체요청번호"),
    ("LG_TR", "자재대체번호"),
]


def run(s):
    for cd, name in RULES:
        add_rule(s, cd, name)
    add_env(s, "물류", "LG_MINUS_STOCK", "마이너스 재고 허용", "check", "0",
            description="꺼져 있으면 출고·대체·이동으로 현재고가 0 아래로 가는 저장을 막는다(7.11절)", owner_doc="04", sort_order=201)
    add_env(s, "물류", "LG_LOT_FORMAT", "생산 Lot 자동 채번 형식", "text", "작업지시번호-2자리",
            description="선택지는 `작업지시번호-2자리` 하나뿐이다(ERP 수동 실적의 Lot)", owner_doc="04", sort_order=202)
