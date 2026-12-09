"""프로세스 메뉴 10개와 프로그램 50개(1차 31·2차 19)와 메뉴 항목 (ERP 02 2.1·2.2절).

- 프로그램ID는 설계서에 없어 `FrmWPJ` + 영어 이름으로 정했다(주소 앞부분은 `/api/v1/pj/{프로그램ID}`). 화면 코드가 아직 없어 메뉴에서는 "준비 중"이다.
- 프로세스 메뉴ID는 `PJT-001`~`PJT-010`으로 정했다(02 2.2절 순서). 2.2절의 `[PJT영업] 매출청구(내수)`와 `입금`은 8.1절이 한 줄로 묶었으나
  메뉴 이름은 둘이라 둘 다 만든다.
- S14 프로젝트마감은 `[PJT] 기본정보`와 `[PJT] 프로젝트마감`(적기 마감) 두 메뉴에 나온다(같은 프로그램, 메뉴 항목 둘).
- S16 프로젝트차수조회는 S15의 팝업이라 프로그램만 만들고 메뉴 항목은 두지 않는다. (S30) 프로젝트예산대비실적현황은 06이 만든다
  (메뉴 자리는 `[PJT] 실행예산/ISSUE`). `[PJT] 기본정보`의 타 모듈 화면(사용자정의코드등록·공정·검사항목등록·공정별검사항목등록)도 각 소유 모듈이 더한다.
- ◇매출대상·◇매출인식기준·◇구매/외주는 "판단" 아이콘이라 프로그램 없는 항목으로 둔다(업무 메뉴에는 나오지 않는다).
"""

from __future__ import annotations

from erp.modules.sy.models import SyProcMenu
from erp.modules.sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 605  # 06이 `[PJT] 실행예산/ISSUE` 메뉴를 이름으로 찾으므로 06의 메뉴 seed(610)보다 앞

MAIN = "프로젝트"  # 1021 대메뉴

# (ID, 이름, 묶음)
PROC_MENUS = [
    ("PJT-001", "[PJT] 기본정보", "기본정보"),
    ("PJT-002", "[PJT] 프로젝트관리", "업무처리"),
    ("PJT-003", "[PJT] 인적자원/WBS", "업무처리"),
    ("PJT-004", "[PJT] 실행예산/ISSUE", "업무처리"),
    ("PJT-005", "[PJT] 비용관리", "업무처리"),
    ("PJT-006", "[PJT] 재료자원", "업무처리"),
    ("PJT-007", "[PJT] 자재출고", "업무처리"),
    ("PJT-008", "[PJT영업] 매출청구(내수)", "업무처리"),
    ("PJT-009", "[PJT영업] 입금", "업무처리"),
    ("PJT-010", "[PJT] 프로젝트마감", "적기 마감"),
]

