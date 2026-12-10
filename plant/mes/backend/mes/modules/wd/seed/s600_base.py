"""04 용접관리의 기준 seed — 코드(3.1절), 환경설정(3.2절), 이음유형(3.3절)·P번호 대응(3.4절), 화면(2절)과 프로세스 메뉴 그림(4.1절),
기능 권한(8.2절), 화면 예외(8.1절), 알림 규칙(7.17절), 예약 작업(4.7절). `wd`와 `ht`(PWHT)의 기준을 함께 넣는다.

- 채번 규칙 둘(`WD_JOINT`·`HT_CHARGE`)은 01 seed(`s130_numbering`)에 이미 있다. 값은 3.5절과 같다.
- 공정별 패널(3.6절 `WD_WELD`·`HT_PWHT`)은 03 seed(`pp/seed/s500_base.py`)가 `pp_panel_map`에 넣는다. 여기서는 넣지 않는다.
- 시연 자료(WPS·PQR·용접사·자격·이음·용접 기록·PWHT 차지 등 7.18절)는 넣지 않는다. 뒤 시연 seed(ORDER 650대) 몫이다.
- 관리 화면의 `module`: 04-14·04-15는 `ht`, 나머지는 `wd`(구현 안내 2절).
- 구현에서 정한 것(설계서가 값을 적지 않은 곳): 알림 규칙의 제목·링크·자리표시자 설명, `sy_func`의 화면 연결(8.2절 표에 화면 칸이 없다),
  구분 `SCR, POP`는 먼저 적힌 `SCR`로 둔다(`sy_func.func_kind`는 한 값이다. 03 seed와 같은 규칙).
"""

from __future__ import annotations

import re
from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdInspItem
from mes.modules.nt.seed.s170_rules import add_nt_rule
from mes.modules.sy.models import SyProcMenuItem
from mes.modules.sy.seed.s100_codes import add_majors
from mes.modules.sy.seed.s110_menus import add_menu_item, add_program, link_serls, proc_menu
from mes.modules.sy.seed.s120_groups import add_func, grant_except, grant_func
from mes.modules.sy.seed.s140_env import add_env
from mes.modules.sy.seed.s160_jobs import add_job
from mes.modules.wd.models import WdJointType, WdJointTypeNde, WdPnoMap

ORDER = 600

DOC = "04"
FOLDER = "[MES] 용접관리"
MAT_FOLDER = "[MES] 자재식별"

# 3.1절 표: (대분류, 이름, [소분류 — 순서대로], 고정, 담당 문서). 소분류 코드 = 대분류 + 표의 순서 3자리
MAJORS = [
    ("4501", "용접프로세스", ["GTAW", "SMAW", "GMAW", "FCAW", "SAW"], False, DOC),
    ("4502", "변수구분", ["필수", "비필수", "추가필수"], True, DOC),
    ("4503", "자격상태", ["유효", "만료임박", "만료", "취소", "자격없음"], True, DOC),
    ("4504", "이음상태", ["미착수", "취부", "용접", "검사대기", "합격", "불합격", "보수"], True, DOC),
    ("4505", "층구분", ["가용접", "루트", "필러", "캡", "이면"], True, DOC),
    ("4506", "연속성출처", ["용접기록", "수동기록", "자격시험"], True, DOC),
    ("4507", "승인상태", ["대기", "승인", "반려"], True, DOC),
    ("4508", "검사시점", ["용접뒤", "PWHT뒤"], True, DOC),
    ("4509", "검사요구상태", ["대기", "합격", "불합격", "보류", "면제"], True, DOC),
    ("4510", "보수상태", ["대기", "보수중", "용접완료", "합격", "불합격", "취소"], True, DOC),
    ("4511", "용접재료형태", ["봉", "피복봉", "솔리드와이어", "플럭스코어드와이어", "플럭스"], False, DOC),
    ("4512", "불출상태", ["사용중", "반납", "한도초과", "폐기"], True, DOC),
    ("4513", "건조동작", ["건조", "보관투입", "꺼냄"], True, DOC),
    ("4514", "차지상태", ["계획", "장입", "가열", "출로", "판정대기", "합격", "불합격", "취소"], True, DOC),
    ("4515", "열처리구분", ["노내전체", "국부"], True, DOC),
    ("4516", "자격사건", ["등록", "시험합격", "시험불합격", "판정변경", "취소", "취소해제", "수동기록승인", "정정"], True, DOC),
    ("4517", "용접사상태", ["사용", "정지"], True, DOC),
    ("4518", "시험구분", ["최초", "재시험", "범위추가"], True, DOC),
    ("4519", "WPQ상태", ["유효", "취소", "불합격"], True, DOC),
    ("4520", "일람표상태", ["작성", "확정"], True, DOC),
    ("4521", "이음사건", ["등록", "변경", "확정", "취부", "용접시작", "용접완료", "검사반영", "보수열림", "보수시작", "보수완료", "PWHT반영",
                      "PWHT해제", "무효", "정정"], True, DOC),
    ("4522", "용접기록상태", ["진행", "완료", "취소"], True, DOC),
    ("4523", "패스상태", ["진행", "완료", "미완", "취소"], True, DOC),
    ("4524", "차지사건", ["계획", "장입", "가열시작", "출로", "차트입력", "판정", "취소", "정정"], True, DOC),
]

