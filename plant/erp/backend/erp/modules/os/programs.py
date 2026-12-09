"""외주(os) 프로세스 메뉴·프로그램·권한 배정의 표 (ERP 03 2절·8.1절). 구매 쪽 표는 `modules/pu/programs.py`.

[PJT외주] 외주계약의 화면 7개는 모두 2차다. 프로그램ID는 `FrmWOS` + 영문 이름([자체]). 종류 `입력(팝업)`은 `팝업`으로 옮긴다.
"""

from __future__ import annotations

PROC_MENUS = [("PUR-006", "[PJT외주] 외주계약", "업무처리")]

# (프로세스 메뉴, 화면, 프로그램ID, 종류, 차수)
PROGRAMS = [
    ("PUR-006", "프로젝트외주계약요청입력", "FrmWOSReq", "입력", 2),
    ("PUR-006", "프로젝트외주계약요청조회", "FrmWOSReqList", "조회", 2),
    ("PUR-006", "프로젝트외주계약입력", "FrmWOSContract", "입력", 2),
    ("PUR-006", "프로젝트외주계약지급내역생성", "FrmWOSPayGen", "팝업", 2),
    ("PUR-006", "프로젝트외주계약확정입력", "FrmWOSConfirm", "처리", 2),
    ("PUR-006", "프로젝트외주지급예정내역조회", "FrmWOSPayPlanList", "조회", 2),
    ("PUR-006", "프로젝트외주정산처리입력", "FrmWOSSettle", "입력", 2),
]

# 8.1절: 구매팀(외주 담당) 읽고쓰기, 회계팀 정산 쓰기, PM 읽기. 그룹 이름은 pu/programs.py의 머리말과 같다.
GROUPS = ["관리자", "인사", "회계", "영업/수출", "구매/수입", "생산", "품질", "프로젝트", "협력사"]
MATRIX = {"PUR-006": ["R", "", "R", "", "RW", "", "", "R", ""]}
EXCEPTS = [("회계", "FrmWOSSettle", True)]

# 결재 연동 문서의 화면: 문서 번호 = 계약번호 + 차수(9.1절)
APPR_PROGRAMS = [("PjtOSContract", "FrmWOSContract", "ctr_seq", "ctr_no", "os_contract")]

PROGRAM_IDS = [p[2] for p in PROGRAMS]
CONFIRM_TARGET = "프로젝트외주계약"
CONFIRM_USER_ID = "100009"  # 구매팀장(노은정): 외주계약확정·확정취소(8.1절)
