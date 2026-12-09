"""구매환경설정(3.3절), Action·확정권한, 결재 연동 문서의 화면, 예약 작업 (ERP 03 3.3·8.1·9절).

- 환경설정 값은 01의 `sy_env`의 `구매/외주` 노드에 둔다. 키와 기본값만 03이 정했다.
- Action `PU.SETTLE.CANCEL`은 01이 `program_seq` 없이 넣어 두었으므로 화면을 잇는다.
- 확정권한 `구매요청`(기본 사용 안 함)·`프로젝트외주계약`은 구매팀장에게 준다(8.1절).
- 예약 작업 `IF-PMS-08.PROCURE`: IF-PMS-08 조달 현황의 자재 부분(매일). 같은 인터페이스의 품질 부분은 04가 따로 정한다.
"""

from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pu.programs import APPR_PROGRAMS, ENV_WRITER_USER_ID
from erp.modules.sy.models import SyConfirmAuth, SyUser
from erp.modules.sy.seed.s150_env import add_env
from erp.modules.sy.seed.s160_actions import link_action_program
from erp.modules.sy.seed.s170_confirm_appr import add_appr_program
from erp.modules.sy.seed.s180_jobs import add_job

ORDER = 632
NODE = "구매/외주"

# (키, 이름, 형식, 기본값, 설명)
ENV = [
    ("PU_DIRECT_PO", "요청·품의 없이 발주 허용", "check", "0", None),
    ("PU_AUTO_IN_NOINSP", "무검사품 납품 저장 시 자동입고", "check", "1", None),
    ("PU_AUTO_IN_PASS", "수입검사 합격 시 자동입고", "check", "1", None),
    ("PU_OVER_DELV_RATE", "납품 허용률(발주 미납수량 대비, %)", "number", "0", None),
    ("PU_BUDGET_CTRL", "구매 예산통제 사용", "check", "0", "품의·외주계약 저장 때 실행예산 초과 검사(7.8절). 표준 기능이 아니다"),
    ("PU_BUDGET_ACCT_PU", "예산과목 기본값(구매)", "text", "직접재료비", None),
    ("PU_BUDGET_ACCT_OS_MAKE", "예산과목 기본값(외주제작)", "text", "외주가공비", None),
    ("PU_BUDGET_ACCT_OS_SVC", "예산과목 기본값(외주용역)", "text", "외주용역비", None),
    ("PU_KRW_ROUND", "원화 금액 끝수 처리", "text", "절사", "절사 / 반올림 / 올림"),
]


def run(s):
    for i, (key, name, vt, val, desc) in enumerate(ENV, start=1):
        add_env(s, NODE, key, name, vt, val, description=desc, owner_doc="03", sort_order=100 + i)
    link_action_program(s, "PU.SETTLE.CANCEL", "FrmWPUPjtSettle")
    for doc, pid, seq_ctrl, no_ctrl, head in APPR_PROGRAMS:
        add_appr_program(s, doc, pid, seq_ctrl, no_ctrl, head)
    boss = s.scalars(select(SyUser).where(SyUser.user_id == ENV_WRITER_USER_ID)).first()
    if boss is None:
        raise RuntimeError(f"03 seed: 구매팀장 사용자 {ENV_WRITER_USER_ID}가 없습니다. 01의 인사 시연 seed(hr/seed/s400…)가 먼저 돌아야 합니다.")
    s.add(SyConfirmAuth(confirm_target=code("1020", "구매요청", session=s), user_seq=boss.user_seq,
                        can_confirm=True, can_cancel=True))
    add_job(s, "조달 현황 송신(PMS)", "IF-PMS-08.PROCURE", "매일", time(2, 30), owner_doc="03")
    s.flush()
