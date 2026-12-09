"""채번 규칙 (ERP 01 3.5절의 표).

표에 없는 문서는 각 모듈 seed가 `add_rule(s, rule_cd, 이름)`(기본 (A)(B), YYYYMMDD, 4자리)으로 더한다.
"""

from __future__ import annotations

from plant_common.codes import code

from ..models import SyExtKeyRule

ORDER = 140

# (이름, rule_cd, 구성정의, (A), (B), (C), (D), (E))
RULES = [
    ("사원번호", "HR_EMP", "(A)(B)", "YY", 4, None, None, None),
    ("외부직원번호", "HR_EXT_EMP", "X(A)(B)", "YY", 4, None, None, None),
    ("인사발령번호", "HR_ORDER", "(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("거래처코드", "DA_CUST", "C(B)", "없음", 5, None, None, None),
    ("프로젝트번호", "PJT_NO", "(D)-(A)-(B)", "YYMMDD", 3, None, "프로젝트유형", None),
    ("구매요청번호", "PU_REQ", "PUPOReq(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("구매품의번호", "PU_APPRO", "PUApproReq(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("구매발주번호", "PU_PO", "PUPO(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("구매납품번호", "PU_DELV", "PUDelv(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("구매입고번호", "PU_IN", "PUIn(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("입고정산번호", "PU_SETTLE", "PUSettle(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("외주계약요청번호", "OS_REQ", "(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("외주계약번호", "OS_CONTRACT", "(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("외주정산번호", "OS_SETTLE", "(A)(B)", "YYYYMMDD", 4, None, None, None),
    ("전표마스터번호", "AC_SLIP", "(A)-(B)", "YYYYMMDD", 4, "회계단위", "전표관리단위", None),
    ("전표승인번호(전표마스터)", "AC_SLIP_APPR", "(A)-(B)", "YYYYMMDD", 4, "회계단위", "전표관리단위", None),
]


def add_rule(s, rule_cd: str, name: str, pattern: str = "(A)(B)", date_kind: str = "YYYYMMDD", serial_len: int = 4,
             c: str | None = None, d: str | None = None, e: str | None = None) -> SyExtKeyRule:
    unit = lambda n: code("1016", n, session=s) if n else None  # noqa: E731
    r = SyExtKeyRule(rule_cd=rule_cd, rule_name=name, auto_yn=True, pattern=pattern,
                     date_kind=code("1017", date_kind, session=s), serial_len=serial_len,
                     init_c=unit(c), init_d=unit(d), init_e=unit(e))
    s.add(r)
    s.flush()
    return r


def run(s):
    for name, cd, pattern, a, b, c, d, e in RULES:
        add_rule(s, cd, name, pattern, a, b, c, d, e)