# 추가 열(3.1절 4501 `약호`). 값은 소분류 순서대로
EXTRA_COLS = {"4501": [("약호", "text", None, ["GT", "SM", "GM", "FC", "SA"])]}

# 3.2절 표: (키, 환경설정명, 형식, 기본값, 뜻). 노드는 모두 `용접`. 형식 `체크`는 check, `숫자`는 number. 사용 = "1", 해제 = "0"
ENV_NODE = "용접"
ENVS = [
    ("wd.continuity_months", "연속성 기간(개월)", "number", "6",
     "프로세스의 마지막 사용일 + 이 기간이 만료일(7.4절). 기간은 노트 [2차] 요지(B-2-2)라 설정값으로 둔다"),
    ("wd.qual_warn_days", "자격 만료임박 일수", "number", "30", "만료일까지 이 일수 이하면 `만료임박`(개요 4.6절)"),
    ("wd.qual_remind_days", "만료 전 다시 알림 일수", "number", "7", "만료임박 알림을 상태가 바뀐 날과 만료 n일 전에 한 번 더"),
    ("wd.repair_max", "보수 차수 한도", "number", "2", "이 차수를 넘는 보수는 품질책임자 승인 전에 용접하지 못한다(7.11절)"),
    ("wd.fitup_required", "취부 기록 전 용접 막기", "check", "1", "이음에 합격 취부 기록이 없으면 패스를 저장하지 못한다"),
    ("wd.preheat_required", "예열 온도 입력 필수", "check", "1", "가용접·루트 패스(보수는 첫 패스)에서 예열 측정값을 받는다"),
    ("wd.interpass_required", "층간 온도 입력 필수", "check", "1", "필러·캡·이면 패스에서 층간 측정값을 받는다"),
    ("wd.tack_qual_check", "가용접 용접사 자격 검사", "check", "1", "가용접도 패스와 같은 자격·WPS 검사를 한다(B-2-1)"),
    ("wd.done_without_joints", "이음 없는 용접 작업지시의 공정완료 허락", "check", "0",
     "해제면 이음 일람표가 없는 P50 작업지시는 `wo_weld_done`이 거짓(7.12절)"),
    ("wd.manual_log_days", "수동 연속성 기록을 받는 지난 일수", "number", "30", "사용일이 오늘 − n일보다 이르면 넣을 수 없다(7.5절)"),
    ("wd.weldmap_lead_days", "일람표 미확정 경고 앞 일수", "number", "3",
     "배분된 용접 작업지시의 예정 시작까지 n일 이하인데 확정 일람표가 없으면 `WD-WELDMAP-MISSING`(7.8절)"),
    ("wd.cons_exposure_hours", "용접재료 노출 한도 기본값(시간)", "number", "4", "용접재료 기준에 노출 한도가 없고 건조가 필요한 재료일 때"),
    ("wd.cons_return_at_shift_end", "조업 끝 미반납 알림", "check", "1", "조업 종료 + 60분까지 반납되지 않은 불출을 반장에게 알린다"),
    ("wd.wps_rev_block", "유효가 아닌 WPS 개정으로 용접 막기", "check", "1", "이음의 WPS 개정이 `유효`가 아니면 패스를 저장하지 못한다"),
    ("wd.log_years", "용접 기록 보관(년)", "number", "10", "제작 기록의 보존 기간(01 `att.retain_years`)과 같게"),
    ("ht.tc_min", "차지 열전대 최소 수", "number", "2", "이보다 적으면 가열 시작을 막는다"),
    ("ht.judge_wait_hours", "차트 판정 대기 알림(시간)", "number", "24", "출로 뒤 이 시간 안에 판정이 없으면 일일 알림"),
    ("ht.gauge_check", "열처리로·기록계 교정 확인", "check", "1", "05 `gauge_valid`가 거짓이면 장입을 막는다(7.14절)"),
]

