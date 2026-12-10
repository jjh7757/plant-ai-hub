"""구매(pu) 프로세스 메뉴·프로그램·권한 배정의 표 (ERP 03 2절·8.1절). seed와 테스트가 같이 읽는다.

프로세스 메뉴 ID와 프로그램ID는 설계서에 없어 여기서 정했다([자체]). 프로세스 메뉴는 `PUR-001`~`PUR-006`이고 `PUR-006`
[PJT외주] 외주계약은 외주 모듈(`modules/os/programs.py`)이 가진다. 프로그램ID는 `FrmW` + 약칭(`PU`·`OS`, 주소 약칭이 된다) + 영문 이름이다.
설계서의 화면 종류 `등록`은 01의 화면종류(1014) `입력`으로, `입력(팝업)`은 `팝업`으로 옮긴다.
"""

from __future__ import annotations

# (ID, 이름, 묶음)
PROC_MENUS = [
    ("PUR-001", "[구매] 기본정보", "기본정보"),
    ("PUR-002", "[구매] 구매(요청·품의·발주)", "업무처리"),
    ("PUR-003", "[구매] 입고(납품 및 입고)", "업무처리"),
    ("PUR-004", "[PJT구매] 구매발주계획", "업무처리"),
    ("PUR-005", "[PJT구매] 구매입고", "업무처리"),
]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수)
PROGRAMS = [
    ("PUR-001", "구매단가등록", "FrmWPUPrice", "입력", 1),
    ("PUR-001", "구매환경설정", "FrmWPUEnv", "입력", 1),
    ("PUR-002", "구매요청입력", "FrmWPUReq", "입력", 2),
    ("PUR-002", "구매요청품목조회", "FrmWPUReqList", "조회", 2),
    ("PUR-002", "구매품의입력", "FrmWPUAppro", "입력", 2),
    ("PUR-002", "구매품의품목조회", "FrmWPUApproList", "조회", 2),
    ("PUR-002", "구매발주입력", "FrmWPUPo", "입력", 2),
    ("PUR-002", "구매발주품목조회", "FrmWPUPoList", "조회", 2),
    ("PUR-003", "구매납품입력", "FrmWPUDelv", "입력", 2),
    ("PUR-003", "구매납품품목조회", "FrmWPUDelvList", "조회", 2),
    ("PUR-003", "구매입고입력", "FrmWPUIn", "입력", 2),
    ("PUR-003", "구매외주입고정산처리", "FrmWPUSettle", "처리", 2),
    ("PUR-004", "프로젝트구매요청입력", "FrmWPUPjtReq", "입력", 1),
    ("PUR-004", "프로젝트구매요청품목조회", "FrmWPUPjtReqList", "조회", 1),
    ("PUR-004", "프로젝트구매품의입력", "FrmWPUPjtAppro", "입력", 1),
    ("PUR-004", "프로젝트구매품의품목조회", "FrmWPUPjtApproList", "조회", 1),
    ("PUR-004", "프로젝트구매발주입력", "FrmWPUPjtPo", "입력", 1),
    ("PUR-004", "프로젝트자재구매진행조회", "FrmWPUPjtProgress", "조회", 1),
    ("PUR-005", "프로젝트구매발주품목조회", "FrmWPUPjtPoList", "조회", 1),
    ("PUR-005", "프로젝트구매납기정보등록", "FrmWPUPjtDue", "입력", 1),
    ("PUR-005", "프로젝트구매납품입력", "FrmWPUPjtDelv", "입력", 1),
    ("PUR-005", "프로젝트구매납품품목조회", "FrmWPUPjtDelvList", "조회", 1),
    ("PUR-005", "프로젝트구매입고입력", "FrmWPUPjtIn", "입력", 1),
    ("PUR-005", "프로젝트구매입고품목조회", "FrmWPUPjtInList", "조회", 2),
    ("PUR-005", "프로젝트구매입고정산처리", "FrmWPUPjtSettle", "처리", 1),
]

# 프로세스 메뉴별 그룹 권한 (8.1절). RW = 읽고쓰기·읽기·엑셀·출력, R = 읽기·엑셀.
# 설계서의 사용자그룹 이름 → 01의 그룹: 구매팀·자재팀 = `구매/수입`(04가 자재 = 구매/수입으로 맞췄다), 회계팀 = `회계`,
# 설계·사업관리(PM) = `프로젝트`. "그 밖: 읽기"는 인사와 협력사를 뺀 업무 그룹과 관리자에게 준다.
GROUPS = ["관리자", "인사", "회계", "영업/수출", "구매/수입", "생산", "품질", "프로젝트", "협력사"]
MATRIX = {
    "PUR-001": ["R", "", "R", "R", "RW", "R", "R", "R", ""],
    "PUR-002": ["R", "R", "R", "R", "RW", "R", "R", "R", ""],
    "PUR-003": ["R", "", "R", "", "RW", "R", "R", "R", ""],
    "PUR-004": ["R", "", "R", "", "RW", "R", "", "R", ""],
    "PUR-005": ["R", "", "R", "", "RW", "R", "R", "R", ""],
}

# 프로그램 단위 예외권한: (그룹, 프로그램ID, 읽고쓰기). 읽기·엑셀·출력은 늘 켠다.
EXCEPTS = [
    ("구매/수입", "FrmWPUEnv", False),  # 환경설정은 구매팀장만 쓴다 — 사용자 예외(`ENV_WRITER_USER_ID`)로 따로 연다
    ("인사", "FrmWPUReq", True),  # 요청 부서는 요청입력만 쓴다
    ("회계", "FrmWPUReq", True),
    ("영업/수출", "FrmWPUReq", True),
    ("생산", "FrmWPUReq", True),
    ("품질", "FrmWPUReq", True),
    ("프로젝트", "FrmWPUReq", True),
    ("회계", "FrmWPUSettle", True),  # 회계팀은 정산만 쓴다
    ("프로젝트", "FrmWPUPjtReq", True),  # 설계·PM은 요청입력 쓰기와 진행조회 읽기
    ("회계", "FrmWPUPjtSettle", True),
    ("구매/수입", "FrmWPUPjtSettle", False),  # 입고정산처리의 쓰기는 회계팀만(8.1절). 구매/수입은 읽기
]
ENV_WRITER_USER_ID = "100009"  # 구매팀장(노은정). 사용자ID = 사원번호(01 3.1절 견본)

# 결재 연동 문서의 화면 (전자결재문서설정 상세) — (결재문서번호, 프로그램ID, 순번 칸, 번호 칸, 머리 테이블)
APPR_PROGRAMS = [
    ("ApprovalReqPMS", "FrmWPUPjtAppro", "appro_seq", "appro_no", "pu_appro"),
    ("ApprovalReq", "FrmWPUAppro", "appro_seq", "appro_no", "pu_appro"),
]

PROGRAM_IDS = [p[2] for p in PROGRAMS]
PHASE1_IDS = [p[2] for p in PROGRAMS if p[4] == 1]
