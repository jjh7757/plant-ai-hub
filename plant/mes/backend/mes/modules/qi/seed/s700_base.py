"""05 검사와 부적합의 기준 seed — 코드(3.1절)와 계측기 기본주기(3.4절), 환경설정(3.2절), 화면(2절)과 프로세스 메뉴 그림(4.1절),
기능 권한(8.2절), 화면 예외(8.1절), 알림 규칙(7.19절), ITP 템플릿(3.3절), 예약 작업(4.5절).

- 채번 규칙(`QI_INSP`·`NC_NCR`·`QI_ITP`·`QI_REQ`)은 01 seed(`s130_numbering`)에 이미 있고 값이 3.6절과 같다. 다시 넣지 않는다.
- 공정별 패널(`QI_POINT`·`QI_NDE`·`QI_HYDRO`, 3.5절)은 03 seed(`pp/seed/s500_base.py`의 `PANELS`)가 `pp_panel_map`에 이미 넣었다.
- ERP에서 받는 코드 6031~6036은 01 seed(`ERP_MAJORS`)에 있다. 다시 넣지 않는다.
- 시연 자료(검사원 자격, 외부 입회자, 계측기, 생산계획 ITP, 검사·부적합 기록 등 7.20절의 견본)는 넣지 않는다. 시연 seed가 따로 넣는다.
- 관리 화면의 `module`(주소 약칭): 부적합 05-10~05-12는 `nc`, 계측기 05-13~05-15는 `cl`, 나머지는 `qi`(9.3절 주소 표).
"""

from __future__ import annotations

import re
from datetime import time

from sqlalchemy import select

from mes.modules.md.models import MdInspItem
from mes.modules.nt.seed.s170_rules import add_nt_rule
from mes.modules.qi.models import QiItpTpl, QiItpTplAct
from mes.modules.sy.seed.s100_codes import add_majors
from mes.modules.sy.seed.s110_menus import add_menu_item, add_program
from mes.modules.sy.seed.s120_groups import add_func, grant_except, grant_func
from mes.modules.sy.seed.s140_env import add_env
from mes.modules.sy.seed.s160_jobs import add_job
from plant_common.codes import code

ORDER = 700

DOC = "05"
FOLDER = "[MES] 현장검사"

# 3.1절 표: (대분류, 이름, [소분류], 고정, 담당 문서). 소분류 코드 = 대분류 + 표의 순서 3자리.
# ERP에서 받는 코드(6031~6036)와 01 `md_insp_item` 같은 기준은 01 seed가 넣었다.
MAJORS = [
    ("5501", "ITP상태", ["작성", "검토", "공인검사원검토", "발주처승인대기", "확정", "개정중", "폐지"], True, DOC),
    ("5502", "포인트구분", ["H", "W", "SW", "R", "A"], True, DOC),
    ("5503", "활동종류", ["서류검토", "자재확인", "공정검사", "비파괴검사", "열처리확인", "수압시험", "최종검사", "보수(발생 시)"], True, DOC),
    ("5504", "막는대상", ["없음", "이 공정 시작", "다음 공정 시작", "이음 단위"], True, DOC),
    ("5505", "포인트진행", ["미도래", "요청", "통지", "입회확정", "완료", "포기", "면제"], True, DOC),
    ("5506", "검사요청상태", ["요청", "접수", "통지중", "검사중", "완료", "반려", "취소"], True, DOC),
    ("5507", "통지방법", ["메일", "전화", "서면", "방문"], False, DOC),
    ("5508", "입회결과", ["대기", "입회", "서류확인", "포기(기한경과)", "면제(서면)", "불참"], True, DOC),
    ("5509", "검사기록상태", ["작성", "확정", "정정중", "취소"], True, DOC),
    ("5510", "검사시점", ["초물", "중물", "종물", "해당없음"], True, DOC),
    ("5511", "검사방식", ["자주", "순회", "검사원", "입회확인"], True, DOC),
    ("5512", "검사형태", ["공정검사", "비파괴검사", "수압시험", "서류검토"], True, DOC),
    ("5513", "기록매체", ["필름", "디지털(CR·DR)", "전자기록(UT)", "사진", "종이"], False, DOC),
    ("5514", "판독결과", ["미판독", "합격", "불합격", "보류", "면제"], True, DOC),
    ("5515", "부적합세부진행", ["초안", "결정대기", "동의대기", "승인대기", "재작업지시대기", "보수대기", "보수중", "폐기처리대기", "재검사대기",
                          "종결대기", "종결"], True, DOC),
    ("5516", "부적합대상구분", ["이음", "피스", "식별표", "생산Lot", "품목", "PWHT차지"], True, DOC),
    ("5517", "발견경로", ["검사", "공정중", "자재대조", "공인검사원지적", "발주처지적", "기타"], False, DOC),
    ("5518", "동의구분", ["공인검사원회부", "발주처특채승인", "발주처보수동의"], True, DOC),
    ("5519", "동의결과", ["대기", "동의", "조건부동의", "거부"], True, DOC),
    ("5520", "종결구분", ["처리완료", "부적합아님"], True, DOC),
    ("5521", "부적합사건", ["초안", "발행", "수정", "결정", "회부", "동의", "거부", "승인", "재작업지시연결", "보수시작", "재검사요청", "재검사", "종결",
                      "재개"], True, DOC),
    ("5522", "검사사건", ["작성", "확정", "정정시작", "정정확정", "취소", "입회연결", "판독", "촬영"], True, DOC),
    ("5523", "자격레벨", ["Level I", "Level II", "Level III"], True, DOC),
    ("5524", "검사원자격상태", ["유효", "만료임박", "만료", "정지"], True, DOC),
    ("5525", "계측기종류", ["압력계", "열전대", "온도기록계", "열처리로", "국부열처리제어기", "방사선장비", "초음파탐상기", "농도계", "측정공구", "온도계"],
     False, DOC),
    ("5526", "계측기상태", ["사용", "교정중", "사용중지", "폐기"], True, DOC),
    ("5527", "교정판정", ["합격", "조정후합격", "불합격"], True, DOC),
    ("5528", "교정유효상태", ["유효", "만료임박", "만료", "미교정"], True, DOC),
    ("5529", "교정기관구분", ["사내", "외부"], True, DOC),
    ("5530", "영향조사상태", ["조사중", "영향없음", "부적합발행", "재검사"], True, DOC),
    ("5531", "서명칸", ["작업자", "검사원", "공인검사원", "발주처", "품질책임자"], True, DOC),
    ("5532", "선판독상태", ["대기", "흔적있음", "흔적없음", "확인불가", "실패", "꺼짐"], True, DOC),
    ("5533", "선판독엇갈림", ["놓침", "흔적합격"], True, DOC),
]

