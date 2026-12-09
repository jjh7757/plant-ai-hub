"""[PJT외주] 외주계약 프로세스 메뉴 1개, 프로그램 7개(모두 2차), 그룹 권한, 결재 연동 화면, 확정권한 (ERP 03 2절·8.1절).

외주 모듈의 사용자정의코드(5010 외주계약유형, 5011 프로젝트지급조건)는 대분류 표가 03 설계서 한 곳에 있어 구매 seed
(`modules/pu/seed/s630_pu_codes.py`)가 넣는다. 채번 규칙(`OS_REQ`·`OS_CONTRACT`·`OS_SETTLE`)은 01이 이미 넣었다.
"""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.os.programs import (
    APPR_PROGRAMS, CONFIRM_TARGET, CONFIRM_USER_ID, EXCEPTS, GROUPS, MATRIX, PROC_MENUS, PROGRAMS,
)
from erp.modules.sy.models import SyConfirmAuth, SyUser
from erp.modules.sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program
from erp.modules.sy.seed.s130_groups import grant, group_except
from erp.modules.sy.seed.s170_confirm_appr import add_appr_program

ORDER = 640
MAIN_MENU = "구매/수입"


def run(s):
    menus = {}
    for i, (mid, name, bundle) in enumerate(PROC_MENUS):
        menus[mid] = add_proc_menu(s, mid, name, MAIN_MENU, bundle, sort_order=105 + i)
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, MAIN_MENU)
        add_menu_item(s, menus[mid], name, p, "입력" if kind == "팝업" else kind)  # 그림요소종류(1013)에 팝업이 없다
    for mid, levels in MATRIX.items():
        for gname, lv in zip(GROUPS, levels):
            if lv:
                grant(s, gname, mid, lv)
    for gname, pid, rw in EXCEPTS:
        group_except(s, gname, pid, rw, True, True, rw)
    for doc, pid, seq_ctrl, no_ctrl, head in APPR_PROGRAMS:
        add_appr_program(s, doc, pid, seq_ctrl, no_ctrl, head)
    boss = s.scalars(select(SyUser).where(SyUser.user_id == CONFIRM_USER_ID)).first()
    if boss is None:
        raise RuntimeError(f"03 seed: 구매팀장 사용자 {CONFIRM_USER_ID}가 없습니다. 01의 인사 시연 seed(hr/seed/s400…)가 먼저 돌아야 합니다.")
    s.add(SyConfirmAuth(confirm_target=code("1020", CONFIRM_TARGET, session=s), user_seq=boss.user_seq,
                        can_confirm=True, can_cancel=True))
    s.flush()
