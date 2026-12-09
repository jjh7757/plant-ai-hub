"""회계 프로세스 메뉴 4개와 화면 16개 (ERP 05 2절). 전부 1차이고 화면 코드는 다음 단계에 생긴다(그때까지 메뉴에서 "준비 중").

프로그램 ID는 설계서가 정하지 않아 01의 방식(`FrmW` + 모듈 약칭 두 글자 + 영문 화면 이름)으로 정했다. [자체]
`전표입력(자동전표)` 창은 팝업이라 메뉴에는 보이지 않는다(권한 판정을 위해 프로세스 메뉴 `[회계] 전표`의 항목으로만 둔다).
`[결산] 회계결산`의 프로세스 그림(결산대체 → 전표입력 월마감 ⇄ 시산표금액확인 → …)은 그림 요소 편집(2차)에서 그린다.
"""

from erp.modules.sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 630

# (ID, 이름, 대메뉴, 묶음)
PROC_MENUS = [
    ("ACB-001", "[회계] 기본정보", "회계", "기본정보"),
    ("ACS-001", "[회계] 전표", "회계", "업무처리"),
    ("ACR-001", "[회계] 채권채무결제", "회계", "업무처리"),
    ("ACC-001", "[결산] 회계결산", "회계", "적기 마감"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수)
PROGRAMS = [
    ("ACB-001", "계정과목등록", "FrmWACAccount", "입력", 1),
    ("ACB-001", "관리항목등록", "FrmWACMgmtItem", "입력", 1),
    ("ACB-001", "증빙등록", "FrmWACEvidence", "입력", 1),
    ("ACB-001", "금융기관계좌등록", "FrmWACBankAcct", "입력", 1),
    ("ACB-001", "전표유형등록", "FrmWACSlipType", "입력", 1),
    ("ACB-001", "자동전표계정설정", "FrmWACAutoSlipAcct", "입력", 1),
    ("ACB-001", "자동전표환경설정", "FrmWACAutoSlipCfg", "입력", 1),
    ("ACS-001", "전표입력", "FrmWACSlip", "입력", 1),
    ("ACS-001", "전표입력(자동전표)", "FrmWACSlipAuto", "팝업", 1),
    ("ACS-001", "전표조회", "FrmWACSlipList", "조회", 1),
    ("ACS-001", "전표승인", "FrmWACSlipApprove", "처리", 1),
    ("ACC-001", "업무마감", "FrmWACBizClose", "처리", 1),
    ("ACC-001", "회계월마감", "FrmWACMonthClose", "처리", 1),
    ("ACC-001", "시산표조회", "FrmWACTrialBal", "조회", 1),
    ("ACR-001", "거래처별채권채무잔액조회", "FrmWACCustBal", "조회", 1),
    ("ACR-001", "계정별원장조회", "FrmWACLedger", "조회", 1),
]


def run(s):
    menus, main_of = {}, {}
    for mid, name, main, bundle in PROC_MENUS:
        menus[mid] = add_proc_menu(s, mid, name, main, bundle)
        main_of[mid] = main
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, main_of[mid])
        popup = kind == "팝업"
        add_menu_item(s, menus[mid], name, p, "입력" if popup else kind, show_in_menu=not popup)