# 추가 열: `5502`의 `ERP입회구분`(3.1절 표), `5525`의 `기본주기(개월)`(3.4절 표). 값은 소분류 순서대로.
# `ERP입회구분`의 `없음`은 ERP `6033`(H·W·SW·R)에 없는 값이라 코드 참조 없이 글로 둔다.
EXTRA_COLS = {
    "5502": [("ERP입회구분", "text", None, ["H", "W", "SW", "R", "없음"])],
    "5525": [("기본주기(개월)", "number", None, ["6", "12", "12", "12", "12", "12", "12", "12", "12", "12"])],
}

# 3.2절 표: (키, 환경설정명, 형식, 기본값, 뜻). 노드는 모두 `현장검사`. 형식 `글`은 `text`, `숫자`는 `number`, `체크`는 `check`.
# `qi.reader_level_min`의 기본값은 코드 `5523 Level II`(run에서 코드값으로 바꾼다).
# `qi.gauge_range_min_pct`·`qi.gauge_range_max_pct`는 설계서가 한 줄(기본값 25, 67)에 적었으나 환경설정은 키 하나에 값 하나라 둘로 나눴다.
ENV_NODE = "현장검사"
ENVS = [
    ("qi.notice_lead_h", "H 포인트 통지 기한(시간 전)", "number", "48", "입회 희망 시각보다 이 시간 앞서 외부 주체에 통지해야 한다(7.3절)"),
    ("qi.notice_lead_w", "W·SW 포인트 통지 기한(시간 전)", "number", "24", "입회 희망 시각보다 이 시간 앞서 외부 주체에 통지해야 한다(7.3절)"),
    ("qi.w_wait_h", "W 포인트 대기 시간(시간)", "number", "24",
     "통지한 입회 시각 + 이 시간이 지나도 입회가 없으면 입회 없이 진행할 수 있다(포기 기록)"),
    ("qi.reader_level_min", "판독·판정 최소 자격 레벨", "code", "Level II", "코드 5523. 7.8절"),
    ("qi.eye_exam_months", "근거리 시력 검사 주기(개월)", "number", "12", "B-3-2 \"매년 근거리 시력 검사\""),
    ("qi.cert_warn_days", "검사원 자격·시력 검사 만료임박 일수", "number", "30", ""),
    ("qi.self_check_stages", "공정완료 전 필요한 자주검사 시점", "text", "종물", "`초물,종물`로 바꾸면 초물도 필수"),
    ("qi.nde_media_required", "판독 확정 전 영상·필름 기록 필수", "check", "1",
     "RT·UT는 이음마다 필름·영상 번호와 첨부(디지털이면)가 있어야 확정"),
    ("qi.hydro_factor_default", "수압 시험 압력 계수 기본값", "number", "1.5",
     "ITP 활동의 합격 기준에 계수가 없을 때. 보일러(Section I) 압력부의 견본 값. 압력용기(Section VIII)의 계수는 ITP에서 따로 넣는다"),
    ("qi.gauge_range_min_pct", "압력계 최대 눈금 대비 시험 압력 비율 하한(%)", "number", "25", "이 범위 밖이면 경고(압력계 눈금 범위 확인)"),
    ("qi.gauge_range_max_pct", "압력계 최대 눈금 대비 시험 압력 비율 상한(%)", "number", "67", "이 범위 밖이면 경고(압력계 눈금 범위 확인)"),
    ("qi.hydro_gauge_count", "수압 시험에 쓸 압력계 최소 수", "number", "2", ""),
    ("qi.correct_days", "확정한 검사를 검사자가 정정할 수 있는 일수", "number", "7", "넘으면 품질책임자 승인"),
    ("qi.log_years", "검사·부적합·교정 기록 보관(년)", "number", "10", "01 `att.retain_years`와 같게"),
    ("nc.ai_consent_kinds", "공인검사원 회부가 필요한 처리유형", "text", "보수,특채", "압력 유지부의 보수·특채(B-2-5, B-3-5)"),
    ("nc.owner_approval_kinds", "발주처 승인이 필요한 처리유형", "text", "특채", "보수 전 고객 동의가 필요한 경우는 프로젝트마다 ITP에 적는다"),
    ("nc.decide_due_days", "처리유형 결정 기한(일)", "number", "2", "넘으면 일일 알림"),
    ("nc.aged_days", "오래된 미결 부적합(일)", "number", "14", "PMS 이슈 조치희망일(발행일 + 14일)과 같게"),
    ("nc.retest_auto_request", "보수 용접 완료 때 재검사 요청 자동 생성", "check", "1", "7.14절"),
    ("cl.warn_days", "교정 만료임박 일수", "number", "30", ""),
    ("cl.block_expired", "만료 계측기 사용 막기", "check", "1", "끄면 `gauge_valid`가 거짓을 돌려도 경고만(시험 운영용)"),
    ("qi.ai_rt_enabled", "RT 영상 AI 선판독 사용", "check", "0", "AI 09. 켜면 RT 촬영 기록을 저장할 때 영상마다 판독 요청(IF-AI-26)을 쌓고 이음 판독 화면에 선판독을 보인다. 기본 끔"),
    ("qi.ai_sample_pct", "AI 흔적없음 무작위 자세히 판독(%)", "number", "10", "AI 09 5.3절. 흔적없음 영상 중 이 비율을 MES가 뽑아 확대 보기를 열어야 판독을 저장하게 한다(뽑힌 것은 미리 알리지 않는다)"),
]