# (S번호, 화면, 프로그램ID, 종류, 차수) — 2.1절 순서
SCREENS = [
    ("S01", "프로젝트유형등록", "FrmWPJType", "입력", 1),
    ("S02", "프로젝트유형조회", "FrmWPJTypeList", "조회", 1),
    ("S03", "품목생성기본값등록", "FrmWPJItemDefault", "입력", 1),
    ("S04", "프로젝트공수단위등록", "FrmWPJMhUnit", "입력", 2),
    ("S05", "프로젝트자격등급등록", "FrmWPJGrade", "입력", 2),
    ("S06", "인적자원단가표등록", "FrmWPJResRate", "입력", 2),
    ("S07", "인적자원등록", "FrmWPJResource", "입력", 2),
    ("S08", "WBS진척보고주기생성", "FrmWPJReportPeriod", "처리", 1),
    ("S09", "프로젝트비용항목등록", "FrmWPJCostItem", "입력", 2),
    ("S10", "프로젝트예산과목등록", "FrmWPJBudgetAcct", "입력", 1),
    ("S11", "프로젝트예산구조(구조&대상설정)", "FrmWPJBudgetStruct", "입력", 1),
    ("S12", "프로젝트권한등록", "FrmWPJAuth", "입력", 1),
    ("S13", "프로젝트슈퍼권한등록", "FrmWPJSuperAuth", "입력", 1),
    ("S14", "프로젝트마감", "FrmWPJClose", "처리", 1),
    ("S15", "프로젝트입력", "FrmWPJProject", "입력", 1),
    ("S16", "프로젝트차수조회", "FrmWPJProjectRev", "팝업", 1),
    ("S17", "프로젝트조회", "FrmWPJProjectList", "조회", 1),
    ("S18", "프로젝트확정처리", "FrmWPJProjectConfirm", "처리", 1),
    ("S19", "프로젝트완료/중단처리", "FrmWPJProjectDone", "처리", 1),
    ("S20", "프로젝트출고예정내역조회", "FrmWPJOutPlanList", "조회", 2),
    ("S21", "프로젝트수행조직등록", "FrmWPJOrg", "입력", 2),
    ("S22", "인적자원배정(월별)", "FrmWPJResAssign", "입력", 2),
    ("S23", "인적자원실적입력(월별)", "FrmWPJResActual", "입력", 2),
    ("S24", "프로젝트인적자원실적승인", "FrmWPJResActualAppr", "처리", 2),
    ("S25", "프로젝트WBS등록", "FrmWPJWbs", "입력", 1),
    ("S26", "프로젝트WBS진척보고등록", "FrmWPJProgress", "입력", 1),
    ("S27", "프로젝트실행예산수립", "FrmWPJBudget", "입력", 1),
    ("S28", "프로젝트실행예산조회", "FrmWPJBudgetList", "조회", 1),
    ("S29", "프로젝트예산확정처리", "FrmWPJBudgetConfirm", "처리", 1),
    ("S31", "프로젝트비용입력", "FrmWPJCost", "입력", 2),
    ("S32", "프로젝트비용조회", "FrmWPJCostList", "조회", 2),
    ("S33", "프로젝트재료자원등록", "FrmWPJBom", "입력", 1),
    ("S34", "프로젝트재료자원조회(멀티)", "FrmWPJBomList", "조회", 1),
    ("S35", "프로젝트Unit BOM / Unit BOM구성 / Unit BOM일괄등록", "FrmWPJUnitBom", "입력", 2),  # 화면 셋을 한 줄로 묶은 것
    ("S36", "프로젝트출고대상조회(내자)", "FrmWPJOutTargetList", "조회", 1),
    ("S37", "프로젝트자재출고요청", "FrmWPJMatOutReq", "입력", 1),
    ("S38", "프로젝트자재출고요청조회", "FrmWPJMatOutReqList", "조회", 1),
    ("S39", "프로젝트자재출고", "FrmWPJMatOut", "입력", 1),
    ("S40", "프로젝트자재출고조회", "FrmWPJMatOutList", "조회", 1),
    ("S41", "프로젝트자재반품요청", "FrmWPJMatRetReq", "입력", 2),
    ("S42", "프로젝트자재반품", "FrmWPJMatRet", "입력", 2),
    ("S43", "프로젝트예산진행률매출처리", "FrmWPJProgSales", "처리", 2),
    ("S44", "프로젝트청구예정내역조회", "FrmWPJBillPlanList", "조회", 2),
    ("S45", "프로젝트세금계산서입력(청구)", "FrmWPJTaxBillBill", "입력", 2),
    ("S46", "프로젝트납품예정내역조회", "FrmWPJDelivPlanList", "조회", 1),
    ("S47", "프로젝트거래명세서", "FrmWPJInvoice", "입력", 1),
    ("S48", "프로젝트세금계산서입력(매출)", "FrmWPJTaxBillSales", "입력", 1),
    ("S49", "프로젝트세금계산서조회", "FrmWPJTaxBillList", "조회", 1),
    ("S50", "프로젝트입금입력", "FrmWPJReceipt", "입력", 1),
    ("S51", "프로젝트호기별공수조회", "FrmWPJResMhList", "조회", 2),
]

# 프로세스 메뉴 → 화면(2.2절 그림 순서). S16은 팝업이라 메뉴 항목이 없다.
MENU_SCREENS = {
    "PJT-001": ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10", "S11", "S12", "S13", "S14"],
    "PJT-002": ["S15", "S18", "S19", "S17", "S20"],
    "PJT-003": ["S21", "S22", "S23", "S24", "S51", "S25", "S26"],
    "PJT-004": ["S27", "S29", "S28"],
    "PJT-005": ["S31", "S32"],
    "PJT-006": ["S35", "S33", "S34"],
    "PJT-007": ["S36", "S37", "S38", "S39", "S40", "S41", "S42"],
    "PJT-008": ["S46", "S47", "S48", "S44", "S45", "S43"],
    "PJT-009": ["S49", "S50"],
    "PJT-010": ["S14"],
}


def run(s) -> None:
    menus = {mid: add_proc_menu(s, mid, name, MAIN, bundle, sort_order=100 + i)
             for i, (mid, name, bundle) in enumerate(PROC_MENUS, start=1)}
    by_s = {sno: (name, pid, kind, phase) for sno, name, pid, kind, phase in SCREENS}
    progs = {sno: add_program(s, pid, name, kind, phase, MAIN) for sno, (name, pid, kind, phase) in by_s.items()}
    for mid, snos in MENU_SCREENS.items():
        if mid == "PJT-002":
            add_menu_item(s, menus[mid], "◇매출대상", None, "판단", show_in_menu=False)
        if mid == "PJT-006":
            add_menu_item(s, menus[mid], "◇구매/외주/사내제작", None, "판단", show_in_menu=False)
        if mid == "PJT-008":
            add_menu_item(s, menus[mid], "◇매출인식기준", None, "판단", show_in_menu=False)
        for sno in snos:
            name, _pid, kind, _phase = by_s[sno]
            add_menu_item(s, menus[mid], name, progs[sno], kind)
    # ◇매출대상 → [PJT영업] 매출청구(내수) (동일 모듈로 건너감)
    m2: SyProcMenu = menus["PJT-002"]
    add_menu_item(s, m2, "[PJT영업] 매출청구(내수)", None, "동일 모듈", show_in_menu=False, target=menus["PJT-008"])
