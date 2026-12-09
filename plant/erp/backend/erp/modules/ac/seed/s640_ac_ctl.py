"""회계의 환경설정·Action 화면 연결·결재 연동 문서 `Slip`의 화면 (ERP 05 5.20·8·9절).

- 채번 규칙: 전표마스터번호·전표승인번호(회계전표번호)는 01의 `s140_numbering.py`에 이미 있다. 05가 더할 규칙은 없다.
- 예약 작업: 05에는 없다(설계서 9절 — 연동 인터페이스와 정기 작업이 없다).
- 환경설정: 회계SuperUser가 전표승인 월마감 뒤에도 마감취소 없이 고칠 수 있는지(5.20절 ④ "설정에 따라"). 기본은 켬. [자체]
  서비스관리기준설정(5.3절)은 sl 쪽 seed가 가진다.
- Action: 01이 미리 넣은 `AC.` Action 다섯을 화면에 잇는다.
- 결재 연동 문서 `Slip`(01 `s170`이 문서 행을 만들어 두었다)의 화면: 전표입력과 전표입력(자동전표) 창(9절 IF-GW-02).
"""

from erp.modules.sy.seed.s150_env import add_env
from erp.modules.sy.seed.s160_actions import link_action_program
from erp.modules.sy.seed.s170_confirm_appr import add_appr_program

ORDER = 640

ACTION_PROGRAMS = [
    ("AC.SLIP.APPROVE", "FrmWACSlipApprove"),
    ("AC.BIZCLOSE", "FrmWACBizClose"),
    ("AC.MONTHCLOSE", "FrmWACMonthClose"),
    ("AC.SUPERCLOSE", "FrmWACMonthClose"),
    ("AC.SUPERUSER", "FrmWACSlip"),
]


def run(s):
    add_env(s, "회계", "AC_SUPER_EDIT", "회계SuperUser 마감 뒤 수정 허용", "check", "1",
            description="켜면 회계SuperUser 특별 권한자가 회계SuperUser 월마감 전까지 마감취소 없이 전표를 고친다(05 5.20절 ④)",
            owner_doc="05", sort_order=100)
    for action_cd, program_id in ACTION_PROGRAMS:
        link_action_program(s, action_cd, program_id)
    for program_id in ("FrmWACSlip", "FrmWACSlipAuto"):
        add_appr_program(s, "Slip", program_id, "slip_seq", "slip_no", "ac_slip")