# 2절 표: (화면 ID, 화면 이름, 폴더, 종류, 차수, 주소 약칭).
# 종류: 설계서의 `입력·처리`·`조회·처리`·`조회·입력·처리`는 처리가 있으니 01 `1528`의 `처리`, `입력·조회`는 `입력`, `출력`은 `조회`로 둔다(02·03 seed와 같은 규칙).
# 04-18·04-20은 메뉴에 넣지 않는 버튼 화면이지만 권한을 폴더에서 받으므로 `[MES] 용접관리`에 둔다(02-08과 같다).
PROGRAMS = [
    ("04-01", "WPS등록", FOLDER, "처리", 1, "wd"),
    ("04-02", "PQR등록", FOLDER, "처리", 1, "wd"),
    ("04-03", "WPS적용현황", FOLDER, "처리", 1, "wd"),
    ("04-04", "용접사등록", FOLDER, "처리", 1, "wd"),
    ("04-05", "용접사자격현황", FOLDER, "조회", 1, "wd"),
    ("04-06", "연속성기록", FOLDER, "처리", 1, "wd"),
    ("04-07", "용접재료기준등록", FOLDER, "입력", 1, "wd"),
    ("04-08", "용접재료불출반납", MAT_FOLDER, "처리", 1, "wd"),
    ("04-09", "용접재료건조기록", MAT_FOLDER, "입력", 1, "wd"),
    ("04-10", "이음일람표", FOLDER, "처리", 1, "wd"),
    ("04-11", "이음현황조회", FOLDER, "조회", 1, "wd"),
    ("04-12", "용접기록조회", FOLDER, "처리", 1, "wd"),
    ("04-13", "보수현황", FOLDER, "처리", 1, "wd"),
    ("04-14", "PWHT차지", FOLDER, "처리", 1, "ht"),
    ("04-15", "PWHT차지조회", FOLDER, "조회", 1, "ht"),
    ("04-16", "이음유형등록", FOLDER, "설정", 1, "wd"),
    ("04-17", "P번호대응등록", FOLDER, "설정", 1, "wd"),
    ("04-18", "이음일람표출력", FOLDER, "조회", 1, "wd"),
    ("04-19", "용접사별품질집계", FOLDER, "조회", 2, "wd"),
    ("04-20", "이음일람표엑셀업로드", FOLDER, "처리", 2, "wd"),
]
# POP 화면(종류 POP, 폴더 없음, 외부접근 켬 — 01 8.1절 끝). P04-02~P04-06·P04-08은 P04-01 안의 창이다.
POP_PROGRAMS = [
    ("P04-01", "용접 패널 WD_WELD"), ("P04-02", "취부 기록"), ("P04-03", "패스 기록"), ("P04-04", "용접 완료"),
    ("P04-05", "보수 준비"), ("P04-06", "용접재료 불출·반납"), ("P04-07", "PWHT 패널 HT_PWHT"), ("P04-08", "내 자격"),
]

