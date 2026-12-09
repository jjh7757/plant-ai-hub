"""06 추적과 데이터북의 기준 seed — 코드(3.1절), 환경설정(3.2절), 화면(2절)과 프로세스 메뉴 그림(4.1절), 기능 권한(8.2절),
화면 예외(8.1절), 알림 규칙(7.19절), 데이터북 템플릿(3.3절), 예약 작업(4.6절).

06은 폴더가 셋(`tr`·`book`·`rp`)이지만 기준 seed는 이 파일 하나다. 기준은 문서 하나가 소유하기 때문이다(`owner_doc` = `06`).

- 채번 규칙(`DB_BOOK`·`TR_CASE`)은 01 seed(`s130_numbering`)에 이미 있고 값이 3.4절과 같다. 다시 넣지 않는다.
- 예약 작업 `TR.INDEX.SYNC`·`RP.DAILY`는 01 seed에 없었다(01의 `NT.DAILY` 선행에 이름만 있다). 여기서 넣는다(4.6절).
- ERP·앞 문서에서 받아 쓰는 코드(3.1절 아래 표)는 다시 넣지 않는다.
- 시연 자료(계보 색인, 추적조사, 1·2호기 데이터북·점검·발행·제출, 현황 집계, 실행 기록 등 7.20절의 견본)는 넣지 않는다.
  시연 seed가 따로 넣는다. 데이터북 템플릿은 3.3절이 "기준정보 seed"라 이 파일이 넣는다.
- 관리 화면의 `module`(주소 약칭, 9.2절): 06-01~06-06은 `tr`, 06-07~06-11·06-16은 `db`, 06-12~06-15는 `rp`.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time

from sqlalchemy import select

from mes.modules.book.models import DbTmpl, DbTmplSec
from mes.modules.md.models import MdWorker
from mes.modules.nt.seed.s170_rules import add_nt_rule
from mes.modules.sy.models import SyUser
from mes.modules.sy.seed.s100_codes import add_majors
from mes.modules.sy.seed.s110_menus import add_menu_item, add_program
from mes.modules.sy.seed.s120_groups import add_func, grant_except, grant_func
from mes.modules.sy.seed.s140_env import add_env
from mes.modules.sy.seed.s160_jobs import add_job
from plant_common.codes import code

ORDER = 800

DOC = "06"
FOLDER = "[MES] 추적·데이터북"

# 3.1절 표: (대분류, 이름, [소분류], 고정, 담당 문서). 소분류 코드 = 대분류 + 표의 순서 3자리. 고정이 `—`이면 False.
MAJORS = [
    ("6501", "계보마디종류", ["프로젝트", "호기", "생산계획", "생산Lot", "작업지시", "이음", "피스", "식별표", "자재Lot", "용해번호", "용접사", "WPS",
                        "PWHT차지", "검사", "부적합"], True, DOC),
    ("6502", "계보간선종류", ["소속", "출처", "절단", "투입", "모재", "용접", "용접재료", "적용WPS", "PWHT", "검사", "부적합", "보수"], True, DOC),
    ("6503", "간선분류", ["계보", "기록"], True, DOC),
    ("6504", "색인실행구분", ["증분", "매일점검", "재색인"], True, DOC),
    ("6505", "색인차이구분", ["색인없음", "원본없음", "값다름"], True, DOC),
    ("6506", "색인차이상태", ["열림", "해소", "무시"], True, DOC),
    ("6507", "추적조사계기", ["자재결함통보", "성적서오류", "용접사자격취소", "용접재료결함", "WPS오류", "발주처요청", "기타"], False, DOC),
    ("6508", "추적조사상태", ["조사중", "조치중", "종결"], True, DOC),
    ("6509", "조사조치", ["미정", "영향없음", "재검사", "부적합발행", "격리", "발주처통보"], True, DOC),
    ("6510", "데이터북상태", ["조립중", "발행", "개정중", "무효"], True, DOC),
    ("6511", "목차요구", ["필수", "해당시필수", "선택"], True, DOC),
    ("6512", "수록상태", ["판단대기", "수록", "누락", "해당없음"], True, DOC),
    ("6513", "수집원천", ["시스템생성", "01도면", "01표준류", "03자재목록", "03자재성적서", "03용접재료성적서", "04weldmap", "04WPS", "04PQR", "04WPQ",
                      "04보수", "04PWHT", "05ITP", "05이동표", "05NDE", "05공정검사", "05도장검사", "05수압", "05부적합", "05교정", "사람"], True, DOC),
    ("6514", "점검항목", ["미결부적합", "이동표확인", "작업지시완료", "이음판정", "용해번호대조", "자재성적서", "용접재료성적서", "H포인트·입회서명본", "교정유효",
                      "PWHT기록", "용접사WPQ", "첨부가져오기", "필수목차", "해당시목차", "수록원천없음", "도면개정", "색인차이", "등급"], True, DOC),
    ("6515", "점검결과", ["통과", "막음", "경고", "해당없음"], True, DOC),
    ("6516", "점검구분", ["수동", "자동", "발행전"], True, DOC),
    ("6517", "발행구분", ["최초발행", "개정발행"], True, DOC),
    ("6518", "제출처구분", ["발주처", "공인검사원", "사내보관", "기타"], False, DOC),
    ("6519", "제출방법", ["종이", "전자매체", "메일", "방문열람"], False, DOC),
    ("6520", "데이터북사건", ["생성", "템플릿변경", "자동수집", "항목추가", "항목제외", "해당없음판단", "점검", "발행", "개정시작", "개정발행", "제출", "반출",
                       "원본변경감지", "무효"], True, DOC),
    ("6521", "수록항목상태", ["사용", "제외", "원천없음"], True, DOC),
]

# 추가 열(3.1절). 값은 소분류 순서대로.
# - 6501 `원천 테이블`: 설계서 3.1절은 열 이름만 적었다. 값은 7.1절 표의 "바뀐 행을 찾는 테이블"에서 마디마다 골랐다(정함).
#   프로젝트·호기·생산계획은 `wo_plan`, 이음·WPS는 `wd_joint`, 용접사는 `wd_weld_pass`, 자재Lot·용해번호는 `mt_issue`.
# - 6502 `간선분류`: 코드 6503의 코드값(계보 `6503001`, 기록 `6503002`). 7.1절 표의 "간선 (분류)" 칸대로.
# - 6513 `부르는 처리`: 7.9절 표·3.3절 표의 "부르는 처리"에서 옮겼다. `01표준류`는 설계서가 처리를 적지 않아 `doc_list`로 골랐다(정함).
# - 6514 `기본 결과`: 코드 6515의 코드값(막음 `6515002`, 경고 `6515003`). 7.11절 표의 "아니면" 칸대로.
_GEBO, _GIROK = "6503001", "6503002"
_BLOCK, _WARN = "6515002", "6515003"
EXTRA_COLS = {
    "6501": [("원천 테이블", "text", None, ["wo_plan", "wo_plan", "wo_plan", "mt_prod_lot", "wo_workorder", "wd_joint", "mt_piece", "mt_idtag",
                                       "mt_issue", "mt_issue", "wd_weld_pass", "wd_joint", "ht_charge", "qi_insp", "nc_ncr"])],
    "6502": [("간선분류", "code", "6503", [_GEBO, _GEBO, _GEBO, _GEBO, _GEBO, _GIROK, _GIROK, _GIROK, _GIROK, _GIROK, _GIROK, _GIROK])],
    "6513": [("부르는 처리", "text", None, [
        "06-10 목차 PDF", "doc_list('도면', item_seq, at)", "doc_list('표준류', …)", "mt_lineage_input + mt_tag_get",
        "mt_lineage_input + mt_tag_get(성적서 묶음)", "joint_lineage + mt_tag_get", "weld_book_items.weld_maps", "weld_book_items.wps",
        "weld_book_items.pqr", "weld_book_items.wpq", "weld_book_items.repairs", "weld_book_items.pwht", "insp_book_items.itps",
        "insp_book_items.travelers", "insp_book_items.nde_reports", "insp_book_items.proc_reports", "insp_book_items.proc_reports(P90)",
        "insp_book_items.hydro_reports", "insp_book_items.ncr_reports", "insp_book_items.calib_certs", None])],
    "6514": [("기본 결과", "code", "6515", [_BLOCK] * 14 + [_WARN] * 4)],
}

# 3.2절 표: (키, 환경설정명, 형식, 기본값, 뜻). 노드는 모두 `추적·데이터북`. 형식 `선택(첫판정·최종)`은 01 값 형식에 없어 `text`로 둔다(03과 같다).
ENV_NODE = "추적·데이터북"
ENVS = [
    ("tr.sync_batch_rows", "색인 증분 한 번의 최대 원본 행 수", "number", "5000", "넘으면 다음 실행에서 이어 한다(7.2절)"),
    ("tr.max_depth", "추적 최대 깊이(간선 수)", "number", "12", "호기 → 프로젝트까지 충분한 깊이. 순환 방지"),
    ("tr.export_max_rows", "추적 결과 엑셀 최대 행", "number", "20000", ""),
    ("tr.pop_show_cert_no", "POP `LOT-추적`에 성적서 번호 표시", "check", "1", "파일은 POP에서 열지 않는다(5.17절)"),
    ("tr.diff_alert_min", "색인 차이 알림 최소 건수", "number", "1", "`TR-INDEX-DIFF`"),
    ("db.default_tmpl", "기본 데이터북 템플릿", "text", "DBT-HRSG-UNIT", "적용 규칙(3.3절)에 맞는 템플릿이 없을 때"),
    ("db.auto_create", "호기 데이터북 자동 생성", "check", "1", "`RP.DAILY`가 생산계획이 들어온 호기에 `조립중` 데이터북을 만든다(7.8절)"),
    ("db.auto_collect", "조립중 데이터북 매일 자동 수집·점검", "check", "1", "7.18절"),
    ("db.check_valid_min", "발행 전 점검의 유효 시간(분)", "number", "60", "발행은 이 시간 안의 점검 결과가 막음 0이어야 한다(7.12절)"),
    ("db.retain_years", "발행 수록 첨부의 보존 기간(년)", "number", "10",
     "발행일 + 이 값까지 `attach_retain`. 01 `att.retain_years`와 같은 값으로 시작하고 코드의 최소 보존보다 길게 둔다(B-4-4)"),
    ("db.due_warn_days", "납품예정일 임박 일수", "number", "30",
     "`DB-DUE-UNISSUED`. 납품예정일은 IF-MES-02의 호기 납품예정일(02 `wo_plan.unit_due_date`)이다(7.8절)"),
    ("db.issued_watch", "발행 뒤 원본 변경 감지", "check", "1", "7.13절"),
    ("rp.keep_years", "현황 집계 보관(년)", "number", "3", "`@purge`"),
    ("rp.pass_basis", "이음 합격률 기준", "text", "첫판정", "`첫판정`·`최종` 중 하나(7.17절)"),
]

# 2절 표: (화면 ID, 화면 이름, 폴더, 종류, 차수, 주소 약칭).
# 종류: 설계서는 `입력·처리`·`조회·처리`·`출력`을 쓰지만 01 `1528 화면종류`는 입력·조회·처리·설정·POP뿐이다.
# 02·03·05 seed와 같은 규칙으로 처리가 들어 있으면 `처리`, `출력`은 `조회`로 둔다.
# 06-05·06-10·06-11은 메뉴에 넣지 않고 버튼으로 여는 출력 양식이지만 권한을 폴더(추적·데이터북)의 `출력` 권한에서 받으므로 폴더에 둔다
# (05-12·05-17과 같은 방식, 2절 끝 글). 06-16은 외부 주소로 열리는 2차 화면이라 폴더가 없다.
PROGRAMS = [
    ("06-01", "정추적", FOLDER, "조회", 1, "tr"),
    ("06-02", "역추적", FOLDER, "조회", 1, "tr"),
    ("06-03", "계보도", FOLDER, "조회", 1, "tr"),
    ("06-04", "추적조사", FOLDER, "처리", 1, "tr"),
    ("06-05", "추적결과출력", FOLDER, "조회", 1, "tr"),
    ("06-06", "계보색인관리", FOLDER, "처리", 1, "tr"),
    ("06-07", "데이터북템플릿등록", FOLDER, "설정", 1, "db"),
    ("06-08", "데이터북조립", FOLDER, "처리", 1, "db"),
    ("06-09", "데이터북현황", FOLDER, "조회", 1, "db"),
    ("06-10", "데이터북목차출력", FOLDER, "조회", 1, "db"),
    ("06-11", "데이터북묶음출력", FOLDER, "조회", 2, "db"),
    ("06-12", "작업반공정진행", FOLDER, "조회", 1, "rp"),
    ("06-13", "품질검사현황", FOLDER, "조회", 1, "rp"),
    ("06-14", "호기별제작진행", FOLDER, "조회", 1, "rp"),
    ("06-15", "현황집계기록", FOLDER, "처리", 1, "rp"),
    ("06-16", "데이터북외부열람", None, "조회", 2, "db"),
]
# POP 화면(종류 POP, 폴더 없음, 외부접근 켬 — 01 8.1절 끝).
POP_PROGRAMS = [("P06-01", "LOT-추적")]

# 4.1절 그림 `[MES] 추적·데이터북`. (표시명, 종류, 화면 ID, x, y, 화살표가 가는 요소들의 표시명)
# 그림의 글자 모양(추적 → 데이터북 → 현황)을 위에서 아래 줄로 옮겼다. 06-11·06-16(2차)은 그림에 없다.
FIG = [
    # 추적
    ("03 자재·04 이음·05 검사·02 작업지시 기록", "연결", None, 0, 0, ["TR.INDEX.SYNC 5분"]),
    ("TR.INDEX.SYNC 5분", "연결", None, 240, 0, ["계보 색인 tr_node·tr_edge"]),
    ("계보 색인 tr_node·tr_edge", "연결", None, 480, 0, ["RP.DAILY 대조", "06-01 정추적", "06-02 역추적"]),
    ("RP.DAILY 대조", "연결", None, 720, 0, ["06-06 계보색인관리"]),
    ("06-06 계보색인관리", "화면", "06-06", 960, 0, []),
    ("용해번호·Lot·식별표·피스·용접사·WPS·재료·차지", "연결", None, 0, 100, ["06-01 정추적"]),
    ("06-01 정추적", "화면", "06-01", 240, 100, ["06-03 계보도"]),
    ("호기·생산계획·생산 Lot·이음", "연결", None, 0, 200, ["06-02 역추적"]),
    ("06-02 역추적", "화면", "06-02", 240, 200, ["06-03 계보도"]),
    ("06-03 계보도", "화면", "06-03", 480, 150, ["06-05 추적결과출력"]),
    ("06-05 추적결과출력", "화면", "06-05", 720, 150, []),
    ("자재 결함 통보·자격 취소", "연결", None, 0, 300, ["06-04 추적조사"]),
    ("06-04 추적조사", "화면", "06-04", 240, 300, ["05 ncr_create / 05 검사 요청"]),
    ("05 ncr_create / 05 검사 요청", "연결", None, 480, 300, []),
    ("계측기", "연결", None, 0, 400, ["05-15 [영향 조회] (05 소유)"]),
    ("05-15 [영향 조회] (05 소유)", "연결", None, 240, 400, []),
    ("POP 머리 띠 [LOT-추적]", "연결", None, 0, 500, ["P06-01 LOT-추적"]),
    ("P06-01 LOT-추적", "화면", "P06-01", 240, 500, []),
    # 데이터북
    ("06-07 데이터북템플릿등록", "화면", "06-07", 0, 640, ["RP.DAILY 자동 생성 또는 [신규]"]),
    ("RP.DAILY 자동 생성 또는 [신규]", "연결", None, 240, 640, ["06-08 데이터북조립"]),
    ("06-08 데이터북조립", "화면", "06-08", 480, 640, ["자동 모으기·항목 추가·해당없음"]),
    ("자동 모으기·항목 추가·해당없음", "연결", None, 720, 640, ["점검 book_check"]),
    ("점검 book_check", "판단", None, 960, 640, ["발행(품질책임자) — 막음 0"]),
    ("발행(품질책임자) — 막음 0", "판단", None, 1200, 640, ["발행 Rev.n (잠금, attach_retain)"]),
    ("발행 Rev.n (잠금, attach_retain)", "연결", None, 1440, 640, ["06-10 데이터북목차출력"]),
    ("06-10 데이터북목차출력", "화면", "06-10", 1680, 640, ["제출 기록·반출"]),
    ("제출 기록·반출", "연결", None, 1920, 640, ["06-09 데이터북현황"]),
    ("06-09 데이터북현황", "화면", "06-09", 2160, 640, []),
    ("발행 뒤 원본 변경(부적합 재개·검사 정정·도면 새 개정)", "연결", None, 960, 740, ["RP.DAILY 감지 DB-ISSUED-CHANGED"]),
    ("RP.DAILY 감지 DB-ISSUED-CHANGED", "연결", None, 1200, 740, ["개정 시작 → 개정중"]),
    ("개정 시작 → 개정중", "연결", None, 1440, 740, ["개정 발행 Rev.n+1"]),
    ("개정 발행 Rev.n+1", "연결", None, 1680, 740, []),
    # 현황
    ("03 실적·02 작업지시·04 이음·05 검사·부적합", "연결", None, 0, 900,
     ["06-12 작업반공정진행", "06-13 품질검사현황", "06-14 호기별제작진행"]),
    ("06-12 작업반공정진행", "화면", "06-12", 360, 860, []),
    ("06-13 품질검사현황", "화면", "06-13", 360, 920, []),
    ("06-14 호기별제작진행", "화면", "06-14", 360, 980, []),
    ("RP.DAILY 05:30 집계(전일)", "연결", None, 0, 1080, ["06-15 현황집계기록", "06-12 작업반공정진행", "06-13 품질검사현황", "06-14 호기별제작진행"]),
    ("06-15 현황집계기록", "화면", "06-15", 360, 1080, []),
]

# 8.2절: (기능코드, 기능명, 구분, 화면, [부여 그룹], 행 조건). 설계서 표에는 화면 칸이 없어 5절이 그 기능을 쓰는 화면으로 골랐다.
FUNCS = [
    ("TR.CASE", "추적조사 작성·영향 범위 저장·조치", "SCR", "06-04", ["QAMGR", "INSPECTOR", "WELDENG"], None),
    ("TR.CASE.CLOSE", "추적조사 종결·재개", "SCR", "06-04", ["QAMGR"], None),
    ("TR.REINDEX", "재색인·차이 무시", "SCR", "06-06", ["SYSADMIN", "QAMGR"], "범위 `전체`는 SYSADMIN만"),
    ("TR.POP.LOOKUP", "POP `LOT-추적`", "POP", "P06-01", ["WORKER", "FOREMAN", "INSPECTOR"], "단말 공장"),
    ("DB.TMPL.EDIT", "데이터북 템플릿 작성·개정", "SCR", "06-07", ["QAMGR"], None),
    ("DB.TMPL.APPROVE", "데이터북 템플릿 승인·폐지", "SCR", "06-07", ["QAMGR"], "작성한 사람 아님"),
    ("DB.ASSEMBLE", "데이터북 생성·자동 모으기·항목 추가·제외·해당없음", "SCR", "06-08", ["QAMGR", "INSPECTOR"], None),
    ("DB.CHECK", "데이터북 점검", "SCR", "06-08", ["QAMGR", "INSPECTOR"], None),
    ("DB.ISSUE", "발행·개정 시작·개정 발행·개정 취소·템플릿 바꾸기·무효", "SCR", "06-08", ["QAMGR"], None),
    ("DB.SUBMIT", "제출 기록·반출(01 `attach_export`의 `ref` 기능코드)", "SCR", "06-08", ["QAMGR"], None),
    ("RP.REBUILD", "현황 다시 집계", "SCR", "06-15", ["SYSADMIN", "PRODCTL"], None),
]

# 8.1절 화면 예외(그룹 예외): (화면들, 그룹, 값). `-`는 모두 끔. 폴더 값은 SYSADMIN R, PRODCTL R, FOREMAN r, WORKER -, WELDENG R,
# INSPECTOR R, QAMGR RW, VIEWER r, AUDIT -. 06-01~06-03·06-05·06-10은 폴더 값 그대로라 행이 없다.
EXCEPTS = [
    (["06-04"], "INSPECTOR", "RW"), (["06-04"], "WELDENG", "RW"),
    (["06-06"], "SYSADMIN", "RW"), (["06-06"], "VIEWER", "-"),
    (["06-07"], "INSPECTOR", "r"), (["06-07"], "PRODCTL", "r"), (["06-07"], "WELDENG", "r"),
    (["06-08"], "INSPECTOR", "RW"),
    (["06-09"], "VIEWER", "R"), (["06-09"], "PRODCTL", "R"),
    (["06-12", "06-13", "06-14"], "FOREMAN", "R"), (["06-12", "06-13", "06-14"], "VIEWER", "R"),
    (["06-15"], "SYSADMIN", "RW"), (["06-15"], "PRODCTL", "RW"),
]

# 7.19절 알림 규칙: (규칙코드, 이름, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수, 수신자, 추출 처리, 제목 틀, 줄 틀, 링크 틀)
# 시점·중요도·수신자·메일·화면·POP·필수·추출 처리는 표 그대로. `보통(… 높음)`은 `보통`으로 두고 올리는 것은 알림을 넣는 처리의 일이다.
# 메일 `메일(일일)`은 묶음 `일일 알림 메일`, `메일(단독)`은 `단독`. 메일이 없는 규칙은 시점이 즉시면 `단독`, 일일이면 `일일 알림 메일`로 둔다.
# 표의 merge_key(`BOOK:{book_no}`)는 규칙 행의 칸이 아니라 `nt_put`을 부르는 쪽이 넘긴다. 제목 틀은 표에 없어 비운다. 링크 틀은 구현이 더했다.
_S, _D = "단독", "일일 알림 메일"
RULES = [
    ("DB-CHECK-BLOCK", "데이터북 점검 막음 남음", "일일", "보통", _D, 1, 1, 0, 0, "품질책임자", "db_ext_check_block",
     "", "{book_no} 막음 {block_cnt}: {block_summary} (납품예정 {deliv_plan_date})", "#/s/06-08?book_no={book_no}"),
    ("DB-DUE-UNISSUED", "납기 임박 호기의 데이터북 미발행", "일일", "높음", _D, 1, 1, 0, 1, "품질책임자, 생산관리", "db_ext_due_unissued",
     "", "{unit_name} 납품예정 {deliv_plan_date}({days}일) — 데이터북 {book_no} {status}", "#/s/06-09"),
    ("DB-ISSUED", "데이터북 발행·개정 발행", "즉시", "보통", _S, 0, 1, 0, 0, "생산관리, 품질책임자", None,
     "", "{book_no} Rev.{rev} 발행 — {issued_by}", "#/s/06-09?book_no={book_no}"),
    ("DB-ISSUED-CHANGED", "발행 뒤 원본 변경", "일일", "높음", _D, 1, 1, 0, 1, "품질책임자", "db_ext_issued_changed",
     "", "{book_no} Rev.{rev} 발행 뒤 변경: {change_note}", "#/s/06-08?book_no={book_no}"),
    ("DB-RESUBMIT", "개정본 재제출 필요", "즉시", "보통", _S, 0, 1, 0, 0, "품질책임자", None,
     "", "{book_no} Rev.{rev} 발행 — 앞 Rev 제출처 {n}곳", "#/s/06-08?book_no={book_no}"),
    ("TR-INDEX-DIFF", "계보 색인 차이 남음", "일일", "보통", _D, 1, 1, 0, 0, "시스템관리자, 품질책임자", "tr_ext_diff",
     "", "계보 색인 차이 {n}건 (호기 {units})", "#/s/06-06"),
    ("TR-INDEX-LAG", "계보 색인 증분 지연", "즉시", "높음", _S, 1, 1, 0, 0, "시스템관리자", None,
     "", "TR.INDEX.SYNC 지연 {lag_min}분 ({src_table})", "#/s/06-06"),
    ("TR-CASE-OPEN", "추적조사 조치 미정", "일일", "보통", _D, 1, 1, 0, 0, "조사 담당자, 품질책임자", "tr_ext_case_open",
     "", "{case_no} {trigger} 미정 {n}행 ({days}일)", "#/s/06-04?case_no={case_no}"),
    ("RP-CREW-DAY", "작업반 전일 요약", "일일", "보통", _D, 0, 1, 1, 0, "작업반, 반장", "rp_ext_crew_day",
     "", "{crew_name} {work_date} 실적 {result_cnt}건 공수 {work_mh} 정지 {stop_min}분 늦음 {late_cnt}", "#/s/06-12"),
]

# 줄 틀·링크 틀의 `{이름}` 설명(알림 설정 화면 01-24의 자리표시자 목록)
PARAMS = {
    "book_no": "데이터북번호", "block_cnt": "막음 건수", "block_summary": "막음 요약", "deliv_plan_date": "납품예정일", "unit_name": "호기품명",
    "days": "경과·남은 일수", "status": "데이터북 상태", "rev": "발행 Rev", "issued_by": "발행자", "change_note": "변경 내용", "n": "건수",
    "units": "호기 목록", "lag_min": "지연(분)", "src_table": "원천 테이블", "case_no": "추적조사번호", "trigger": "조사 계기",
    "crew_name": "작업반", "work_date": "작업일", "result_cnt": "실적 건수", "work_mh": "공수", "stop_min": "정지(분)", "late_cnt": "늦음 건수",
}

# 3.3절 데이터북 템플릿. 목차 항목: (순번, 목차 항목, 요구, 수집원천, 수집 조건, 해당없음 자동 판정).
# 설계서 표에는 수집원천 칸에 둘 이상을 적은 행이 있으나 `src_kind`는 코드 하나다. 첫 원천을 `src_kind`에 두고 나머지는 수집 조건 칸에
# `함께: …`로 적었다(정함). 열 번째 `수집 조건`의 `P90`·`P90 제외`는 6.4절 예 그대로(순번 20·16). `—`는 `없음`.
_HRSG_SECS = [
    ("01", "표지·목차", "필수", "시스템생성", None, "없음"),
    ("02", "제작사 데이터 보고서(양식 P-4 Partial Data Report 등, 공인검사원 서명본)와 등록 번호", "필수", "사람", None, "없음"),
    ("03", "명판·각인 기록(명판 사진·탁본, 각인 입회)", "필수", "사람", None, "없음"),
    ("04", "도면 목록과 도면(as-built 개정)", "필수", "01도면", None, "없음"),
    ("05", "설계 계산서 목록", "해당시필수", "사람", None, "없음"),
    ("06", "ITP 서명본과 공정 이동표(확인완료)", "필수", "05ITP", "함께: 05이동표", "없음"),
    ("07", "자재 목록(부품 ↔ 피스 ↔ 용해번호 ↔ 성적서번호, 대조 결과)", "필수", "03자재목록", None, "없음"),
    ("08", "자재성적서(MTR)", "필수", "03자재성적서", None, "원자재없음"),
    ("09", "WPS·PQR", "해당시필수", "04WPS", "함께: 04PQR", "이음없음"),
    ("10", "용접사 자격 목록과 WPQ", "해당시필수", "04WPQ", "함께: 시스템생성 목록", "이음없음"),
    ("11", "weld map·이음 일람표·용접 기록 요약", "해당시필수", "04weldmap", None, "이음없음"),
    ("12", "용접재료 성적서", "해당시필수", "03용접재료성적서", None, "재료패스없음"),
    ("13", "보수 절차·기록", "해당시필수", "04보수", None, "보수없음"),
    ("14", "열처리·PWHT 기록과 차트", "해당시필수", "04PWHT", None, "PWHT없음"),
    ("15", "비파괴검사 보고서", "필수", "05NDE", None, "없음"),
    ("16", "치수·공정검사 성적서", "필수", "05공정검사", "P90 제외", "없음"),
    ("17", "수압시험 기록과 입회 서명본", "필수", "05수압", None, "없음"),
    ("18", "부적합 보고서와 종결 근거", "해당시필수", "05부적합", None, "부적합없음"),
    ("19", "계측기 교정 성적서", "필수", "05교정", None, "없음"),
    ("20", "도장 검사 기록", "선택", "05도장검사", "P90", "공정없음"),
    ("21", "Transfer forms(공장 사이 이송 양식)", "선택", "사람", None, "없음"),
    ("22", "Release Note·Packing List", "선택", "사람", None, "없음"),
]
# `DBT-PV-UNIT`: 순번 02의 양식 이름을 U-1 또는 U-2(Partial)로 바꾸고 순번 14의 요구를 `필수`로 둔 것 말고는 `DBT-HRSG-UNIT`과 같다.
_PV_SECS = [
    (no, name.replace("양식 P-4 Partial Data Report 등", "양식 U-1 또는 U-2(Partial) 등") if no == "02" else name,
     "필수" if no == "14" else req, src, flt, na)
    for no, name, req, src, flt, na in _HRSG_SECS
]
# (템플릿코드, 이름, 개정, 적용 규칙, 시행일, 목차). 시행일·승인은 `DBT-HRSG-UNIT`만 설계서가 적었다(2026-03-02, 강태민).
# `DBT-PV-UNIT`은 적용 규칙이 없고 시행일·승인자를 적지 않아 같은 값으로 두었다(정함).
TEMPLATES = [
    ("DBT-HRSG-UNIT", "HRSG 압력부 호기 데이터북", 1, "HRS-", date(2026, 3, 2), _HRSG_SECS),
    ("DBT-PV-UNIT", "압력용기 데이터북", 0, None, date(2026, 3, 2), _PV_SECS),
]
APPROVER_EMP_NO = "090014"  # 강태민(품질책임자). 승인자 칸은 작업자 키가 아니라 그 사람의 관리 화면 계정(사용자 키)이다(06-07, tmpl_services)


def _param_desc(*tpls: str) -> str:
    names: list[str] = []
    for t in tpls:
        for n in re.findall(r"\{(\w+)\}", t):
            if n not in names:
                names.append(n)
    return ", ".join(f"{{{n}}} {PARAMS[n]}" for n in names)


def _seed_codes(s) -> None:
    add_majors(s, MAJORS, extra_cols=EXTRA_COLS)


def _seed_env(s) -> None:
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, ENV_NODE, key, name, vt, val, description=desc, owner_doc=DOC, sort_order=800 + i)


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
    # 사용자 계정 seed(md s310_accounts, ORDER 310)가 먼저 돈다. 계정이 없으면 승인자를 비운다
    approver = s.scalar(select(SyUser.user_seq).join(MdWorker, MdWorker.worker_seq == SyUser.worker_seq)
                        .where(MdWorker.emp_no == APPROVER_EMP_NO, SyUser.is_deleted == False).order_by(SyUser.user_seq))  # noqa: E712
    for tmpl_cd, name, rev, prefix, eff, secs in TEMPLATES:
        tpl = s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == tmpl_cd, DbTmpl.rev_no == rev)).first()
        if tpl is not None:
            continue  # 화면(06-07)에서 고친 템플릿을 seed가 덮지 않는다
        tpl = DbTmpl(tmpl_cd=tmpl_cd, tmpl_name=name, rev_no=rev, rev_status=code("1510", "유효", session=s), apply_pjt_prefix=prefix,
                     effective_date=eff, approved_by=approver,
                     approved_at=datetime(eff.year, eff.month, eff.day) if approver else None,
                     remark="견본(3.3절). 목차의 순서와 이름은 노트의 보존 기록과 [설계 제안] 목차를 합쳐 정했다")
        s.add(tpl)
        s.flush()
        for i, (no, sec_name, req, src, flt, na) in enumerate(secs, start=1):
            s.add(DbTmplSec(tmpl_seq=tpl.tmpl_seq, sec_no=no, sec_name=sec_name, req_kind=code("6511", req, session=s),
                            src_kind=code("6513", src, session=s), src_filter=flt, na_rule=na, print_order=i * 10))
        s.flush()


def run(s):
    _seed_codes(s)
    _seed_env(s)
    _seed_menu(s)
    _seed_auth(s)
    _seed_rules(s)
    _seed_templates(s)
    # 4.6절: `TR.INDEX.SYNC` 간격 5분(선행 없음), `RP.DAILY` 매일 05:30(선행 넷, 01 4.8절 표와 같다). 알림 `NT.DAILY`의 선행에는 01 seed가
    # 이미 `RP.DAILY`를 넣어 두었다.
    add_job(s, "계보 색인 증분", "TR.INDEX.SYNC", "간격", interval_min=5, owner_doc=DOC)
    add_job(s, "현황 집계·색인 대조·데이터북", "RP.DAILY", "매일", run_time=time(5, 30),
            prereq=["WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY"], owner_doc=DOC)