# 2절 표: (화면 ID, 화면 이름, 폴더, 종류, 차수, 주소 약칭).
# 종류: 설계서는 `입력·처리`·`조회·처리·출력`처럼 둘 이상을 쓰지만 01 `1528 화면종류`는 입력·조회·처리·설정·POP뿐이다.
# 02·03 seed와 같은 규칙으로 처리가 들어 있으면 `처리`, `출력`은 `조회`로 둔다(05-12·05-17: 버튼으로 여는 출력 양식이지만
# 권한을 폴더(현장검사)의 `출력` 권한에서 받으므로 폴더에 둔다). 05-20은 외부 주소로 열리는 2차 화면이라 폴더가 없다.
PROGRAMS = [
    ("05-01", "ITP템플릿등록", FOLDER, "처리", 1, "qi"),
    ("05-02", "ITP관리", FOLDER, "처리", 1, "qi"),
    ("05-03", "공정이동표", FOLDER, "처리", 1, "qi"),
    ("05-04", "검사요청현황", FOLDER, "처리", 1, "qi"),
    ("05-05", "입회기록", FOLDER, "처리", 1, "qi"),
    ("05-06", "공정검사입력", FOLDER, "처리", 1, "qi"),
    ("05-07", "비파괴검사결과", FOLDER, "처리", 1, "qi"),
    ("05-08", "수압시험기록", FOLDER, "처리", 1, "qi"),
    ("05-09", "검사결과조회", FOLDER, "조회", 1, "qi"),
    ("05-10", "부적합관리", FOLDER, "처리", 1, "nc"),
    ("05-11", "부적합조회", FOLDER, "조회", 1, "nc"),
    ("05-12", "부적합보고서", FOLDER, "조회", 1, "nc"),
    ("05-13", "계측기등록", FOLDER, "입력", 1, "cl"),
    ("05-14", "교정기록", FOLDER, "처리", 1, "cl"),
    ("05-15", "계측기교정현황", FOLDER, "처리", 1, "cl"),
    ("05-16", "검사원자격등록", FOLDER, "처리", 1, "qi"),
    ("05-17", "검사성적서", FOLDER, "조회", 1, "qi"),
    ("05-18", "외부입회자등록", FOLDER, "설정", 1, "qi"),
    ("05-19", "검사·부적합집계", FOLDER, "조회", 2, "qi"),
    ("05-20", "외부입회자서명", None, "입력", 2, "qi"),
]
# POP 화면(종류 POP, 폴더 없음, 외부접근 켬 — 01 8.1절 끝). P05-02·03·05·07·08은 패널 안에서 여는 창이다.
POP_PROGRAMS = [
    ("P05-01", "품질검사 패널 QI_POINT"), ("P05-02", "검사 요청"), ("P05-03", "자주·순회검사 입력"),
    ("P05-04", "비파괴검사 패널 QI_NDE"), ("P05-05", "이음 판독"), ("P05-06", "수압시험 패널 QI_HYDRO"),
    ("P05-07", "부적합 발행 (ncr_create)"), ("P05-08", "입회 기록"),
]