# 4.1절 그림 `[MES] 용접관리`. (표시명, 종류, 화면 ID, x, y, 화살표가 가는 요소들의 표시명). 설계서 그림의 위에서 아래 순서
FIG = [
    # 준비(기준)
    ("04-17 P번호대응등록", "화면", "04-17", 0, 0, ["04-02 PQR등록"]),
    ("04-02 PQR등록", "화면", "04-02", 240, 0, ["04-01 WPS등록"]),
    ("04-01 WPS등록", "화면", "04-01", 480, 0, ["04-03 WPS적용현황"]),
    ("04-03 WPS적용현황", "화면", "04-03", 720, 0, []),
    ("04-16 이음유형등록", "화면", "04-16", 0, 100, ["04-10 이음일람표"]),
    ("04-04 용접사등록", "화면", "04-04", 0, 200, ["04-05 용접사자격현황"]),
    ("04-05 용접사자격현황", "화면", "04-05", 240, 200, []),
    ("WD.QUAL.DAILY 05:10", "연결", None, 480, 200, ["04-05 용접사자격현황"]),
    ("POP 패스 저장(자동) · MES 밖 용접(수동) → 승인", "연결", None, 0, 300, ["04-06 연속성기록"]),
    ("04-06 연속성기록", "화면", "04-06", 240, 300, ["04-05 용접사자격현황"]),
    ("04-07 용접재료기준등록", "화면", "04-07", 0, 400, []),
    # 작업지시 수신 → 일람표 → 용접
    ("작업지시 수신(02)", "연결", None, 0, 500, ["04-10 이음일람표"]),
    ("04-10 이음일람표", "화면", "04-10", 240, 500, ["04-18 이음일람표출력", "P04-01 용접 패널 WD_WELD"]),
    ("04-18 이음일람표출력", "화면", "04-18", 480, 500, []),
    ("P04-01 용접 패널 WD_WELD", "화면", "P04-01", 480, 600, ["P04-02 취부 기록", "04-12 용접기록조회", "이음 상태(검사대기)"]),
    ("P04-02 취부 기록", "화면", "P04-02", 720, 560, ["P04-03 패스 기록"]),
    ("P04-03 패스 기록", "화면", "P04-03", 960, 560, ["P04-04 용접 완료"]),
    ("P04-04 용접 완료", "화면", "P04-04", 1200, 560, []),
    ("04-12 용접기록조회", "화면", "04-12", 720, 660, []),
    ("이음 상태(검사대기)", "연결", None, 720, 740, ["(05) 검사 확정 → joint_set_inspected"]),
    ("(05) 검사 확정 → joint_set_inspected", "연결", None, 960, 740, ["04-11 이음현황조회"]),
    ("04-11 이음현황조회", "화면", "04-11", 1200, 740, []),
    # 불합격 → 보수
    ("(05) 불합격 → 부적합 → ERP 재작업지시(IF-MES-08) → (02) → (05) ncr_rework_linked", "연결", None, 0, 840,
     ["joint_start_repair → 04-13 보수현황(R1)"]),
    ("joint_start_repair → 04-13 보수현황(R1)", "연결", None, 480, 840, ["04-13 보수현황", "P04-05 보수 준비"]),
    ("04-13 보수현황", "화면", "04-13", 720, 840, []),
    ("P04-05 보수 준비", "화면", "P04-05", 720, 920, ["P04-01 용접 패널 WD_WELD(보수 패스) → 검사대기 → (05) 재검사"]),
    ("P04-01 용접 패널 WD_WELD(보수 패스) → 검사대기 → (05) 재검사", "연결", None, 960, 920, []),
    # 열처리
    ("04-14 PWHT차지", "화면", "04-14", 0, 1020, ["P04-07 PWHT 패널 HT_PWHT"]),
    ("P04-07 PWHT 패널 HT_PWHT", "화면", "P04-07", 240, 1020, ["차트 판독·판정(04-14) → 이음 PWHT 반영"]),
    ("차트 판독·판정(04-14) → 이음 PWHT 반영", "연결", None, 480, 1020, ["04-15 PWHT차지조회"]),
    ("04-15 PWHT차지조회", "화면", "04-15", 720, 1020, []),
    # 집계(2차)
    ("04-19 용접사별품질집계", "화면", "04-19", 0, 1120, []),
]

# 4.1절 그림 `[MES] 자재식별`의 용접재료. 03의 그림 옆에 이어 붙인다(03 seed가 이미 놓은 요소는 그대로).
# 03이 놓은 `03-07 자재식별표`에서 04-09로, `용접재료 → 04-08 …` 연결에서 04-08로 화살표를 더한다.
FIG_MAT = [
    ("04-09 용접재료건조기록", "화면", "04-09", 0, 640, ["04-08 용접재료불출반납", "P04-06 용접재료 불출·반납"]),
    ("04-08 용접재료불출반납", "화면", "04-08", 240, 640, ["P04-03 패스 기록(Lot 고르기)"]),
    ("P04-06 용접재료 불출·반납", "화면", "P04-06", 240, 720, ["P04-03 패스 기록(Lot 고르기)"]),
    ("P04-03 패스 기록(Lot 고르기)", "화면", "P04-03", 480, 680, ["반납 · 한도초과 · 폐기"]),
    ("반납 · 한도초과 · 폐기", "연결", None, 720, 680, []),
]
MAT_EXTRA_LINKS = [("03-07 자재식별표", "04-09 용접재료건조기록"),
                   ("용접재료 → 04-08 불출·반납 대장(투입하지 않음)", "04-08 용접재료불출반납")]

