"""품질 채번 규칙(ERP 04 4.5절)과 예약 작업.

- 검사의뢰번호·수입검사번호·최종검사번호는 기본 규칙 `(A)(B)`, YYYYMMDD, 4자리다.
- 예약 작업 `IF-PMS-08.QC.DAILY`: 연동 계약 IF-PMS-08(조달·품질 현황, 예약 매일)의 품질 부분. 설계서가 예약 시각을 정하지 않아
  01의 매일 동기화(02:00~02:20) 뒤인 02:40으로 했다. 처리(`@job`)는 다음 단계에 만든다. 그 전에 실행되면 실행 기록에
  "등록되지 않은 처리"로 남는다. 자재(조달) 부분은 03이 맡는다.
"""

from datetime import time

from ...sy.seed.s140_numbering import add_rule
from ...sy.seed.s180_jobs import add_job

ORDER = 671

RULES = [
    ("QC_INSP_REQ", "검사의뢰번호"),
    ("QC_INCOMING", "수입검사번호"),
    ("QC_FINAL", "최종검사번호"),
]


def run(s):
    for cd, name in RULES:
        add_rule(s, cd, name)
    add_job(s, "품질 현황 동기화(PMS)", "IF-PMS-08.QC.DAILY", "매일", time(2, 40), owner_doc="04")
