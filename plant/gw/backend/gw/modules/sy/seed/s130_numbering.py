"""채번 규칙 (그룹웨어 01 3.3절 표, 계산은 7.10절 `gw.core.next_no`).

규칙 행은 대상 문서마다 하나이고 화면에서 더하거나 지우지 않는다. 이 표의 넷이 그룹웨어의 번호 전부다(3.3절).
"""

from __future__ import annotations

from sqlalchemy import select

from ..models import SyExtKeyRule
from .s100_codes import _set, seed_helper

ORDER = 130

# (외부키생성정의명, rule_cd, 구성정의, (A), (B) 자리, (P) 뜻, 견본, 담당 문서, 최대 길이)
# 문서번호의 최대 길이 30은 ERP `appr_doc_no` varchar(30)에 들어가야 해서다(6.5절). 나머지는 정하지 않는다.
RULES = [
    ("결재문서ID", "AP_DOC_ID", "GW(A)-(B)", "YYYYMMDD", 6, None, "GW20261018-000007", "03", None),
    ("문서번호", "AP_DOC_NO", "(P)-(A)-(B)", "YYYY", 4, "양식의 번호 머리(02 form_no_head)", "PPR-2026-0031", "03", 30),
    ("연동작성건번호", "EX_DRAFT_NO", "EX(A)-(B)", "YYYYMMDD", 4, None, "EX20261018-0001", "04", None),
    ("직인사용번호", "FM_SEAL_USE", "SEAL-(A)-(B)", "YYYY", 4, None, "SEAL-2026-0001", "02", None),
]


@seed_helper
def add_rule(s, rule_cd: str, name: str, pattern: str, date_kind: str = "없음", serial_len: int = 4, *,
             parent_desc: str | None = None, max_len: int | None = None, sample: str = "", owner_doc: str = "01",
             auto_yn: bool = True, remark: str | None = None) -> SyExtKeyRule:
    """채번 규칙 한 줄. `date_kind`는 글(`YYYYMMDD`·`YYMMDD`·`YYYYMM`·`YYYY`·`없음`)이고 코드값이 아니다(6.5절).
    `serial_len` 0 = `(B)` 없음, `parent_desc` = `(P)`의 뜻. 이미 있으면 고친다."""
    r = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).first()
    if r is None:
        r = SyExtKeyRule(rule_cd=rule_cd)
        s.add(r)
    _set(r, rule_name=name, owner_doc=owner_doc, auto_yn=auto_yn, pattern=pattern, date_kind=date_kind,
         serial_len=serial_len, parent_desc=parent_desc, max_len=max_len, sample=sample, remark=remark)
    s.flush()
    return r


def run(s):
    for name, cd, pattern, a, b, p, sample, doc, mx in RULES:
        add_rule(s, cd, name, pattern, a, b, parent_desc=p, max_len=mx, sample=sample, owner_doc=doc)