# 8.2절: (기능코드, 기능명, 구분, 화면, [부여 그룹], 행 조건). 구분 `SCR, POP`는 먼저 적힌 `SCR`로 둔다(머리말).
# 화면은 설계서가 기능과 화면을 잇지 않아(8.2절 표에 화면 칸이 없다) 5절이 그 기능을 쓰는 화면으로 골랐다.
FUNCS = [
    ("WD.WPS.EDIT", "WPS·PQR 작성·개정·검토 요청", "SCR", "04-01", ["WELDENG"], None),
    ("WD.WPS.APPROVE", "WPS 승인·반려·폐지", "SCR", "04-01", ["QAMGR"], "작성한 사람 아님"),
    ("WD.PQR.CERTIFY", "PQR 인증·폐지", "SCR", "04-02", ["QAMGR"], "넣은 사람 아님"),
    ("WD.WELDER.EDIT", "용접사·스탬프·WPQ 등록, 재시험, 정지", "SCR", "04-04", ["WELDENG"], None),
    ("WD.QUAL.CANCEL", "자격 취소·취소 해제", "SCR", "04-04", ["QAMGR"], None),
    ("WD.LOG.MANUAL", "수동 연속성 기록 넣기", "SCR", "04-06", ["WELDENG", "FOREMAN"], "FOREMAN은 자기 작업반 명단"),
    ("WD.LOG.APPROVE", "수동 연속성 기록 승인·반려, 기록 정정", "SCR", "04-06", ["WELDENG"], "넣은 사람 아님"),
    ("WD.CONS.ISSUE", "용접재료 불출·반납·폐기·한도 연장", "SCR", "04-08", ["FOREMAN", "WELDENG"], "FOREMAN은 자기 작업반"),
    ("WD.CONS.DRY", "건조·보관 투입·꺼냄", "SCR", "04-09", ["FOREMAN", "WORKER", "WELDENG"], None),
    ("WD.JOINT.EDIT", "일람표·이음·이음유형·P번호, WPS 개정 바꾸기, 보수 WPS", "SCR", "04-10", ["WELDENG"], None),
    ("WD.WELDMAP.CONFIRM", "일람표 확정·확정 취소", "SCR", "04-10", ["WELDENG"], None),
    ("WD.FITUP.RECORD", "취부 기록", "POP", "P04-02", ["WORKER", "FOREMAN"], None),
    ("WD.WELD.RECORD", "패스 시작·끝, 용접 완료", "POP", "P04-03", ["WORKER", "FOREMAN"],
     "패스의 용접사는 7.9절의 조건(역할 `용접사`, 자격)"),
    ("WD.WELD.EDIT", "용접 기록 정정·패스 취소(관리 화면)", "SCR", "04-12", ["WELDENG"], None),
    ("WD.WELD.EDIT.POP", "POP의 같은 근무일 정정", "POP", "P04-03", ["FOREMAN", "WORKER"], "WORKER는 자기가 기록한 것만"),
    ("WD.REPAIR.PREP", "보수 준비(결함 제거 확인)", "POP", "P04-05", ["FOREMAN", "INSPECTOR"], "확인한 사람은 제거한 사람과 다름"),
    ("WD.REPAIR.OVER", "보수 한도 초과 승인·반려, 보수 취소", "SCR", "04-13", ["QAMGR"], None),
    ("HT.CHARGE.EDIT", "차지 계획·장입 목록·열전대·차트 판독·취소", "SCR", "04-14", ["WELDENG", "PRODCTL", "FOREMAN"],
     "FOREMAN은 P60 워크센터 작업반"),
    ("HT.CHARGE.JUDGE", "차지 판정", "SCR", "04-14", ["WELDENG", "QAMGR"], "차트 판독을 넣은 사람 아님"),
    ("HT.LOAD", "POP 장입·가열 시작·출로·차트 첨부", "POP", "P04-07", ["FOREMAN", "WORKER"], None),
]

# 8.1절 화면 예외(그룹 예외): (화면 ID, 그룹, 값). 폴더 값은 바꾸지 않는다.
EXCEPTIONS = [
    ("04-06", "FOREMAN", "RW"),
    ("04-12", "FOREMAN", "R"),
    ("04-14", "FOREMAN", "RW"), ("04-14", "PRODCTL", "RW"),
    ("04-08", "WELDENG", "RW"), ("04-09", "WELDENG", "RW"),
    ("04-16", "QAMGR", "R"), ("04-17", "QAMGR", "R"),
]

