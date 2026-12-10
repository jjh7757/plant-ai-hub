"""전결 규정 1판과 행(3.6절), 직책 서열(3.7절). 금액은 부가세를 뺀 원화.

1판: 적용 시작일 2026-03-02, 상태 `확정`, 확정자 `SYSTEM`(seed), 근거 결재 문서 없음(seed는 `al.reg_need_doc`의 예외), 개정 사유
"시스템 사용 시작". 확정일시는 적용 시작일 0시(설계서가 비운 값). "전결 최소 직책"이 `대표`인 행이 "전결 없음"이고 그 행의
"대결자 전결"은 설계서가 `—`라 0으로 넣는다.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from ...fm.models import FmForm
from ...sy.services import system_user
from ..models import AlDutyRank, AlFinalReg, AlFinalRegRow

ORDER = 670

EFFECTIVE_FROM = date(2026, 3, 2)
M5, M5E = Decimal(50_000_000), Decimal(500_000_000)
M10, M100 = Decimal(10_000_000), Decimal(100_000_000)

# 프로젝트 구매품의서 구간(1~3행). 2차 양식 두 개(10~15행)가 같은 구간을 쓴다
PUR_BANDS = [
    (Decimal(0), M5, "팀장", True, "구매팀장 전결"),
    (M5, M5E, "본부장", True, "사업관리본부장 전결"),
    (M5E, None, "대표", False, "전결 없음(대표 결재)"),
]

# (양식코드, 금액 없음, 금액 이상, 금액 미만, 전결 최소 직책, 대결자 전결, 뜻)
ROWS = (
    [("ERP_PJT_PUR", False, a, b, d, dl, t) for a, b, d, dl, t in PUR_BANDS]
    + [("ERP_PJT_BGT", False, Decimal(0), None, "대표", False, "전결 없음"),
       ("ERP_SLIP", False, Decimal(0), None, "팀장", True, "재무팀장 전결"),
       ("GEN_DRAFT", True, None, None, "본부장", True, "본부장 전결"),
       ("GEN_APPR", False, Decimal(0), M10, "팀장", True, None),
       ("GEN_APPR", False, M10, M100, "본부장", True, None),
       ("GEN_APPR", False, M100, None, "대표", False, "전결 없음")]
    + [("ERP_PUR", False, a, b, d, dl, t) for a, b, d, dl, t in PUR_BANDS]
    + [("ERP_PJT_OSC", False, a, b, d, dl, t) for a, b, d, dl, t in PUR_BANDS]
)

# 3.7절 직책 서열(클수록 높다)
RANKS = [("팀원", 10), ("파트장", 20), ("팀장", 30), ("공장장", 40), ("본부장", 50), ("대표", 60)]


def run(s):
    sysu = system_user("SYSTEM", session=s)
    reg = AlFinalReg(reg_rev=1, reg_name="위임전결 규정(결재 금액)", status=code("2512", "확정", session=s),
                     effective_from=EFFECTIVE_FROM, change_reason="시스템 사용 시작", basis_doc_id=None, confirmed_by=sysu,
                     confirmed_at=datetime(2026, 3, 2, 0, 0, 0))
    s.add(reg)
    s.flush()
    forms = {f.form_cd: f.form_seq for f in s.scalars(select(FmForm))}
    for no, (form_cd, no_amount, a, b, duty, deleg, memo) in enumerate(ROWS, start=1):
        s.add(AlFinalRegRow(reg_seq=reg.reg_seq, row_no=no, form_seq=forms[form_cd], no_amount_yn=no_amount, amount_from=a,
                            amount_to=b, min_duty_cd=code("2005", duty, session=s), delegate_final_yn=deleg, remark=memo))
    for name, rank in RANKS:
        s.add(AlDutyRank(reg_seq=reg.reg_seq, duty_cd=code("2005", name, session=s), duty_name=name, rank_no=rank))
    s.flush()