# 4.1절 그림 `[MES] 현장검사`. (표시명, 종류, 화면 ID, x, y, 화살표가 가는 요소들의 표시명)
# 그림의 글자 모양(준비 → 현장 → 불합격 → 교정)을 위에서 아래 줄로 옮겼다. 05-19·05-20(2차)은 그림에 없다.
FIG = [
    # 준비
    ("05-01 ITP템플릿등록", "화면", "05-01", 0, 0, ["05-02 ITP관리"]),
    ("작업지시 수신(02)", "연결", None, 0, 80, ["05-02 ITP관리"]),
    ("05-02 ITP관리", "화면", "05-02", 240, 40, ["05-03 공정이동표"]),
    ("05-03 공정이동표", "화면", "05-03", 480, 40, []),
    ("05-16 검사원자격등록", "화면", "05-16", 0, 160, []),
    ("05-18 외부입회자등록", "화면", "05-18", 0, 220, []),
    ("05-13 계측기등록", "화면", "05-13", 0, 280, ["05-14 교정기록"]),
    ("05-14 교정기록", "화면", "05-14", 240, 280, []),
    ("CL.CALIB.DAILY 05:10", "연결", None, 480, 280, ["05-14 교정기록"]),
    # 현장
    ("P05-01 품질검사 패널 QI_POINT", "화면", "P05-01", 0, 400, ["P05-02 검사 요청", "P05-03 자주·순회검사 입력"]),
    ("P05-02 검사 요청", "화면", "P05-02", 240, 360, ["05-04 검사요청현황"]),
    ("05-04 검사요청현황", "화면", "05-04", 480, 360, ["통지 기록(H·W·SW)"]),
    ("통지 기록(H·W·SW)", "연결", None, 720, 360, ["05-05 입회기록", "P05-08 입회 기록"]),
    ("05-05 입회기록", "화면", "05-05", 960, 340, []),
    ("P05-08 입회 기록", "화면", "P05-08", 960, 400, []),
    ("P05-03 자주·순회검사 입력", "화면", "P05-03", 240, 440, ["검사 확정"]),
    ("P05-04 비파괴검사 패널 QI_NDE", "화면", "P05-04", 0, 520, ["P05-05 이음 판독"]),
    ("P05-05 이음 판독", "화면", "P05-05", 240, 520, ["검사 확정"]),
    ("P05-06 수압시험 패널 QI_HYDRO", "화면", "P05-06", 0, 600, ["압력계 확인(cl gauge_valid)"]),
    ("압력계 확인(cl gauge_valid)", "판단", None, 240, 600, ["검사 확정"]),
    ("05-06 공정검사입력", "화면", "05-06", 0, 680, ["검사 확정"]),
    ("05-07 비파괴검사결과", "화면", "05-07", 0, 740, ["검사 확정"]),
    ("05-08 수압시험기록", "화면", "05-08", 0, 800, ["검사 확정"]),
    ("검사 확정", "판단", None, 480, 600, ["joint_set_inspected(04)", "P05-07 부적합 발행", "05-10 부적합관리"]),
    ("joint_set_inspected(04)", "연결", None, 720, 560, ["IF-MES-07 → ERP 검사결과"]),
    ("IF-MES-07 → ERP 검사결과", "연결", None, 960, 560, ["05-09 검사결과조회", "05-17 검사성적서"]),
    ("05-09 검사결과조회", "화면", "05-09", 1200, 540, []),
    ("05-17 검사성적서", "화면", "05-17", 1200, 600, []),
    # 불합격
    ("P05-07 부적합 발행", "화면", "P05-07", 720, 700, ["05-10 부적합관리"]),
    ("05-10 부적합관리", "화면", "05-10", 960, 700, ["회부·동의", "05-12 부적합보고서"]),
    ("회부·동의", "판단", None, 1200, 700, ["ERP 재작업지시(IF-MES-08)"]),
    ("ERP 재작업지시(IF-MES-08)", "연결", None, 1440, 700, ["02 → ncr_rework_linked"]),
    ("02 → ncr_rework_linked", "연결", None, 1680, 700, ["보수(04)"]),
    ("보수(04)", "연결", None, 1920, 700, ["NC.WATCH"]),
    ("NC.WATCH", "연결", None, 2160, 700, ["재검사(P05-04)"]),
    ("재검사(P05-04)", "연결", None, 2400, 700, ["05-11 부적합조회"]),
    ("05-11 부적합조회", "화면", "05-11", 2640, 700, []),
    ("05-12 부적합보고서", "화면", "05-12", 1200, 780, []),
    # 교정
    ("05-15 계측기교정현황", "화면", "05-15", 0, 900, ["영향 조회(만료·이탈 계측기를 쓴 검사·수압·PWHT)"]),
    ("영향 조회(만료·이탈 계측기를 쓴 검사·수압·PWHT)", "연결", None, 360, 900, ["조사 기록", "05-10 부적합관리"]),
    ("조사 기록", "연결", None, 720, 900, []),
]