# 7.17절 표: (규칙코드, 알림 이름, 시점, 중요도, 수신자, 메일 묶음(None = 메일 없음), 화면, POP, 필수, 줄 틀, 링크, 일일 추출 처리)
RULES = [
    ("WD-QUAL-SOON", "용접사 자격 만료임박", "일일", "보통", "용접관리, 그 용접사 주 작업반의 반장과 작업반", "일일 알림 메일", 1, 1, 0,
     "{stamp} {worker_name} {process} 만료 {expire_date} (D-{days})", "#/s/04-05", "wd_ext_qual_soon"),
    ("WD-QUAL-EXPIRED", "용접사 자격 만료", "일일", "높음", "용접관리, 반장, 생산관리, 작업반", "일일 알림 메일", 1, 1, 1,
     "{stamp} {worker_name} {process} 연속성 만료 {expire_date} — 배정·용접 불가", "#/s/04-05", "wd_ext_qual_expired"),
    ("WD-QUAL-CANCELED", "용접사 자격 취소", "즉시", "높음", "용접관리, 반장, 생산관리", "단독", 1, 0, 1,
     "{stamp} {process} 자격 취소: {reason}. 배정 {wo_nos}", "#/s/04-05", None),
    ("WD-WELD-BLOCKED", "POP 용접 기록 막힘(자격·WPS·재료)", "즉시", "높음", "반장, 용접관리", None, 1, 1, 0,
     "{joint_no} {stamp} {block_code}: {message}", "#/s/04-12", None),
    ("WD-LOG-APPROVE", "수동 연속성 기록 승인 요청", "즉시", "보통", "용접관리", None, 1, 0, 0,
     "{stamp} {process} {used_date} 수동 기록 승인 대기", "#/s/04-06", None),
    ("WD-REPAIR-OPEN", "보수 차수 열림", "즉시", "높음", "용접관리, 원작업지시 작업반 반장", None, 1, 1, 0,
     "{joint_no} R{rev} 보수 — {ncr_no}, 재작업지시 {wo_no}", "#/s/04-13", None),
    ("WD-REPAIR-LIMIT", "보수 차수 한도 초과", "즉시", "높음", "품질책임자, 용접관리", "단독", 1, 0, 1,
     "{joint_no} R{rev} 한도({max}) 초과 — 승인 필요", "#/s/04-13", None),
    ("WD-WPS-REV", "WPS 새 개정 시행", "즉시", "보통", "용접관리, 옛 개정 이음의 작업반", None, 1, 1, 0,
     "{wps_no} Rev.{rev} 시행 — 옛 개정 미착수 이음 {n}개", "#/s/04-03", None),
    ("WD-CONS-OVER", "용접재료 노출 한도 초과", "즉시", "보통", "작업반, 반장", None, 1, 1, 0,
     "{stamp} {aws_class} {tag_no} 노출 한도 {limit_at} 지남 — 반납·재건조", "#/s/04-08", None),
    ("WD-CONS-UNRETURNED", "용접재료 미반납", "일일", "보통", "반장", "일일 알림 메일", 1, 0, 0,
     "{crew} 미반납 불출 {n}건", "#/s/04-08", "wd_ext_cons_unreturned"),
    ("WD-WELDMAP-MISSING", "일람표 없는 용접 작업지시", "일일", "보통", "용접관리, 생산관리", "일일 알림 메일", 1, 0, 0,
     "{wo_no} 예정 시작 {plan_start} — 이음 일람표 미확정", "#/s/04-10", "wd_ext_weldmap_missing"),
    ("HT-CHARGE-JUDGE", "PWHT 차트 판정 대기", "즉시", "보통", "용접관리, 품질책임자", None, 1, 0, 0,
     "{charge_no} 차트 판독 입력 — 판정 대기", "#/s/04-14", None),
    ("HT-JUDGE-WAIT", "PWHT 판정 오래 대기", "일일", "보통", "용접관리, 품질책임자", "일일 알림 메일", 1, 0, 0,
     "{charge_no} 판정대기 {hours}시간", "#/s/04-14", "ht_ext_judge_wait"),
    ("HT-CHARGE-FAIL", "PWHT 차지 불합격", "즉시", "높음", "품질책임자, 생산관리, 용접관리", "단독", 1, 0, 1,
     "{charge_no} 불합격: {auto_detail}", "#/s/04-14", None),
    ("HT-GAUGE-INVALID", "교정 만료 계측기로 장입 시도", "즉시", "높음", "품질책임자, 용접관리, 작업반", None, 1, 1, 0,
     "{charge_no} {gauge_no} 교정 만료 — 장입 불가", "#/s/04-14", None),
]

