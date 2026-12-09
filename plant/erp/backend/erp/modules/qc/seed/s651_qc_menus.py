"""품질 프로세스 메뉴·프로그램·메뉴 항목 (ERP 04 2.1·2.2절 중 품질 화면 7개: 1차 7).

- 프로세스 메뉴 ID는 정했다: `QCI-001` `[생산] 구매검사관리`, `QCF-001` `[생산] 최종공정검사관리`, `QCP-001` `[PJT품질] 공정검사`.
- `검사항목등록`·`공정별검사항목등록`은 설계서가 `[PJT] 기본정보`(02의 폴더)에 둔다고 했으나, 그 프로세스 메뉴는 02가 만든다.
  권한은 8.1절이 `[PJT품질] 공정검사 (검사 기준정보 포함)`로 묶었으므로 이 두 화면은 `QCP-001`에 넣고, 프로그램의 대메뉴만
  `프로젝트`로 둔다. 02의 `[PJT] 기본정보`에도 같은 프로그램을 더하려면 02가 `sy_program`을 찾아 `add_menu_item`으로 잇는다.
- 프로그램ID는 `FrmWQC` + 화면 이름(영문).
"""

from ...sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 651

PROC_MENUS = [
    ("QCI-001", "[생산] 구매검사관리", "품질", "업무처리"),
    ("QCF-001", "[생산] 최종공정검사관리", "품질", "업무처리"),
    ("QCP-001", "[PJT품질] 공정검사", "품질", "업무처리"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수, 프로그램 대메뉴)
PROGRAMS = [
    ("QCP-001", "검사항목등록", "FrmWQCInspItem", "입력", 1, "프로젝트"),  # 9
    ("QCP-001", "공정별검사항목등록", "FrmWQCProcInspItem", "입력", 1, "프로젝트"),  # 10
    ("QCI-001", "검사의뢰조회", "FrmWQCInspReqList", "조회", 1, "품질"),  # 30
    ("QCI-001", "수입검사입력", "FrmWQCIncomingInsp", "입력", 1, "품질"),  # 31
    ("QCF-001", "최종검사관리", "FrmWQCFinalInsp", "입력", 1, "품질"),  # 32
    ("QCP-001", "프로젝트공정검사결과조회", "FrmWQCProcInspList", "조회", 1, "품질"),  # 33
    ("QCP-001", "부적합조회", "FrmWQCNcrList", "조회", 1, "품질"),  # 34
]


def run(s):
    menus = {}
    for i, (mid, name, main, bundle) in enumerate(PROC_MENUS, start=1):
        menus[mid] = add_proc_menu(s, mid, name, main, bundle, sort_order=200 + i)
    for mid, name, pid, kind, phase, main in PROGRAMS:
        add_menu_item(s, menus[mid], name, add_program(s, pid, name, kind, phase, main), kind)