# 8.2절: (기능코드, 기능명, 구분, 화면, [부여 그룹], 행 조건)
# 구분 `SCR, POP`·`POP, SCR`는 먼저 적힌 쪽으로 둔다(03 seed와 같다. 관리 화면 버튼은 기능코드로 막으므로 동작은 같다).
# 설계서 8.2절 표에는 화면 칸이 없어 5절이 그 기능을 쓰는 화면으로 골랐다.
FUNCS = [
    ("QI.ITP.EDIT", "ITP 템플릿·생산계획 ITP 작성·개정·검토 요청, 외부 검토·승인 대리 기록", "SCR", "05-02", ["QAMGR", "INSPECTOR"], None),
    ("QI.ITP.APPROVE", "ITP·템플릿 승인·반려·폐지", "SCR", "05-02", ["QAMGR"], "작성한 사람 아님"),
    ("QI.REQ", "검사 요청·취소", "SCR", "05-04", ["WORKER", "FOREMAN", "INSPECTOR"], "WORKER·FOREMAN은 자기 작업반의 작업지시"),
    ("QI.REQ.ACCEPT", "검사 요청 접수·반려", "SCR", "05-04", ["INSPECTOR"], None),
    ("QI.NOTICE", "통지 기록, 입회 확정, 면제 기록, 외부입회자 명부", "SCR", "05-04", ["INSPECTOR", "QAMGR"], None),
    ("QI.WAIVE", "W·SW 입회 없이 진행", "SCR", "05-04", ["QAMGR"], None),
    ("QI.SELF", "자주검사 입력·확정", "POP", "P05-03", ["WORKER", "FOREMAN"], "그 실적에 든 사람"),
    ("QI.INSPECT", "순회·공정검사 입력·확정", "SCR", "05-06", ["INSPECTOR"], None),
    ("QI.NDE.SHOOT", "비파괴검사 촬영 기록", "POP", "P05-04", ["WORKER", "INSPECTOR"], "비파괴검사 워크센터 작업반 명단"),
    ("QI.NDE.READ", "이음 판독·묶음 확정", "SCR", "05-07", ["INSPECTOR"], "7.8절 자격 판정 참"),
    ("QI.HYDRO", "수압시험 기록·확정", "SCR", "05-08", ["INSPECTOR", "QAMGR", "FOREMAN"], "FOREMAN은 수압시험 워크센터 작업반"),
    ("QI.WITNESS.PROXY", "외부 입회 대리 기록·확정", "SCR", "05-05", ["INSPECTOR", "QAMGR"], None),
    ("QI.CORRECT", "확정 기록 정정(기한 지난 것), 취소", "SCR", "05-06", ["QAMGR"], "기한 안의 본인 정정은 그 입력 기능으로"),
    ("QI.TRV.CONFIRM", "공정 이동표 서명·확인·확인 취소", "SCR", "05-03", ["QAMGR"], None),
    ("QI.CERT.EDIT", "검사원 자격 등록·정지", "SCR", "05-16", ["QAMGR"], None),
    ("NC.DRAFT", "부적합 신고(초안)", "POP", "P05-07", ["WORKER", "FOREMAN", "INSPECTOR", "QAMGR"], None),
    ("NC.ISSUE", "부적합 발행·내용 수정(결정 전)", "SCR", "05-10", ["INSPECTOR", "QAMGR"], None),
    ("NC.DECIDE", "처리유형 결정·변경, 종결, 재개", "SCR", "05-10", ["QAMGR"], None),
    ("NC.CONSENT.RECORD", "회부·동의·승인 기록, 폐기 확인, 재검사 요청", "SCR", "05-10", ["QAMGR", "INSPECTOR"], None),
    ("CL.GAUGE.EDIT", "계측기 등록·사용중지·폐기", "SCR", "05-13", ["QAMGR", "INSPECTOR"], None),
    ("CL.CALIB.RECORD", "교정 기록 입력", "SCR", "05-14", ["QAMGR", "INSPECTOR"], None),
    ("CL.CALIB.APPROVE", "교정 기록 승인·반려", "SCR", "05-14", ["QAMGR"], "입력한 사람 아님"),
    ("CL.OOT", "영향 조사 기록", "SCR", "05-15", ["QAMGR"], None),
]

# 8.1절 화면 예외(그룹 예외): (화면들, 그룹, 값). `-`는 모두 끔. 폴더 값은 SYSADMIN R, PRODCTL R, FOREMAN r, WORKER -, WELDENG R,
# INSPECTOR RW, QAMGR RW, VIEWER r, AUDIT -.
EXCEPTS = [
    (["05-01", "05-16"], "INSPECTOR", "R"),
    (["05-03"], "FOREMAN", "R"), (["05-03"], "PRODCTL", "R"),
    (["05-04"], "FOREMAN", "RW"),
    (["05-13", "05-14", "05-15"], "WELDENG", "R"), (["05-13", "05-14", "05-15"], "FOREMAN", "R"),
    (["05-18"], "VIEWER", "-"),
]

