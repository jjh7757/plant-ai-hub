"""생산 프로세스 메뉴·프로그램·메뉴 항목 (ERP 04 2.1·2.2절 중 생산 화면 27개: 1차 17, 2차 10).

- 프로세스 메뉴 ID는 설계서에 없어 정했다: `PDB-001`(기본정보) `PDP-001`·`PDP-002`(주간생산계획) `PDM-001`(자재출고)
  `PDR-001`·`PDR-002`(작업실적). 프로그램ID는 `FrmWPD` + 화면 이름(영문). 주소 앞부분 `/api/v1/pd/{프로그램ID}`.
- `[MES] 주간생산계획`·`[MES] 작업실적`은 `[생산]` 쪽 화면 가운데 MES 연동과 닿는 화면만 다시 놓는다(같은 프로그램).
- 1차·2차를 모두 등록하고 `phase`로 가른다. 화면 코드는 다음 단계에 만든다(그때까지 메뉴에서는 준비 중).
"""

from ...sy.seed.s120_menus import add_menu_item, add_proc_menu, add_program

ORDER = 650

# (ID, 이름, 대메뉴, 묶음)
PROC_MENUS = [
    ("PDB-001", "[생산] 기본정보", "생산/외주", "기본정보"),
    ("PDP-001", "[생산] 주간생산계획", "생산/외주", "업무처리"),
    ("PDP-002", "[MES] 주간생산계획", "생산/외주", "업무처리"),
    ("PDM-001", "[생산] 자재출고관리", "생산/외주", "업무처리"),
    ("PDR-001", "[생산] 작업실적관리", "생산/외주", "업무처리"),
    ("PDR-002", "[MES] 작업실적", "생산/외주", "업무처리"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수) — 2.2절의 #번호 순서
PROGRAMS = [
    ("PDB-001", "공정등록", "FrmWPDProc", "입력", 1),  # 1
    ("PDB-001", "공정흐름유형등록", "FrmWPDRouting", "입력", 1),  # 2
    ("PDB-001", "품목별공정흐름유형등록", "FrmWPDItemRouting", "입력", 1),  # 3
    ("PDB-001", "제품별공정별소요자재등록", "FrmWPDItemProcMat", "입력", 2),  # 4
    ("PDB-001", "워크센터등록", "FrmWPDWorkcenter", "입력", 1),  # 5
    ("PDB-001", "제품별공정별워크센터등록", "FrmWPDItemProcWc", "입력", 1),  # 6
    ("PDB-001", "생산사업장별생산품목등록", "FrmWPDSiteItem", "입력", 1),  # 7
    ("PDB-001", "BOM등록", "FrmWPDBom", "입력", 2),  # 8
    ("PDP-001", "생산의뢰입력", "FrmWPDReq", "입력", 1),  # 11
    ("PDP-001", "생산의뢰품목조회", "FrmWPDReqList", "조회", 2),  # 12
    ("PDP-001", "주간생산계획입력", "FrmWPDPlan", "입력", 1),  # 13 (입력·처리)
    ("PDP-001", "작업지시조회", "FrmWPDWorkOrderList", "조회", 1),  # 14
    ("PDM-001", "자재출고입력", "FrmWPDMatOut", "입력", 2),  # 15
    ("PDR-001", "작업실적입력", "FrmWPDWorkResult", "입력", 1),  # 16
    ("PDR-001", "작업실적조회", "FrmWPDWorkResultList", "조회", 1),  # 17
    ("PDR-001", "작업실적조회(집계)", "FrmWPDWorkResultSum", "조회", 2),  # 18
    ("PDR-001", "작업공수조회", "FrmWPDWorkLaborList", "조회", 1),  # 19
    ("PDR-001", "자재투입조회-품목별", "FrmWPDMatInputByItem", "조회", 2),  # 20
    ("PDR-001", "자재투입조회-자재별", "FrmWPDMatInputByMat", "조회", 2),  # 21
    ("PDR-001", "실자재투입현황", "FrmWPDMatInputStatus", "조회", 1),  # 22
    ("PDR-001", "작업실적불량수량조회", "FrmWPDBadQtyList", "조회", 1),  # 23
    ("PDR-001", "재작업지시", "FrmWPDRework", "처리", 1),  # 24
    ("PDR-001", "생산입고대기조회", "FrmWPDProdInWait", "조회", 1),  # 25
    ("PDR-001", "생산입고입력", "FrmWPDProdIn", "입력", 1),  # 26
    ("PDR-001", "생산입고조회", "FrmWPDProdInList", "조회", 2),  # 27
    ("PDR-001", "실적생성부서일괄수정", "FrmWPDResultDeptEdit", "처리", 2),  # 28
    ("PDR-001", "외주용역비전표처리", "FrmWPDOsSlip", "처리", 2),  # 29
]

# MES 메뉴에 다시 놓는 화면(같은 프로그램)
MES_ITEMS = {
    "PDP-002": ["FrmWPDPlan", "FrmWPDWorkOrderList"],
    "PDR-002": ["FrmWPDWorkResult", "FrmWPDWorkResultList", "FrmWPDWorkLaborList", "FrmWPDMatInputStatus",
                "FrmWPDBadQtyList", "FrmWPDRework", "FrmWPDProdInWait", "FrmWPDProdIn"],
}


def run(s):
    menus = {}
    for i, (mid, name, main, bundle) in enumerate(PROC_MENUS, start=1):
        menus[mid] = add_proc_menu(s, mid, name, main, bundle, sort_order=100 + i)
    progs, kinds = {}, {}
    for mid, name, pid, kind, phase in PROGRAMS:
        p = add_program(s, pid, name, kind, phase, "생산/외주")
        progs[pid], kinds[pid] = p, kind
        add_menu_item(s, menus[mid], name, p, kind)
    for mid, pids in MES_ITEMS.items():
        for pid in pids:
            p = progs[pid]
            add_menu_item(s, menus[mid], p.program_name, p, kinds[pid])