# 자리표시자 뜻(`param_desc`용. 설계서는 줄 틀 안의 이름만 적었다 — 구현이 정했다)
PARAM_MEANING = {
    "stamp": "용접사 스탬프", "worker_name": "용접사 성명", "process": "용접 프로세스", "expire_date": "만료일", "days": "남은 일수",
    "reason": "사유", "wo_nos": "배정된 작업지시번호들", "joint_no": "이음번호", "block_code": "막힘 코드", "message": "막힌 이유",
    "used_date": "사용일", "rev": "보수 차수·WPS 개정", "ncr_no": "부적합번호", "wo_no": "작업지시번호", "max": "보수 차수 한도",
    "wps_no": "WPS 번호", "n": "개수", "aws_class": "용접재료 분류", "tag_no": "식별표 번호", "limit_at": "노출 한도 시각",
    "crew": "작업반", "plan_start": "예정 시작일", "charge_no": "PWHT 차지번호", "hours": "대기 시간", "auto_detail": "자동 판정 내용",
    "gauge_no": "계측기 번호",
}

# 3.3절 표: (약호, 이음유형, 용접 형태, [(검사항목 코드, 범위 %, 시점)]). md_insp_item의 `insp_item_cd`로 찾는다
JOINT_TYPES = [
    ("CW", "원주 용접부", "맞대기(튜브 원주)", [("RT", 100, "용접뒤")]),
    ("TH", "튜브-헤더 연결(set-on)", "부분용입·필릿", [("PT", 10, "용접뒤")]),
    ("EP", "헤더 엔드플레이트", "맞대기", [("UT", 100, "용접뒤")]),
    ("NZ", "노즐(벤트·드레인)", "부분용입", [("PT", 100, "용접뒤")]),
    ("FL", "플랜지-헤더 맞대기", "맞대기", [("RT", 100, "용접뒤")]),
    ("LS", "쉘 길이 이음", "맞대기", [("RT", 100, "용접뒤"), ("UT", 100, "PWHT뒤")]),
    ("CS", "쉘 원주 이음", "맞대기", [("RT", 100, "용접뒤")]),
    ("NS", "노즐-쉘", "완전용입", [("UT", 100, "용접뒤"), ("MT", 100, "PWHT뒤")]),
    ("AT", "부착물", "필릿", [("MT", 10, "용접뒤")]),
]

# 3.4절 표: (재질, 규격, P번호, 그룹번호, 쓰는 견본)
PNO_MAP = [
    ("SA-210 Gr.A1", "보일러 튜브(탄소강)", "1", "1", "증발기 코일 튜브(RM-TB-210A1-3832, 03 7.22절)"),
    ("SA-213 T22", "보일러 튜브(2.25Cr-1Mo)", "5A", "1", "과열기 코일 튜브(RM-TB-213T22-3840, 03 7.22절)"),
    ("SA-106 Gr.C", "탄소강관", "1", "2", "헤더 파이프(0005)"),
    ("SA-516 Gr.70", "탄소강판", "1", "2", "엔드플레이트, 드럼 쉘"),
    ("SA-105", "탄소강 단조", "1", "2", "플랜지, 노즐"),
]


def _seed_menu(s) -> None:
    for pid, name, folder, kind, phase, module in PROGRAMS:
        add_program(s, pid, name, folder, kind, phase, module=module, owner_doc=DOC)
    for pid, name in POP_PROGRAMS:
        add_program(s, pid, name, None, "POP", 1, owner_doc=DOC)  # ext_access 기본 참
    for menu, fig in ((FOLDER, FIG), (MAT_FOLDER, FIG_MAT)):
        for disp, kind, pid, x, y, _links in fig:  # 요소를 먼저 다 넣고
            add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, x=x, y=y)
        for disp, kind, pid, x, y, links in fig:  # 화살표를 잇는다
            if links:
                add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, x=x, y=y, links=links)
    # 03이 놓은 `[MES] 자재식별` 요소에서 04의 요소로 화살표를 더한다(이미 있는 화살표는 지키고 한 번만 더한다). 03 seed가 없으면 건너뛴다
    m = proc_menu(s, MAT_FOLDER)

    def item(name):
        return s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq,
                                                      SyProcMenuItem.disp_name == name)).first()

    for src_name, dst_name in MAT_EXTRA_LINKS:
        src, dst = item(src_name), item(dst_name)
        if src is not None and dst is not None and dst.serl not in link_serls(src.link_to_serl):
            add_menu_item(s, MAT_FOLDER, src.disp_name, program_id=src.program_seq and _pid(s, src.program_seq),
                          elem_kind=src.elem_kind, x=src.pos_x, y=src.pos_y, links=[*link_serls(src.link_to_serl), dst.serl])