# 7.19절 알림 규칙: (규칙코드, 이름, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수, 수신자, 추출 처리, 제목 틀, 줄 틀, 링크 틀)
# 시점·중요도·수신자·메일·화면·POP·필수는 표 그대로. `보통(만료 높음)`은 `보통`으로 두고 만료 때 중요도를 올리는 것은 알림을 넣는 처리의 일이다.
# 메일 `메일(일일)`은 묶음 `일일 알림 메일`, `메일(단독)`은 `단독`. 문구·링크는 표의 줄 틀(예)에 구현이 링크를 더했다.
_S, _D = "단독", "일일 알림 메일"
RULES = [
    ("QI-REQ-NEW", "검사 요청", "즉시", "보통", _S, 0, 1, 1, 0, "검사원, 검사실 작업반", None,
     "", "{req_no} {wo_no} {act_name} 희망 {want_at}", "#/s/05-04?req_no={req_no}"),
    ("QI-REQ-ACCEPTED", "검사 요청 접수·반려", "즉시", "보통", _S, 0, 0, 1, 0, "요청한 작업반", None,
     "", "{req_no} 접수 {accepted_by}", ""),
    ("QI-NOTICE-DUE", "외부 입회 통지 기한", "즉시", "높음", _D, 1, 1, 0, 1, "접수자, 품질책임자", "qi_ext_notice_due",
     "", "{req_no} {party} {point_kind} 통지 기한 {due_at}", "#/s/05-04?req_no={req_no}"),
    ("QI-W-WAIVED", "W 포인트 입회 없이 진행", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자, 반장", None,
     "", "{act_name} {party} W 포기 — {reason}", "#/s/05-04"),
    ("QI-HOLD-WAIT", "H 대기로 시작 못 할 작업지시", "일일", "높음", _D, 1, 1, 0, 1, "생산관리, 반장, 품질책임자", "qi_ext_hold_wait",
     "", "{wo_no} 예정 {plan_start} H 대기: {act_name}({party})", "#/s/02-03?wo_no={wo_no}"),
    ("QI-REJECT", "검사 불합격 확정", "즉시", "높음", _S, 1, 1, 0, 1, "품질책임자, 원작업지시 반장, 생산관리", None,
     "[MES] 검사 불합격 {insp_no}", "{insp_no} {method} 불합격 {fail_cnt}건: {joint_nos}", "#/s/05-09?insp_no={insp_no}"),
    ("QI-WITNESS-RECHECK", "입회 뒤 자체 기록 정정", "즉시", "보통", _S, 0, 1, 0, 0, "검사원, 품질책임자", None,
     "", "{insp_no} 정정 — 입회확인 {link_no} 재확인 필요", "#/s/05-05?insp_no={insp_no}"),
    ("QI-CERT-SOON", "검사원 자격·시력 검사 만료임박·만료", "일일", "보통", _D, 1, 1, 0, 0, "본인, 품질책임자", "qi_ext_cert",
     "", "{worker_name} {method} {level} {state} {expire_date}", "#/s/05-16"),
    ("QI-ITP-MISSING", "ITP 미확정 생산계획", "일일", "높음", _D, 1, 1, 0, 0, "검사원, 품질책임자", "qi_ext_itp_missing",
     "", "{plan_no} {item_name} ITP {status}", "#/s/05-02?plan_no={plan_no}"),
    ("QI-ITP-APPROVE", "ITP 승인 요청", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자", None,
     "", "{itp_no} Rev.{rev} 승인 요청", "#/s/05-02?itp_no={itp_no}"),
    ("QI-TRV-REOPEN", "확인한 이동표의 기록 정정", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자", None,
     "", "{itp_no} 이동표 확인 풀림 — {insp_no} 정정", "#/s/05-03?itp_no={itp_no}"),
    ("NC-DRAFT", "부적합 신고(초안)", "즉시", "보통", _S, 0, 1, 1, 0, "검사원, 반장", None,
     "", "{wo_no} 부적합 신고: {target_text}", "#/s/05-10"),
    ("NC-ISSUED", "부적합 발행", "즉시", "높음", _S, 1, 1, 0, 1, "품질책임자, 생산관리, 결함 작업지시의 반장", None,
     "[MES] 부적합 발행 {ncr_no}", "{ncr_no} {target_text} {defect_type} — 제안 {proposed_disp}", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-DECIDE-DUE", "처리유형 결정 기한 지남", "일일", "높음", _D, 1, 1, 0, 0, "품질책임자", "nc_ext_due",
     "", "{ncr_no} 발행 {days}일 — 결정 대기", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-CONSENT", "공인검사원·발주처 응답 기록", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자, 발행자", None,
     "", "{ncr_no} {kind} {answer}", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-DECIDED", "처리중(처리유형 확정)", "즉시", "높음", _S, 1, 1, 0, 1, "생산관리, 결함 작업지시의 반장, 발행자", None,
     "[MES] 부적합 처리유형 확정 {ncr_no}", "{ncr_no} {disp_kind} {repair_rev} 확정 — ERP 재작업지시 필요", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-RETEST", "재검사 대기", "즉시", "높음", _S, 0, 1, 1, 0, "검사원, 검사실 작업반, 품질책임자", None,
     "", "{ncr_no} 보수 완료 — 재검사 {req_no}", "#/s/05-04?req_no={req_no}"),
    ("NC-CLOSE-READY", "종결 대기", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자", None,
     "", "{ncr_no} 재검사 합격 {insp_no} — 종결", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-CLOSED", "부적합 종결·재개", "즉시", "보통", _S, 0, 1, 0, 0, "생산관리, 발행자, 반장", None,
     "", "{ncr_no} {close_kind} 종결", "#/s/05-10?ncr_no={ncr_no}"),
    ("NC-AGED", "오래된 미결 부적합", "일일", "높음", _D, 1, 1, 0, 0, "품질책임자", "nc_ext_aged",
     "", "{ncr_no} 미결 {days}일 {detail_step}", "#/s/05-10?ncr_no={ncr_no}"),
    ("CL-DUE", "계측기 교정 만료임박·만료", "일일", "보통", _D, 1, 1, 0, 0, "품질책임자, 검사원, 위치 작업반 반장", "cl_ext_due",
     "", "{gauge_no} {gauge_name} 차기 교정 {due_date} ({state})", "#/s/05-15?gauge_no={gauge_no}"),
    ("CL-BLOCKED", "만료 계측기 사용 시도", "즉시", "높음", _S, 0, 1, 1, 1, "품질책임자, 작업반", None,
     "", "{gauge_no} 교정 만료 {due_date} — {where} 막음", "#/s/05-15?gauge_no={gauge_no}"),
    ("CL-OOT", "교정 이탈·만료 사용 조사", "즉시", "높음", _S, 1, 1, 0, 1, "품질책임자", None,
     "[MES] 교정 이탈 조사 {gauge_no}", "{gauge_no} {trigger} — 영향 {n}건 조사", "#/s/05-15?gauge_no={gauge_no}"),
    ("QI-AI-MISS", "AI 선판독 놓침", "즉시", "높음", _S, 1, 1, 0, 1, "품질책임자, 시스템 관리자(모델 관리자 자리)", None,
     "[MES] AI 선판독 놓침 {insp_no}", "{insp_no} {joint_no} 검사원 {judge} — AI는 흔적없음", "#/s/05-09?insp_no={insp_no}"),
]

