"""원가 프로세스 메뉴·프로그램·메뉴 항목 (ERP 06 2절). 화면 33개(1차 25, 2차 8)를 모두 등록하고 `phase`로 가른다.

- 프로그램ID는 설계서가 정하지 않아 `FrmWCO` + 영문 이름으로 정했다(01의 `FrmWSY…`·`FrmWDA…` 규칙). 약칭 `co`가 주소 앞부분이 된다.
- 프로세스메뉴ID도 설계서에 없어 `COS-001`~로 정했다. 폴더 = 프로세스 메뉴다(00-개요 2.1절).
- `[PJT] 실행예산/ISSUE`는 02가 소유하는 프로세스 메뉴라 06은 그 이름의 메뉴가 이미 있으면 거기에 프로젝트예산대비실적현황만 더한다.
  02의 seed가 늦게 돌아 아직 없으면 `COS-006`으로 만든다(02가 같은 이름을 다시 만들지 않도록 이름으로 찾아 쓰라고 보고에 적었다).
- 프로세스 메뉴 그림의 화살표·점선(2절 그림)은 이번 단계에 그리지 않는다(`sy_proc_menu_link`는 2차 Editor). 항목만 시트 순서로 놓는다.
- 화면 코드가 아직 없으므로 메뉴에서는 "준비 중"으로 보인다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from ...sy.models import SyProcMenu, SyProgram
from ...sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 610

SHARED_BUDGET_MENU = "[PJT] 실행예산/ISSUE"

# (ID, 이름, 대메뉴, 묶음)
PROC_MENUS = [
    ("COS-001", "[원가/수익성] 원가기본설정", "원가/손익", "기본정보"),
    ("COS-002", "[PJT원가/수익성] 제조원가", "원가/손익", "업무처리"),
    ("COS-003", "[원가/수익성] 제조원가", "원가/손익", "업무처리"),
    ("COS-004", "[원가/수익성] 총원가", "원가/손익", "업무처리"),
    ("COS-005", "[경영자정보] 프로젝트 현황", "경영통계", "경영개선"),
]

# (프로세스 메뉴 ID 또는 공유 메뉴 이름, 화면, 프로그램ID, 종류, 차수, 금액 열 있음)
PROGRAMS = [
    ("COS-001", "환경설정(원가)", "FrmWCOEnv", "입력", 1, False),
    ("COS-001", "원가계산체계정의", "FrmWCOCostSystem", "입력", 1, False),
    ("COS-001", "코스트센터등록", "FrmWCOCostCenter", "입력", 1, False),
    ("COS-001", "원가계정범위등록", "FrmWCOAcctScope", "입력", 1, False),
    ("COS-001", "원가계정등록", "FrmWCOCostAcct", "입력", 1, False),
    ("COS-001", "원가전표대체계정등록", "FrmWCOSlipAcct", "입력", 1, False),
    ("COS-001", "배부기준등록", "FrmWCOAllocBasis", "입력", 1, False),
    ("COS-001", "프로젝트배부기준등록", "FrmWCOPjtAllocBasis", "입력", 1, False),
    ("COS-002", "프로젝트제조배부방법등록", "FrmWCOPjtAllocMethod", "입력", 1, False),
    ("COS-002", "프로젝트제조결산처리(통합)", "FrmWCOPjtClose", "처리", 1, True),
    ("COS-002", "자재단가계산처리(프로젝트개별법)", "FrmWCOPjtMatPrice", "처리", 1, True),
    ("COS-002", "프로젝트별호기배부기준등록", "FrmWCOUnitAllocBasis", "입력", 1, False),
    ("COS-002", "프로젝트장비호기별원가배부", "FrmWCOUnitAlloc", "처리", 1, True),
    ("COS-002", "프로젝트원가결산전표처리", "FrmWCOCloseSlip", "처리", 1, True),
    ("COS-002", "프로젝트제조원가마감", "FrmWCOCostClose", "처리", 1, True),
    ("COS-002", "중단된프로젝트재공대체처리", "FrmWCOWipTransfer", "처리", 2, True),
    ("COS-002", "결산데이터체크조회", "FrmWCOCloseCheckList", "조회", 1, True),
    ("COS-002", "회계실적집계조회", "FrmWCOAcctSumList", "조회", 1, True),
    ("COS-002", "배부내역조회", "FrmWCOAllocList", "조회", 1, True),
    ("COS-002", "프로젝트재고금액상세조회", "FrmWCOPjtStockList", "조회", 1, True),
    ("COS-002", "프로젝트별원가조회", "FrmWCOPjtCostList", "조회", 1, True),
    ("COS-002", "프로젝트재공현황", "FrmWCOPjtWipList", "조회", 1, True),
    ("COS-002", "프로젝트매출원가조회", "FrmWCOPjtCogsList", "조회", 1, True),
    ("COS-002", "재무/원가계정별금액비교조회", "FrmWCOFsCompareList", "조회", 1, True),
    ("COS-002", "재무제표조회", "FrmWCOFsList", "조회", 1, True),
    (SHARED_BUDGET_MENU, "프로젝트예산대비실적현황", "FrmWCOPjtBudgetActual", "조회", 1, True),
    ("COS-003", "제조원가배부방법등록", "FrmWCOMfgAllocMethod", "입력", 2, False),
    ("COS-003", "제조원가결산처리", "FrmWCOMfgClose", "처리", 2, True),
    ("COS-004", "수익성분석구조마스터등록", "FrmWCOProfitStructMaster", "입력", 2, False),
    ("COS-004", "수익성분석구조설정등록", "FrmWCOProfitStructSet", "입력", 2, False),
    ("COS-004", "수익성분석지수-분석분류별조회", "FrmWCOProfitList", "조회", 2, True),
    ("COS-005", "프로젝트손익현황", "FrmWCOPjtProfitList", "조회", 2, True),
    ("COS-005", "구매납기준수율조회", "FrmWCOPurDueList", "조회", 2, False),
]


def shared_budget_menu(s) -> SyProcMenu:
    """`[PJT] 실행예산/ISSUE`: 02가 만들었으면 그것을, 아직 없으면 06이 만든다."""
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == SHARED_BUDGET_MENU)).first()
    if m is None:
        raise RuntimeError(f"06 seed: 프로세스 메뉴 '{SHARED_BUDGET_MENU}'가 없습니다. 02의 메뉴 seed(pj/seed/s605_pj_menus.py)가 이 파일보다 먼저 돌아야 합니다.")
    return m


def run(s):
    order = int(s.scalar(select(func.max(SyProcMenu.sort_order))) or 0)
    menus: dict[str, SyProcMenu] = {}
    main_of: dict[str, str] = {}
    for i, (mid, name, main, bundle) in enumerate(PROC_MENUS, start=1):
        menus[mid] = add_proc_menu(s, mid, name, main, bundle, sort_order=order + i)
        main_of[mid] = main
    menus[SHARED_BUDGET_MENU] = shared_budget_menu(s)
    main_of[SHARED_BUDGET_MENU] = "프로젝트"
    for key, name, pid, kind, phase, amount in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, main_of[key], amount_auth=amount)
        add_menu_item(s, menus[key], name, p, kind)
    s.flush()
