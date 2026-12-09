"""프로세스 메뉴와 프로그램 (ERP 01 2.1·2.2절). 1차·2차 모두 등록하고 `phase`로 가른다.

- 프로그램의 주소 앞부분(`api_prefix`)은 `/api/v1/{모듈 약칭}/{프로그램ID}`. 약칭은 프로그램ID의 `FrmW` 뒤 두 글자(SY·HR·DA·IF).
- 업무 메뉴의 화면 목록은 `sy_proc_menu_item`에서 `업무메뉴표시`가 켜진 행이다(5.38절). 1차는 그림을 시트 순서대로 놓는다.
- 그림 요소 종류는 화면 종류로 정했다: 입력·설정 → 직접 입력, 조회 → 현황 조회, 처리 → 일괄 입력. [자체]
- `[물류] 기본정보`는 04가 소유하는 프로세스 메뉴인데 01의 창고등록이 들어가므로 여기서 만든다. 04 설계서에 ID가
  없어 `LGS-001`로 정했다. 04는 이 행에 자기 화면을 더한다(다시 만들지 않는다).
다른 모듈은 자기 seed 파일에서 `add_proc_menu()`·`add_program()`으로 더한다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from ..models import SyProcMenu, SyProcMenuItem, SyProgram

ORDER = 120

# (ID, 이름, 대메뉴, 묶음)
PROC_MENUS = [
    ("OPR-001", "[운영] 사용자등록/권한", "운영/기본", "기본정보"),
    ("OPR-002", "[운영] 사용자정의코드/운영정보", "운영/기본", "기본정보"),
    ("OPR-003", "[운영] 운영환경설정(개발자)", "운영/기본", "기본정보"),
    ("OPR-010", "[운영] 전사정보", "운영/기본", "기본정보"),
    ("BAS-001", "[기본] 품목정보", "운영/기본", "기본정보"),
    ("BAS-002", "[기본] 거래처정보", "운영/기본", "기본정보"),
    ("IFM-001", "[운영] 연동관리", "운영/기본", "기본정보"),
    ("HRM-001", "[인사] 기본정보", "인사", "기본정보"),
    ("HRM-002", "[인사] 발령관리", "인사", "업무처리"),
    ("INT-001", "STEP1 전사정보설정(1/2)", "운영/기본", "도입"),
    ("LGS-001", "[물류] 기본정보", "물류", "기본정보"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수)
PROGRAMS = [
    ("OPR-010", "회사기본정보", "FrmWSYCompany", "입력", 1),
    ("OPR-010", "사업자정보", "FrmWSYBizReg", "입력", 1),
    ("OPR-010", "회계단위및전표관리단위", "FrmWSYAccUnit", "입력", 1),
    ("OPR-010", "사업단위등록", "FrmWSYBizUnit", "입력", 1),
    ("OPR-010", "부서등록", "FrmWSYDept", "입력", 1),
    ("OPR-010", "조직도조회", "FrmWSYOrgChart", "조회", 2),
    ("HRM-001", "사원등록", "FrmWHREmp", "입력", 1),
    ("HRM-001", "외부직원등록", "FrmWHRExtEmp", "입력", 1),
    ("HRM-001", "사원조회", "FrmWHREmpList", "조회", 1),
    ("HRM-002", "인사발령입력", "FrmWHROrder", "입력", 1),
    ("HRM-002", "인사발령조회", "FrmWHROrderList", "조회", 2),
    ("OPR-001", "사용자등록", "FrmWSYUser", "입력", 1),
    ("OPR-001", "사용자비밀번호수정", "FrmWSYUserPw", "처리", 1),
    ("OPR-001", "사용자그룹등록", "FrmWSYUserGroup", "입력", 1),
    ("OPR-001", "그룹별권한등록", "FrmWSYGroupMenuAuth", "입력", 1),
    ("OPR-001", "그룹별세부권한등록", "FrmWSYGroupDetailAuth", "입력", 1),
    ("OPR-001", "그룹별예외권한등록", "FrmWSYGroupProgExcept", "입력", 2),
    ("OPR-001", "사용자별예외권한등록", "FrmWSYUserProgExcept", "입력", 2),
    ("OPR-001", "코드권한등록", "FrmWSYCodeAuth", "입력", 2),
    ("OPR-001", "코드권한그룹별등록", "FrmWSYCodeAuthGrant", "입력", 2),
    ("OPR-001", "확정권한등록", "FrmWSYConfirmAuth", "입력", 1),
    ("OPR-001", "사용자별권한조회", "FrmWSYUserAuthList", "조회", 2),
    ("OPR-001", "Action상수(운영관리)", "FrmWSYAction", "입력", 2),
    ("OPR-001", "Action권한등록", "FrmWSYActionAuth", "입력", 1),
    ("OPR-001", "특별권한등록", "FrmWSYSpecialAuth", "입력", 1),
    ("OPR-001", "IP그룹별대역제한", "FrmWSYIpGroup", "입력", 2),
    ("OPR-001", "사용자계정변경내역조회", "FrmWSYAccountChgList", "조회", 1),
    ("OPR-001", "권한변경내역조회(프로세스메뉴)", "FrmWSYAuthChgList", "조회", 1),
    ("OPR-002", "사용자정의코드등록", "FrmWSYMinorCode", "입력", 1),
    ("OPR-002", "코드관리", "FrmWSYCodeMgr", "설정", 1),
    ("OPR-002", "사용자정의코드분류등록", "FrmWSYMajorCode", "입력", 1),
    ("OPR-002", "환경설정", "FrmWSYEnv", "설정", 1),
    ("OPR-002", "코드별이니셜등록", "FrmWSYCodeInitial", "입력", 1),
    ("OPR-002", "확정기능사용여부", "FrmWSYConfirmUse", "입력", 1),
    ("OPR-002", "업무별외부키생성정의등록", "FrmWSYExtKeyRule", "입력", 1),
    ("OPR-002", "사용자로그인정책", "FrmWSYLoginPolicy", "입력", 1),
    ("OPR-002", "로그인내역조회", "FrmWSYLoginLogList", "조회", 1),
    ("OPR-002", "프로그램사용내역조회", "FrmWSYProgUseList", "조회", 2),
    ("OPR-003", "환경설정(개발자)", "FrmWSYEnvDev", "설정", 1),
    ("OPR-003", "코드관리(개발자)", "FrmWSYCodeMgrDev", "설정", 1),
    ("OPR-003", "프로세스메뉴등록", "FrmWSYProcMenu", "입력", 1),
    ("OPR-003", "프로그램명수정(사이트)-법인별", "FrmWSYProgram", "입력", 2),
    ("OPR-003", "프로그램항목속성수정(사이트)-법인별", "FrmWSYProgramCtrl", "입력", 2),
    ("OPR-003", "Jump등록(사이트)-법인별", "FrmWSYProgramJump", "입력", 2),
    ("OPR-003", "추가정보정의(품목)", "FrmWSYAddInfoDef", "입력", 2),
    ("OPR-003", "전자결재문서설정", "FrmWSYApprDocCfg", "입력", 1),
    ("BAS-001", "품목자산분류", "FrmWDAItemAsset", "입력", 1),
    ("BAS-001", "품목대중소분류", "FrmWDAItemClass", "입력", 1),
    ("BAS-001", "품목기타분류", "FrmWDAItemEtcClass", "입력", 2),
    ("BAS-001", "단위관리", "FrmWDAUnit", "입력", 1),
    ("BAS-001", "품목등록", "FrmWDAItem", "입력", 1),
    ("BAS-001", "자재등록", "FrmWDAMaterial", "입력", 1),
    ("BAS-001", "품목조회", "FrmWDAItemList", "조회", 1),
    ("BAS-002", "거래처종류및코드도움설정", "FrmWDACustKind", "입력", 2),
    ("BAS-002", "거래처등록", "FrmWDACust", "입력", 1),
    ("BAS-002", "거래처조회", "FrmWDACustList", "조회", 1),
    ("BAS-002", "거래처명생략어관리", "FrmWDACustAbbr", "입력", 2),
    ("LGS-001", "창고등록", "FrmWDAWh", "입력", 1),
    ("IFM-001", "연동계정등록", "FrmWIFAccount", "입력", 1),
    ("IFM-001", "예약작업등록", "FrmWIFJob", "입력", 1),
    ("IFM-001", "작업처리결과모니터링", "FrmWIFJobMonitor", "조회", 1),
    ("IFM-001", "연동대기열조회", "FrmWIFOutbox", "처리", 1),
    ("IFM-001", "연동내역조회", "FrmWIFLogList", "조회", 1),
    ("IFM-001", "결재연동현황조회", "FrmWIFApprLinkList", "처리", 1),
]

# 설정 화면 트리의 하위 화면 (5.27·5.29·5.37·5.43절): 하위 → (설정 화면, 트리 경로)
PARENTS = {
    "FrmWSYMajorCode": ("FrmWSYCodeMgr", "사용자정의코드"),
    "FrmWSYCodeInitial": ("FrmWSYEnv", "운영공통"),
    "FrmWSYConfirmUse": ("FrmWSYEnv", "운영공통"),
    "FrmWSYApprDocCfg": ("FrmWSYEnvDev", "그룹웨어"),
    "FrmWSYProcMenu": ("FrmWSYCodeMgrDev", "프로세스메뉴"),
}

# STEP1 전사정보설정(도입, 2.1절): 회사정보 → 조직정보 → 사용자정보 → 거래처관리
INTRO = [("회사정보", "FrmWSYCompany"), ("사업단위", "FrmWSYBizUnit"), ("조직정보", "FrmWSYDept"),
         ("사원", "FrmWHREmp"), ("사용자정보", "FrmWSYUser"), ("거래처관리", "FrmWDACust")]

# 5.26절 메뉴 항목의 괄호 안 낱말 = 대분류의 `코드값등록화면`(sy_major_code.reg_program_variant). 급여는 만들지 않는다
MINOR_CODE_VARIANTS = ["전체", "전사", "인사", "회계", "영업", "생산", "구매", "물류", "PMS"]

ELEM_BY_KIND = {"입력": "직접 입력", "설정": "직접 입력", "조회": "현황 조회", "처리": "일괄 입력"}


def url_module(program_id: str) -> str:
    return program_id[4:6].lower()


def add_proc_menu(s, menu_id: str, name: str, main_menu: str, bundle: str, *, sort_order: int | None = None) -> SyProcMenu:
    m = SyProcMenu(proc_menu_id=menu_id, proc_menu_name=name, main_menu=code("1021", main_menu, session=s),
                   bundle=code("1012", bundle, session=s), lang="ko", spacing=40, sort_order=sort_order, use_yn=True)
    s.add(m)
    s.flush()
    return m


def add_program(s, program_id: str, name: str, kind: str, phase: int, main_menu: str, *, module: str | None = None,
                amount_auth: bool = False, ext_access: bool = False) -> SyProgram:
    mod = module or url_module(program_id)
    p = SyProgram(program_id=program_id, program_name=name, main_menu=code("1021", main_menu, session=s),
                  screen_kind=code("1014", kind, session=s), route=f"/{mod}/{program_id}",
                  api_prefix=f"/api/v1/{mod}/{program_id}", phase=phase, amount_auth_yn=amount_auth,
                  ext_access=ext_access, use_yn=True)
    s.add(p)
    s.flush()
    return p


def add_menu_item(s, menu: SyProcMenu, disp_name: str, program: SyProgram | None, kind: str, *,
                  show_in_menu: bool = True, target: SyProcMenu | None = None) -> SyProcMenuItem:
    serl = int(s.scalar(select(func.max(SyProcMenuItem.serl)).where(SyProcMenuItem.proc_menu_seq == menu.proc_menu_seq)) or 0) + 1
    it = SyProcMenuItem(proc_menu_seq=menu.proc_menu_seq, serl=serl, disp_name=disp_name,
                        elem_kind=code("1013", ELEM_BY_KIND.get(kind, kind), session=s),
                        program_seq=program.program_seq if program else None,
                        target_proc_menu_seq=target.proc_menu_seq if target else None,
                        show_in_menu=show_in_menu, sort_order=serl, help_yn=False)
    s.add(it)
    s.flush()
    return it


def run(s):
    menus = {}
    main_of = {}
    for i, (mid, name, main, bundle) in enumerate(PROC_MENUS, start=1):
        menus[mid] = add_proc_menu(s, mid, name, main, bundle, sort_order=i)
        main_of[mid] = main
    progs = {}
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, main_of[mid])
        progs[pid] = p
        add_menu_item(s, menus[mid], name, p, kind)
    for child, (parent, path) in PARENTS.items():
        progs[child].parent_program_seq = progs[parent].program_seq
        progs[child].node_path = path
    for disp, pid in INTRO:
        add_menu_item(s, menus["INT-001"], disp, progs[pid], "점프 후 입력")
    # 5.26절: 사용자정의코드등록의 모듈별 메뉴 항목. 프로그램은 하나이고 메뉴 노드의 고정 조건(코드값등록화면)으로 나눈다
    item = s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.program_seq == progs["FrmWSYMinorCode"].program_seq)).one()
    item.disp_name = "사용자정의코드등록(전체)"
    for v in MINOR_CODE_VARIANTS[1:]:
        add_menu_item(s, menus["OPR-002"], f"사용자정의코드등록({v})", progs["FrmWSYMinorCode"], "입력")
