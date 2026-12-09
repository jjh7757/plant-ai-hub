"""채번 규칙 (MES 01 3.3절 표, 계산은 7.7절 `mes.core.next_no`).

규칙 행은 대상 문서마다 하나다. 02~06이 번호를 새로 만들면 그 문서 11절에 적고 자기 seed에서 `add_rule`로 더한다.
"""

from __future__ import annotations

from sqlalchemy import select

from ..models import SyExtKeyRule
from .s100_codes import _set, seed_helper

ORDER = 130

# (외부키생성정의명, rule_cd, 구성정의, (A), (B) 자리(0 = 없음), (C), (P) 뜻, 견본, 담당 문서)
RULES = [
    ("실적번호", "PP_RESULT", "WR(A)(B)", "YYYYMMDD", 4, None, None, "WR202701160007", "03"),
    ("자재식별표번호", "MT_IDTAG", "MI(A)(B)", "YYYYMMDD", 4, None, None, "MI202612180003", "03"),
    ("피스번호", "MT_PIECE", "(P)-(B)", "없음", 2, None, "식별표 번호", "MI202612180003-02", "03"),
    ("생산LotNo", "MT_PROD_LOT", "(P)-(B)", "없음", 2, None, "생산계획번호", "202612150002-01", "03"),
    ("이음번호", "WD_JOINT", "(P)-(B)", "없음", 3, None, "품목 약호 + - + 이음유형 약호", "HPEV-CW-017", "04"),
    ("PWHT차지번호", "HT_CHARGE", "HT-(A)-(B)", "YYYY", 4, None, None, "HT-2026-0042", "04"),
    ("검사번호", "QI_INSP", "QI-(A)-(B)", "YYYY", 5, None, None, "QI-2027-00118", "05"),
    ("부적합번호", "NC_NCR", "NCR-(A)-(B)", "YYYY", 4, None, None, "NCR-2027-0031", "05"),
    ("ITP번호", "QI_ITP", "ITP-(P)", "없음", 0, None, "생산계획번호", "ITP-202612150002", "05"),
    ("검사요청번호", "QI_REQ", "QR(A)(B)", "YYYYMMDD", 4, None, None, "QR202701080002", "05"),
    ("데이터북번호", "DB_BOOK", "DB-(P)", "없음", 0, None, "호기번호", "DB-HRS-260302-001-01", "06"),
    ("추적조사번호", "TR_CASE", "TC-(A)-(B)", "YYYY", 4, None, None, "TC-2027-0003", "06"),
    ("POP단말번호", "SY_TERM", "POP-(C)-(B)", "없음", 3, "공장", None, "POP-P1-005", "01"),
    ("작업표준서번호", "MD_STD_WI", "WI-(P)-(B)", "없음", 3, None, "공정코드", "WI-P50-003", "01"),
    ("검사기준서번호", "MD_STD_IS", "IS-(P)-(B)", "없음", 3, None, "공정코드", "IS-P70-001", "01"),
]


@seed_helper
def add_rule(s, rule_cd: str, name: str, pattern: str, date_kind: str = "없음", serial_len: int = 4, *,
             unit_c: str | None = None, parent_desc: str | None = None, sample: str = "", owner_doc: str = "01",
             auto_yn: bool = True, remark: str | None = None) -> SyExtKeyRule:
    """채번 규칙 한 줄. `date_kind` `YYYYMMDD`·`YYMMDD`·`YYYY`·`없음`(글), `serial_len` 0 = `(B)` 없음,
    `unit_c` `공장`(구성정의에 `(C)`가 있을 때), `parent_desc` `(P)`의 뜻. 이미 있으면 고친다."""
    r = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).first()
    if r is None:
        r = SyExtKeyRule(rule_cd=rule_cd)
        s.add(r)
    _set(r, rule_name=name, owner_doc=owner_doc, auto_yn=auto_yn, pattern=pattern, date_kind=date_kind,
         serial_len=serial_len, unit_c=unit_c, parent_desc=parent_desc, sample=sample, remark=remark)
    s.flush()
    return r


def run(s):
    for name, cd, pattern, a, b, c, p, sample, doc in RULES:
        add_rule(s, cd, name, pattern, a, b, unit_c=c, parent_desc=p, sample=sample, owner_doc=doc)
