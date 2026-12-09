"""구매 프로세스 메뉴 5개, 프로그램 25개(1차 14·2차 11), 메뉴 항목, 그룹 권한과 예외권한 (ERP 03 2절·8.1절).

[PJT외주] 외주계약(`PUR-006`)과 그 화면 7개는 외주 모듈 seed(`modules/os/seed/s640_os_menus.py`)가 더한다. 표는 `modules/pu/programs.py`.
"""

from sqlalchemy import select

from erp.modules.pu.programs import ENV_WRITER_USER_ID, EXCEPTS, GROUPS, MATRIX, PROC_MENUS, PROGRAMS
from erp.modules.sy.models import SyProgram, SyUser, SyUserProgExcept
from erp.modules.sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program
from erp.modules.sy.seed.s130_groups import grant, group_except

ORDER = 631
MAIN_MENU = "구매/수입"


def run(s):
    menus = {}
    base = 100  # 01의 프로세스 메뉴 정렬값(1~)과 겹치지 않게 구매는 100번대
    for i, (mid, name, bundle) in enumerate(PROC_MENUS):
        menus[mid] = add_proc_menu(s, mid, name, MAIN_MENU, bundle, sort_order=base + i)
    progs = {}
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, MAIN_MENU)
        progs[pid] = p
        add_menu_item(s, menus[mid], name, p, kind)
    for mid, levels in MATRIX.items():
        for gname, lv in zip(GROUPS, levels):
            if lv:
                grant(s, gname, mid, lv)
    for gname, pid, rw in EXCEPTS:
        group_except(s, gname, pid, rw, True, True, rw)
    # 구매환경설정 쓰기는 구매팀장만: 그룹은 읽기, 사용자 예외로 쓰기를 연다(8.1절). 사용자(01 시연 인사 seed)가 없으면 멈춘다
    boss = s.scalars(select(SyUser).where(SyUser.user_id == ENV_WRITER_USER_ID)).first()
    if boss is None:
        raise RuntimeError(f"03 seed: 구매팀장 사용자 {ENV_WRITER_USER_ID}가 없습니다. 01의 인사 시연 seed(hr/seed/s400…)가 먼저 돌아야 합니다.")
    env = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWPUEnv")).one()
    s.add(SyUserProgExcept(user_seq=boss.user_seq, program_seq=env.program_seq, can_rw=True, can_read=True,
                           can_excel=True, can_print=True, can_amount=False))
    s.flush()