# 줄 틀의 `{이름}` 설명(알림 설정 화면 01-24의 자리표시자 목록)
PARAMS = {
    "req_no": "검사요청번호", "wo_no": "작업지시번호", "act_name": "활동 이름", "want_at": "희망 시각", "accepted_by": "접수자",
    "party": "주체", "point_kind": "포인트구분", "due_at": "통지 기한", "reason": "사유", "plan_start": "예정 시작일",
    "insp_no": "검사번호", "method": "검사 방법", "fail_cnt": "불합격 건수", "joint_nos": "불합격 이음번호들", "link_no": "연결 검사번호",
    "worker_name": "성명", "level": "자격 레벨", "state": "상태", "expire_date": "만료일", "plan_no": "생산계획번호",
    "item_name": "품명", "status": "ITP 상태", "itp_no": "ITP번호", "rev": "Rev", "target_text": "대상 글", "ncr_no": "부적합번호",
    "defect_type": "불량유형", "proposed_disp": "제안 처리유형", "days": "경과 일수", "kind": "동의 구분", "answer": "응답",
    "disp_kind": "처리유형", "repair_rev": "보수 차수", "close_kind": "종결구분", "detail_step": "세부 진행",
    "gauge_no": "계측기번호", "gauge_name": "계측기 이름", "due_date": "차기 교정일", "where": "막은 자리", "trigger": "조사 계기",
    "n": "영향 건수",
    "joint_no": "이음번호", "judge": "검사원 판정",
}


def _param_desc(*tpls: str) -> str:
    names = []
    for t in tpls:
        for n in re.findall(r"\{(\w+)\}", t):
            if n not in names:
                names.append(n)
    return ", ".join(f"{{{n}}} {PARAMS[n]}" for n in names)


# 3.3절 ITP 템플릿. (템플릿코드, 이름, 개정, 공정흐름유형, 활동들) 활동: (순서, 활동, 종류, 공정, 검사항목 이름, 기준·절차서, 합격 기준, 기록,
# 자체, 공인검사원, 발주처, 막는대상). `ITPT-HWELD`·`ITPT-MODULE`는 설계서가 앞 행을 "위와 같고"로 줄여 적었다. 막는대상 칸을 적지
# 않은 행은 CWELD의 같은 활동과 같은 값으로 이었다(구현에서 정함, 보고에 적음).
_N = None
_CW = [
    (10, "자재 성적서 검토", "서류검토", "P50", "자재성적서 대조", "구매 사양", "성적서와 실물 용해번호 일치", "03 식별표 대조", "R", "R", _N, "이 공정 시작"),
    (20, "마킹 이기 확인", "자재확인", "P50", "용해번호 이기 확인", "UG-77·PG-77 요지(노트 B-4-1)", "피스마다 이기 확인", "03 피스 이기 확인",
     "H", "SW", _N, "이음 단위"),
    (30, "WPS·PQR·용접사 자격 검토", "서류검토", "P50", _N, "`WPS-GT-012` Rev.2", "유효 개정, 유효 자격", "04 WPS·WPQ", "R", "R", "A", "이 공정 시작"),
    (40, "취부 검사", "공정검사", "P50", "취부", "`WI-P50-003`", "루트 간격·단차", "04 취부 기록", "H", _N, _N, "이음 단위"),
    (50, "용접부 육안", "공정검사", "P50", "용접부 육안(VT)", "`WI-P50-003`", "언더컷·기공 없음", "자주검사 종물", "H", "R", _N, "이음 단위"),
    (60, "방사선투과검사", "비파괴검사", "P70", "방사선투과(RT)", "`IS-P70-001` Rev.3", "검사기준서 합격 기준", "NDE 보고서", "H", "R", "R",
     "다음 공정 시작"),
    (70, "보수 용접(발생 시)", "보수(발생 시)", "P50", _N, "보수 절차", "보수 전 회부·동의", "부적합 보고서", _N, "H", _N, "이 공정 시작"),
]
_HW = [
    (10, "자재 성적서 검토", "서류검토", "P50", "자재성적서 대조", _N, _N, _N, "R", "R", _N, "이 공정 시작"),
    (20, "가공품 치수·외관 확인", "자재확인", "P50", "치수", _N, _N, _N, "H", _N, _N, "이음 단위"),
    (30, "WPS·자격 검토", "서류검토", "P50", _N, _N, _N, _N, "R", "R", "R", "이 공정 시작"),
    (40, "취부", "공정검사", "P50", "취부", _N, _N, _N, "H", _N, _N, "이음 단위"),
    (50, "용접부 육안", "공정검사", "P50", "용접부 육안(VT)", _N, _N, _N, "H", "R", _N, "이음 단위"),
    (60, "엔드플레이트 UT·노즐 PT", "비파괴검사", "P50", "초음파(UT)", _N, _N, "침투(PT) 병행", "H", "R", "R", "이음 단위"),
    (70, "보수(발생 시)", "보수(발생 시)", "P50", _N, _N, _N, _N, _N, "H", _N, "이 공정 시작"),
]
_MD_TAIL = [
    (80, "수압시험", "수압시험", "P80", "수압시험", _N, _N, _N, "H", "H", "W", "다음 공정 시작"),
    (90, "최종 치수·외관", "최종검사", "P90", "치수", _N, _N, _N, "H", "W", "W", "다음 공정 시작"),
    (100, "명판 확인", "최종검사", "P90", "명판", _N, _N, _N, "H", "W", _N, "다음 공정 시작"),
    (110, "서류 최종 검토", "서류검토", _N, _N, _N, _N, _N, "R", "R", "R", "없음"),
]
TEMPLATES = [
    ("ITPT-CWELD", "코일 원주 용접", 1, "CWELD", _CW),
    ("ITPT-HWELD", "헤더 용접", 0, "HWELD", _HW),
    ("ITPT-MODULE", "모듈 조립", 2, "MODULE", _CW + _MD_TAIL),
]


