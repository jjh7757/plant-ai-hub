"""채번 규칙 9개, 환경설정 3개, 예약 작업 1개, 결재 연동 문서의 화면 연결 (ERP 02 3.9·4.5·9절).

- 채번 규칙(4.5절): 프로젝트번호(`PJT_NO`)는 01이 이미 넣었다. 나머지 `YYYYMMDD` + 4자리 번호 아홉 개를 더한다.
  프로젝트 차수·호기 품번·실행예산 차수·보고차수는 규칙이 아니라 계산이라 넣지 않는다.
- 환경설정 `프로젝트` 노드(3.9절). 코드가 읽는 키는 설계서에 없어 `PJ_` 머리로 정했다.
- 예약 작업: IF-PMS-10 실적공수(매일 밤). 처리(`@job`)는 다음 단계에서 `jobs/`에 등록한다. 그 전에 실행되면 실행 기록에 "등록되지 않은 처리"로 남는다.
- Action권한: 02의 확정·완료·중단·예산확정은 Action이 아니라 01의 확정권한등록(8.2절)이라 이 모듈이 더하는 Action은 없다.
- 결재 연동 문서 `PjtBudget`(01 seed가 설정 행을 이미 넣었다)의 화면 연결: 프로젝트실행예산수립(`FrmWPJBudget`), 일련번호 칸 `budget_seq`,
  번호 칸 `budget_no`, 머리 테이블 `pj_budget`.
"""

from __future__ import annotations

from datetime import time

from erp.modules.sy.seed.s140_numbering import add_rule
from erp.modules.sy.seed.s150_env import add_env
from erp.modules.sy.seed.s170_confirm_appr import add_appr_program
from erp.modules.sy.seed.s180_jobs import add_job

ORDER = 618

# (이름, rule_cd) — 모두 (A)(B), YYYYMMDD, 4자리
RULES = [
    ("실행예산번호", "PJ_BUDGET"),
    ("프로젝트비용번호", "PJ_COST"),
    ("출고요청번호", "PJ_OUT_REQ"),
    ("출고번호", "PJ_OUT"),
    ("반품번호", "PJ_RET"),
    ("매출번호(진행률)", "SL_PJT_PROG"),
    ("거래명세서번호", "SL_PJT_INV"),
    ("세금계산서번호", "SL_PJT_TAX"),
    ("입금번호", "SL_PJT_RCPT"),
]

# (키, 이름, 형식, 값, 설명)
ENVS = [
    ("PJ_CC_NAME_BASIS", "활동센터명 생성 기준", "text", "프로젝트번호", "프로젝트명 / 프로젝트번호"),
    ("PJ_MH_BASE_UNIT", "프로젝트 기준 공수단위", "text", "Man/Hour", "공수단위등록의 단위 이름"),
    ("PJ_RES_INPUT_UNIT", "인적자원 실적 입력 단위", "text", "월별", "월별 / 일별. 일별은 만들지 않아 월별로 고정"),
]


def run(s) -> None:
    for name, cd in RULES:
        add_rule(s, cd, name)
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, "프로젝트", key, name, vt, val, description=desc, owner_doc="02", sort_order=100 + i)
    add_job(s, "실적공수 송신(PMS)", "IF-PMS-10.DAILY", "매일", time(23, 30), owner_doc="02")
    add_appr_program(s, "PjtBudget", "FrmWPJBudget", "budget_seq", "budget_no", "pj_budget")
