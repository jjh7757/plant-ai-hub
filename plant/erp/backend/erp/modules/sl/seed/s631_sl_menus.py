"""영업 프로세스 메뉴 둘과 화면 7개 (ERP 05 2절). 전부 2차라 화면 코드가 없고 `phase`가 2다.

프로그램 ID는 설계서가 정하지 않아 01의 방식(`FrmW` + 모듈 약칭 두 글자 + 영문 화면 이름)으로 정했다. [자체]
프로세스 메뉴 이름은 설계서 2절 표의 것(`[영업] 견적`, `[영업] 서비스관리(B2B)`)이다.
"""

from erp.modules.sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 631

PROC_MENUS = [
    ("SLE-001", "[영업] 견적", "영업/수출", "업무처리"),
    ("SLS-001", "[영업] 서비스관리(B2B)", "영업/수출", "업무처리"),
]

PROGRAMS = [
    ("SLE-001", "견적입력", "FrmWSLEstimate", "입력", 2),
    ("SLE-001", "견적조회", "FrmWSLEstimateList", "조회", 2),
    ("SLS-001", "서비스관리기준설정", "FrmWSLServiceCfg", "입력", 2),
    ("SLS-001", "서비스접수", "FrmWSLService", "입력", 2),
    ("SLS-001", "서비스접수조회", "FrmWSLServiceList", "조회", 2),
    ("SLS-001", "서비스처리", "FrmWSLServiceProc", "입력", 2),
    ("SLS-001", "서비스처리조회", "FrmWSLServiceProcList", "조회", 2),
]


def run(s):
    menus, main_of = {}, {}
    for mid, name, main, bundle in PROC_MENUS:
        menus[mid] = add_proc_menu(s, mid, name, main, bundle)
        main_of[mid] = main
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, main_of[mid])
        add_menu_item(s, menus[mid], name, p, kind)