def _seed_codes(s) -> None:
    add_majors(s, MAJORS, extra_cols=EXTRA_COLS)


def _seed_env(s) -> None:
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        if key == "qi.reader_level_min":
            val = code("5523", "Level II", session=s)
        add_env(s, ENV_NODE, key, name, vt, val, description=desc, owner_doc=DOC, sort_order=400 + i)


def _seed_menu(s) -> None:
    for pid, name, folder, kind, phase, module in PROGRAMS:
        add_program(s, pid, name, folder, kind, phase, module=module, owner_doc=DOC)
    for pid, name in POP_PROGRAMS:
        add_program(s, pid, name, None, "POP", 1, owner_doc=DOC)  # ext_access 기본 참
    for disp, kind, pid, x, y, _links in FIG:  # 요소를 먼저 다 넣고
        add_menu_item(s, FOLDER, disp, program_id=pid, elem_kind=kind, x=x, y=y)
    for disp, kind, pid, x, y, links in FIG:  # 화살표를 잇는다
        if links:
            add_menu_item(s, FOLDER, disp, program_id=pid, elem_kind=kind, x=x, y=y, links=links)


def _seed_auth(s) -> None:
    for cd, name, kind, pid, groups, remark in FUNCS:
        add_func(s, cd, name, kind, DOC, program_id=pid, remark=remark)
        for g in groups:
            grant_func(s, g, cd)
    for pids, group_cd, level in EXCEPTS:
        for pid in pids:
            grant_except(s, pid, level, group_cd=group_cd)


def _seed_rules(s) -> None:
    for i, (cd, name, timing, imp, mg, mail, screen, pop, mand, who, extractor, title, line, link) in enumerate(RULES, start=1):
        add_nt_rule(s, cd, name, DOC, timing=timing, importance=imp, mail_group=mg, mail_yn=bool(mail), screen_yn=bool(screen),
                    pop_yn=bool(pop), mandatory_yn=bool(mand), recipient_desc=who, extractor=extractor, title_tpl=title,
                    line_tpl=line, link_tpl=link, param_desc=_param_desc(title, line, link), sort_no=i * 10)


def _seed_templates(s) -> None:
    items = {i.insp_item_name: i.insp_item_seq for i in s.scalars(select(MdInspItem))}
    for tpl_cd, tpl_name, rev, routing, acts in TEMPLATES:
        tpl = s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == tpl_cd, QiItpTpl.rev_no == rev)).first()
        if tpl is not None:
            continue  # 화면(05-01)에서 고친 템플릿을 seed가 덮지 않는다
        tpl = QiItpTpl(tpl_cd=tpl_cd, tpl_name=tpl_name, rev_no=rev, routing_cds=routing, rev_status=code("1510", "유효", session=s),
                       remark="견본(3.3절). 실제 포인트는 발주처 사양과 공인검사원 검토로 프로젝트마다 고친다")
        s.add(tpl)
        s.flush()
        for no, act, kind, proc, item, std, accept, record, p_self, p_ai, p_owner, block in acts:
            pt = lambda v: code("5502", v, session=s) if v else None  # noqa: E731
            s.add(QiItpTplAct(
                tpl_seq=tpl.tpl_seq, sort_no=no, act_name=act, act_kind=code("5503", kind, session=s), proc_cd=proc,
                insp_item_seq=items.get(item) if item else None, std_ref=std, accept_text=accept, record_form=record,
                block_target=code("5504", block, session=s), pt_self=pt(p_self), pt_ai=pt(p_ai), pt_owner=pt(p_owner),
                remark=("검사항목은 서류검토라 비운다(3.3절 주)" if kind == "서류검토" and not item and no == 30 else None)))
        s.flush()


def run(s):
    _seed_codes(s)
    _seed_env(s)
    _seed_menu(s)
    _seed_auth(s)
    _seed_rules(s)
    _seed_templates(s)
    # 4.5절: 01 4.8절 표의 시각·선행. `QI.DAILY`는 06 `RP.DAILY`와 01 `NT.DAILY`의 선행이다(`NT.DAILY`의 선행은 01 seed가 이미 넣었다).
    add_job(s, "계측기 교정 판정", "CL.CALIB.DAILY", "매일", run_time=time(5, 10), prereq=["SY.MD.CHECK"], owner_doc=DOC)
    add_job(s, "검사 일일 판정", "QI.DAILY", "매일", run_time=time(5, 15), prereq=["CL.CALIB.DAILY"], owner_doc=DOC)
    add_job(s, "부적합 진행 감시", "NC.WATCH", "간격", interval_min=10, owner_doc=DOC)
