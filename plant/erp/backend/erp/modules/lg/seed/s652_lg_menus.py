"""물류 프로세스 메뉴·프로그램·메뉴 항목 (ERP 04 2.1·2.2절 중 물류 화면 14개: 1차 6, 2차 8).

- `[물류] 기본정보`(`LGS-001`)는 ERP 01이 창고등록과 함께 만들었다. 여기서는 그 메뉴에 네 화면의 항목만 더한다.
- 새 프로세스 메뉴 ID: `LGM-001` `[물류] 자재이동/기타입출고`, `LGC-001` `[물류] 재고실사`, `LGP-001` `[PJT물류] 프로젝트재고`.
- 프로그램ID는 `FrmWLG` + 화면 이름(영문).
"""

from sqlalchemy import select

from ...sy.models import SyProcMenu
from ...sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 652

NEW_MENUS = [
    ("LGM-001", "[물류] 자재이동/기타입출고", "물류", "업무처리"),
    ("LGC-001", "[물류] 재고실사", "물류", "업무처리"),
    ("LGP-001", "[PJT물류] 프로젝트재고", "물류", "업무처리"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수) — 2.2절의 #번호 순서
PROGRAMS = [
    ("LGS-001", "재고현황", "FrmWLGStock", "조회", 1),  # 35
    ("LGS-001", "수불원장조회", "FrmWLGLedgerList", "조회", 1),  # 36
    ("LGS-001", "Lot재고조회", "FrmWLGLotStock", "조회", 1),  # 37
    ("LGS-001", "Lot추적조회", "FrmWLGLotTrace", "조회", 2),  # 38
    ("LGS-001", "가용재고조회", "FrmWLGAvailStock", "조회", 2),  # 39
    ("LGM-001", "자재이동입력", "FrmWLGMove", "입력", 2),  # 40
    ("LGM-001", "기타입고입력", "FrmWLGEtcIn", "입력", 2),  # 41
    ("LGM-001", "기타출고입력", "FrmWLGEtcOut", "입력", 1),  # 42
    ("LGC-001", "재고실사입력", "FrmWLGCount", "입력", 2),  # 43 (입력·처리)
    ("LGP-001", "프로젝트재고조회", "FrmWLGPjtStock", "조회", 1),  # 44
    ("LGP-001", "창고별프로젝트재고조회", "FrmWLGWhPjtStock", "조회", 1),  # 45
    ("LGP-001", "대체자재재고조회", "FrmWLGSubStock", "조회", 2),  # 46
    ("LGP-001", "프로젝트자재대체요청입력", "FrmWLGTransferReq", "입력", 2),  # 47
    ("LGP-001", "프로젝트자재대체입력", "FrmWLGTransfer", "입력", 2),  # 48
]


def run(s):
    menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "LGS-001"))}
    for i, (mid, name, main, bundle) in enumerate(NEW_MENUS, start=1):
        menus[mid] = add_proc_menu(s, mid, name, main, bundle, sort_order=300 + i)
    for mid, name, pid, kind, phase in PROGRAMS:
        add_menu_item(s, menus[mid], name, add_program(s, pid, name, kind, phase, "물류"), kind)