def _pid(s, program_seq: int) -> str:
    from mes.modules.sy.models import SyProgram

    return s.get(SyProgram, program_seq).program_id


def _seed_auth(s) -> None:
    for cd, name, kind, pid, groups, remark in FUNCS:
        add_func(s, cd, name, kind, DOC, program_id=pid, remark=remark)
        for g in groups:
            grant_func(s, g, cd)
    for pid, group_cd, level in EXCEPTIONS:
        grant_except(s, pid, level, group_cd=group_cd)


def _seed_rules(s) -> None:
    for i, (cd, name, timing, imp, who, mail_group, screen, pop, mand, line, link, extractor) in enumerate(RULES, start=1):
        names = re.findall(r"\{(\w+)\}", line)
        param_desc = ", ".join(f"{{{n}}} {PARAM_MEANING[n]}" for n in dict.fromkeys(names))
        add_nt_rule(s, cd, name, DOC, timing=timing, importance=imp, mail_group=mail_group or "단독", mail_yn=mail_group is not None,
                    screen_yn=bool(screen), pop_yn=bool(pop), mandatory_yn=bool(mand), recipient_desc=who, extractor=extractor,
                    title_tpl=f"[MES] {name}" if mail_group == "단독" else "", line_tpl=line, link_tpl=link,
                    param_desc=param_desc, sort_no=600 + i * 10)


def _seed_joint_types(s) -> None:
    insp = {i.insp_item_cd: i.insp_item_seq for i in s.scalars(select(MdInspItem))}
    for n, (abbr, name, form, ndes) in enumerate(JOINT_TYPES, start=1):
        jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == abbr)).first()
        if jt is not None:  # 사람이 04-16에서 고친 값은 지킨다
            continue
        jt = WdJointType(jt_abbr=abbr, jt_name=name, weld_form=form, sort_no=n * 10, use_yn=True, remark="")
        s.add(jt)
        s.flush()
        for k, (insp_cd, pct, stage) in enumerate(ndes, start=1):
            if insp_cd not in insp:  # 기준정보 견본(01 220 seed)이 없는 환경
                continue
            s.add(WdJointTypeNde(jt_seq=jt.jt_seq, sort_no=k, insp_item_seq=insp[insp_cd], extent_pct=pct,
                                 stage=code("4508", stage, session=s)))
    s.flush()


def _seed_pno_map(s) -> None:
    for material, spec, p_no, group_no, sample in PNO_MAP:
        row = s.scalars(select(WdPnoMap).where(WdPnoMap.material == material)).first()
        if row is None:
            s.add(WdPnoMap(material=material, spec_text=spec, p_no=p_no, group_no=group_no, use_yn=True, remark=sample))
    s.flush()


def run(s):
    add_majors(s, MAJORS, extra_cols=EXTRA_COLS)
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, ENV_NODE, key, name, vt, val, description=desc, owner_doc=DOC, sort_order=300 + i)
    _seed_menu(s)
    _seed_auth(s)
    _seed_rules(s)
    _seed_joint_types(s)
    _seed_pno_map(s)
    # 4.7절: 용접사 자격 판정(아침 배치 2번 자리, 선행 SY.MD.CHECK)과 용접 현장 감시(간격 10분).
    # `NT.DAILY`의 선행에는 01 seed가 이미 `WD.QUAL.DAILY`를 넣어 두었다. 02 `WO.DAILY`의 선행에 `WD.QUAL.DAILY`는 02 seed가 넣는다.
    add_job(s, "용접사 자격 판정", "WD.QUAL.DAILY", "매일", run_time=time(5, 10), prereq=["SY.MD.CHECK"], owner_doc=DOC)
    add_job(s, "용접 현장 감시", "WD.WATCH", "간격", interval_min=10, owner_doc=DOC)
