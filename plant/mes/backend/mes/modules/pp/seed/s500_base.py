"""03 POP 실적·자재의 기준 seed — 코드(3.1절), 환경설정(3.2절), 화면(2절)과 프로세스 메뉴 그림(4.1절), 기능 권한(8.2절),
화면 예외(8.1절), 공정별 패널(3.3절), 예약 작업(4.8절).

- 채번 규칙 4개(PP_RESULT·MT_IDTAG·MT_PIECE·MT_PROD_LOT)는 01 seed(`s130_numbering`)에 이미 있다. 값은 3.4절과 같다.
- 알림 규칙(7.20절)은 알림 엔진이 있는 `nt` seed 몫이다. 규칙코드: PP-CALL, PP-CALL-ESC, PP-AUTO-CLOSED, PP-FORCE-CLOSED,
  PP-STOP-LONG, PP-UNCONFIRMED, MT-ISSUE-RECV, MT-ISSUE-CANCELED, MT-HEAT-MISMATCH, MT-RECV-WAIT.
- 시연 자료(실적·식별표·투입 등)는 넣지 않는다.
- 관리 화면의 `module`: 03-01~03-05·03-12는 `pp`, 03-06~03-11은 `mt`(구현 안내 2절).
"""

from __future__ import annotations

from sqlalchemy import select

from mes.modules.md.models import MdPlant, MdProc
from mes.modules.pp.models import PpPanelMap
from mes.modules.sy.models import SyProcMenuItem
from mes.modules.sy.seed.s100_codes import add_majors
from mes.modules.sy.seed.s110_menus import add_menu_item, add_program, link_serls, proc_menu
from mes.modules.sy.seed.s120_groups import _folder_groups, add_func, grant_except, grant_func
from mes.modules.sy.seed.s140_env import add_env
from mes.modules.sy.seed.s160_jobs import add_job
from plant_common.codes import code

ORDER = 500

DOC = "03"
WO_FOLDER = "[MES] 현장공정"
MAT_FOLDER = "[MES] 자재식별"

# 3.1절 표: (대분류, 이름, [소분류], 고정, 담당 문서)
MAJORS = [
    ("3501", "실적상태", ["작업중", "종료", "취소"], True, DOC),
    ("3502", "종료구분", ["정상", "자동종료", "강제종료"], True, DOC),
    ("3503", "작업이력구분", ["생산품목선택", "시작", "종료", "정정", "취소", "시작취소", "자동종료", "강제종료", "작업자추가", "작업자빠짐",
                         "정지시작", "정지해제", "절단", "투입", "투입취소", "공정완료", "공정완료취소", "반장확인", "확인취소", "호출",
                         "호출접수", "호출완료", "호출취소"], True, DOC),
    ("3504", "작업정지사유", ["자재대기", "검사대기", "도면·지시 확인", "공구·장비 고장", "크레인·운반 대기", "안전 조치", "회의·교육", "기타"],
     False, DOC),
    ("3505", "호출구분", ["작업", "품질", "기타"], True, DOC),
    ("3506", "호출사유", ["작업지시 확인", "인원 지원", "자재 부족·불일치", "도면·표준 문의", "검사 요청", "불량 발견", "자주검사 판단", "안전",
                      "기타"], False, DOC),
    ("3507", "호출상태", ["호출", "접수", "완료", "취소"], True, DOC),
    ("3508", "패널자리", ["작업조건", "품질검사"], True, DOC),
    ("3509", "수령상태", ["수령대기", "수령", "식별완료", "출고취소"], True, DOC),
    ("3510", "출고통지구분", ["출고", "출고취소"], True, DOC),
    ("3511", "식별표상태", ["발행", "대조완료", "불일치", "사용완료", "무효"], True, DOC),
    ("3512", "대조결과", ["일치", "불일치"], True, DOC),
    ("3513", "이기방법", ["각인", "스텐실", "마커", "꼬리표", "색구분"], False, DOC),
    ("3514", "피스상태", ["이기대기", "사용가능", "투입", "분할", "보류", "폐기"], True, DOC),
    ("3515", "투입구분", ["피스", "식별표", "생산Lot"], True, DOC),
    ("3516", "투입상태", ["투입", "취소"], True, DOC),
    ("3517", "생산Lot상태", ["생산중", "완성", "상위투입", "폐기"], True, DOC),
    ("3518", "수령구분", ["원자재", "사내제작품"], True, DOC),
]

# 추가 열(3.1절 3504·3506). 값은 소분류 순서대로 `3505 호출구분`의 코드값(7자리)이다.
# 설계서가 값을 적은 것은 3504의 `검사대기 → 품질` 하나뿐이다. 3506은 "그 구분의 것"(7.11절)이라 고른 값이다(보고에 적음).
CALL_WORK, CALL_QUALITY, CALL_ETC = "3505001", "3505002", "3505003"
EXTRA_COLS = {
    "3504": [("권하는 호출구분", "code", "3505", [None, CALL_QUALITY])],
    "3506": [("호출구분", "code", "3505", [CALL_WORK, CALL_WORK, CALL_WORK, CALL_WORK, CALL_QUALITY, CALL_QUALITY, CALL_QUALITY,
                                      CALL_ETC, CALL_ETC])],
}

# 3.2절 표: (키, 환경설정명, 형식, 기본값, 뜻). 노드는 모두 `POP실적·자재`.
# 형식 `선택(막기·경고)`는 01의 값 형식(check·number·text·code·time·secret)에 없어 `text`로 둔다.
ENV_NODE = "POP실적·자재"
ENVS = [
    ("pp.refresh_sec", "POP 갱신 주기(초)", "number", "30", "머리 띠·열린 작업·패널 상태를 다시 읽는 간격"),
    ("pp.auto_close_grace_min", "조업 끝 뒤 자동 종료까지(분)", "number", "60",
     "조업 안에서 시작한 열린 작업은 조업 종료 + 이 시간이 지나면 자동 종료(7.9절)"),
    ("pp.open_max_hours", "조업외 작업의 최대 열림(시간)", "number", "12", "조업외(잔업) 시작 작업의 자동 종료 기준(7.9절)"),
    ("pp.start_cancel_min", "시작취소 가능 시간(분)", "number", "30", "시작 뒤 이 시간 안이고 묶인 기록이 없을 때만(7.8절)"),
    ("pp.self_edit_days", "작업자 스스로 정정할 수 있는 날", "number", "0",
     "근무일 + n일. 0이면 같은 근무일. 반장 확인 뒤에는 반장만(7.8절)"),
    ("pp.call_escalate_min", "관리자호출 무응답 상향(분)", "number", "15", "접수가 없으면 생산관리에게 올린다(7.11절)"),
    ("pp.call_quality_crew", "품질 호출을 띄울 작업반", "text", "WC170-A", "작업반코드 쉼표. 검사원이 있는 작업반 단말의 POP 띠"),
    ("pp.stop_long_min", "긴 작업정지 알림(분)", "number", "60", "정지가 이 시간을 넘으면 반장에게"),
    ("pp.labor_over_ratio", "반장 확인 이상 표시 비율(위)", "number", "1.2",
     "한 사람의 하루 공수 ÷ 그날 조업시간이 이 범위 밖이면 03-03에 표시(7.10절)"),
    ("pp.labor_under_ratio", "반장 확인 이상 표시 비율(아래)", "number", "0.5",
     "한 사람의 하루 공수 ÷ 그날 조업시간이 이 범위 밖이면 03-03에 표시(7.10절)"),
    ("pp.log_years", "실적·이력·호출·정지 기록 보관(년)", "number", "10", "제작 기록의 보존 기간(01 `att.retain_years`)과 같게"),
    ("mt.verify_before_input", "용해번호 대조 전 투입 막기", "check", "1", "원자재 식별표가 `대조완료`가 아니면 투입하지 못한다(7.16절)"),
    ("mt.transfer_verify_required", "이기 확인 전 투입 막기", "check", "1", "피스가 `사용가능`(이기 확인됨)이 아니면 투입하지 못한다(7.15절)"),
    ("mt.other_wo_input", "다른 작업지시로 출고된 자재의 투입", "text", "경고",
     "막기·경고 중 하나. 같은 프로젝트·호기일 때만. 다른 프로젝트는 언제나 막는다(7.16절)"),
    ("mt.recv_wait_hours", "수령 대기 경고(시간)", "number", "24", "출고 통지를 받고 이 시간 안에 수령 확인이 없으면 `MT-RECV-WAIT`"),
    ("mt.cut_kerf_mm", "절단 여유 기본값(mm)", "number", "3", "절단 한 번에 없어지는 길이. 잔재 길이 계산의 기본값(7.15절)"),
    ("mt.label_size", "라벨 크기", "text", "100x50", "mm. 03-11"),
]

# 2절 표: (화면 ID, 화면 이름, 폴더, 종류, 차수, 주소 약칭). 종류는 02 seed와 같은 규칙으로 01 `1528`에 맞췄다.
PROGRAMS = [
    ("03-01", "공정실적조회", WO_FOLDER, "조회", 1, "pp"),
    ("03-02", "작업이력조회", WO_FOLDER, "조회", 1, "pp"),
    ("03-03", "실적확인", WO_FOLDER, "처리", 1, "pp"),
    ("03-04", "관리자호출현황", WO_FOLDER, "처리", 1, "pp"),
    ("03-05", "작업일보", WO_FOLDER, "조회", 2, "pp"),  # 03-03의 버튼(출력). 권한을 폴더에서 받는다
    ("03-06", "자재수령", MAT_FOLDER, "처리", 1, "mt"),
    ("03-07", "자재식별표", MAT_FOLDER, "처리", 1, "mt"),
    ("03-08", "절단피스조회", MAT_FOLDER, "처리", 1, "mt"),
    ("03-09", "자재투입조회", MAT_FOLDER, "조회", 1, "mt"),
    ("03-10", "생산Lot조회", MAT_FOLDER, "처리", 1, "mt"),
    ("03-11", "식별표라벨", MAT_FOLDER, "조회", 1, "mt"),  # 03-07 등의 버튼(출력). 권한을 폴더에서 받는다
    ("03-12", "공정별패널등록", WO_FOLDER, "설정", 1, "pp"),
]
# POP 화면(종류 POP, 폴더 없음, 외부접근 켬 — 01 8.1절 끝). P03-02~P03-11은 P03-01 안의 창·탭이다.
POP_PROGRAMS = [
    ("P03-01", "POP 메인"), ("P03-02", "생산품목 선택"), ("P03-03", "작업자"), ("P03-04", "작업정지"), ("P03-05", "관리자호출"),
    ("P03-06", "실적등록"), ("P03-07", "자재투입"), ("P03-08", "작업이력"), ("P03-09", "자재식별"), ("P03-10", "절단 패널"),
    ("P03-11", "실적 정정·취소"),
]

# 4.1절 그림 `[MES] 현장공정`(02가 앞부분을 놓았다). 02-03에서 P03-01로 잇고 그 뒤를 이 문서가 맡는다.
# (표시명, 종류, 화면 ID, x, y, 화살표가 가는 요소들의 표시명)
FIG_WO = [
    ("P03-01 POP 메인", "화면", "P03-01", 800, 40,
     ["P03-02 생산품목 선택", "P03-06 실적등록", "P03-03 작업자", "P03-04 작업정지", "P03-07 자재투입", "P03-05 관리자호출"]),
    ("P03-02 생산품목 선택", "화면", "P03-02", 1000, -60, []),
    ("P03-03 작업자", "화면", "P03-03", 1000, 0, []),
    ("P03-04 작업정지", "화면", "P03-04", 1000, 60, []),
    ("P03-06 실적등록", "화면", "P03-06", 1000, 120,
     ["IF-MES-03·04 → ERP 작업실적입력", "공정완료 → 02 wo_set_status", "IF-MES-05 생산입고 대상 → ERP"]),
    ("P03-07 자재투입", "화면", "P03-07", 1000, 180, ["IF-MES-06 → ERP 자재투입"]),
    ("P03-05 관리자호출", "화면", "P03-05", 1000, 240, ["03-04 관리자호출현황"]),
    ("IF-MES-03·04 → ERP 작업실적입력", "연결", None, 1200, 100, []),
    ("공정완료 → 02 wo_set_status", "연결", None, 1200, 140, []),
    ("IF-MES-05 생산입고 대상 → ERP", "연결", None, 1200, 180, []),
    ("IF-MES-06 → ERP 자재투입", "연결", None, 1200, 220, []),
    ("03-04 관리자호출현황", "화면", "03-04", 1200, 260, []),
    ("03-01 공정실적조회", "화면", "03-01", 400, 300, []),
    ("03-02 작업이력조회", "화면", "03-02", 400, 380, []),
    ("03-03 실적확인", "화면", "03-03", 400, 460, ["03-05 작업일보"]),
    ("03-05 작업일보", "화면", "03-05", 600, 460, []),
    ("03-12 공정별패널등록", "화면", "03-12", 400, 540, []),
]

# 4.1절 그림 `[MES] 자재식별`
FIG_MAT = [
    ("ERP 프로젝트자재출고(IF-MES-09)", "연결", None, 0, 0, ["03-06 자재수령"]),
    ("03-06 자재수령", "화면", "03-06", 240, 0, ["P03-09 자재식별", "03-07 자재식별표", "사내제작품 → 바로 식별완료"]),
    ("P03-09 자재식별", "화면", "P03-09", 480, -40, ["용해번호 대조"]),
    ("03-07 자재식별표", "화면", "03-07", 480, 60, ["용해번호 대조", "03-11 식별표라벨"]),
    ("용해번호 대조", "판단", None, 720, 10, ["투입 가능(일치)", "투입 막음(불일치) → 품질책임자 해제 / 05 부적합",
                                      "IF-MES-05 자재 식별 확인 → ERP"]),
    ("투입 가능(일치)", "연결", None, 960, -40, []),
    ("투입 막음(불일치) → 품질책임자 해제 / 05 부적합", "연결", None, 960, 20, []),
    ("IF-MES-05 자재 식별 확인 → ERP", "연결", None, 960, 80, []),
    ("03-11 식별표라벨", "화면", "03-11", 720, 120, []),
    ("사내제작품 → 바로 식별완료", "연결", None, 480, 160, []),
    ("용접재료 → 04-08 불출·반납 대장(투입하지 않음)", "연결", None, 720, 200, []),
    ("P03-10 절단 패널", "화면", "P03-10", 0, 320, ["이기 확인(피스·잔재)"]),
    ("이기 확인(피스·잔재)", "연결", None, 240, 320, ["03-08 절단피스조회"]),
    ("03-08 절단피스조회", "화면", "03-08", 480, 320, []),
    ("P03-07 자재투입", "화면", "P03-07", 0, 420, ["IF-MES-06 → ERP 자재투입"]),
    ("IF-MES-06 → ERP 자재투입", "연결", None, 240, 420, ["03-09 자재투입조회"]),
    ("03-09 자재투입조회", "화면", "03-09", 480, 420, ["(06) 계보 색인"]),
    ("(06) 계보 색인", "연결", None, 720, 420, []),
    ("03-10 생산Lot조회", "화면", "03-10", 0, 520, ["생산입고 대상 통지(IF-MES-05)"]),
    ("생산입고 대상 통지(IF-MES-05)", "연결", None, 240, 520, []),
]

# 8.2절: (기능코드, 기능명, 구분, 화면, [부여 그룹], 행 조건). 구분 `POP·SCR`는 설계서가 둘 다라고 한 것이다.
# 화면은 설계서가 기능과 화면을 잇지 않아(8.2절 표에 화면 칸이 없다) 5절·7절이 그 기능을 쓰는 화면으로 골랐다.
# `sy_func.func_kind`는 한 값이라 `POP·SCR`는 먼저 적힌 `POP`으로 두었다(관리 화면 버튼은 기능코드로 막으므로 동작은 같다).
FUNCS = [
    ("PP.WORK", "실적 시작·종료·작업자 넣고 빼기·작업정지·시작취소(30분 안)", "POP", "P03-06", ["WORKER", "FOREMAN", "INSPECTOR"],
     "단말의 작업반에 배분된 작업지시(02 wo_can_start)"),
    ("PP.PROC_DONE", "공정완료(양품·불량 등록)", "POP", "P03-06", ["FOREMAN", "INSPECTOR"],
     "공정완료는 반장이 정하고, 검사 공정은 검사원이 판정 끝을 정한다"),
    ("PP.EDIT.SELF", "자기가 든 실적 정정", "POP", "P03-11", ["WORKER", "FOREMAN", "INSPECTOR"],
     "근무일 + pp.self_edit_days 안, 반장 확인 전"),
    ("PP.EDIT.CREW", "작업반 실적 정정·취소·시작취소, 반장 PIN 확인", "POP", "P03-11", ["FOREMAN"], "자기가 반장인 작업반"),
    ("PP.CONFIRM", "실적 반장 확인", "POP", "03-03", ["FOREMAN", "PRODCTL"], "FOREMAN은 자기가 반장인 작업반"),
    ("PP.EDIT.ADMIN", "관리 화면 실적 정정·취소·추가", "SCR", "03-01", ["FOREMAN", "PRODCTL"],
     "FOREMAN은 자기 작업반. 작업지시가 완료인 실적은 PRODCTL만"),
    ("PP.CALL", "관리자호출", "POP", "P03-05", ["WORKER", "FOREMAN", "INSPECTOR"], None),
    ("PP.CALL.RESPOND", "관리자호출 접수·조치완료", "POP", "03-04", ["FOREMAN", "INSPECTOR", "PRODCTL"],
     "7.11절의 받는 범위. PRODCTL은 상향된 호출"),
    ("MT.RECEIVE", "자재 수령 확인·식별표 발행·라벨 출력·위치", "POP", "03-06", ["WORKER", "FOREMAN", "PRODCTL"], None),
    ("MT.HEAT.VERIFY", "용해번호 대조", "POP", "03-07", ["FOREMAN", "INSPECTOR"], None),
    ("MT.MISMATCH.RELEASE", "용해번호 불일치 해제", "SCR", "03-07", ["QAMGR"], None),
    ("MT.TAG.VOID", "식별표 무효", "SCR", "03-07", ["PRODCTL", "QAMGR"], "피스·투입이 없을 때"),
    ("MT.CUT", "절단·피스·이기 기록", "POP", "P03-10", ["WORKER", "FOREMAN"], None),
    ("MT.TRANSFER.VERIFY", "이기 확인", "POP", "03-08", ["FOREMAN", "INSPECTOR"], "이기한 사람이 아님"),
    ("MT.INPUT", "자재투입·투입 취소", "POP", "P03-07", ["WORKER", "FOREMAN", "INSPECTOR"],
     "투입 취소는 같은 근무일의 자기 투입, 그 밖은 FOREMAN"),
    ("MT.PIECE.SCRAP", "피스 폐기", "SCR", "03-08", ["FOREMAN", "PRODCTL"], "투입되지 않은 피스"),
    ("MT.LOT.SPLIT", "생산 Lot 나누기, 생산입고 대상 다시 보내기", "SCR", "03-10", ["PRODCTL"], None),
    ("PP.PANEL.SET", "공정별 패널 저장", "SCR", "03-12", ["SYSADMIN"], None),
]

# 3.3절 표: (공정, ⑥ 작업조건 패널(없으면 None), 담당, ⑦ 품질검사 패널, 담당)
PANELS = [
    ("P10", "PP_CUT", "03"), ("P20", None, None), ("P30", None, None), ("P40", None, None), ("P50", "WD_WELD", "04"),
    ("P60", "HT_PWHT", "04"), ("P70", "QI_NDE", "05"), ("P80", "QI_HYDRO", "05"), ("P90", None, None),
]
QUALITY_PANEL = ("QI_POINT", "05")  # ⑦은 모든 공정에서 05의 QI_POINT


def _seed_menu(s) -> None:
    for pid, name, folder, kind, phase, module in PROGRAMS:
        add_program(s, pid, name, folder, kind, phase, module=module, owner_doc=DOC)
    for pid, name in POP_PROGRAMS:
        add_program(s, pid, name, None, "POP", 1, owner_doc=DOC)  # ext_access 기본 참
    for menu, fig in ((WO_FOLDER, FIG_WO), (MAT_FOLDER, FIG_MAT)):
        for disp, kind, pid, x, y, _links in fig:
            add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, x=x, y=y)
        for disp, kind, pid, x, y, links in fig:
            if links:
                add_menu_item(s, menu, disp, program_id=pid, elem_kind=kind, x=x, y=y, links=links)
    # 02-03 → P03-01: 02가 놓은 02-03 요소에 화살표를 더한다(이미 있는 화살표는 지키고 한 번만 더한다)
    m = proc_menu(s, WO_FOLDER)
    it = s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq,
                                                SyProcMenuItem.disp_name == "02-03 작업지시관리")).first()
    if it is not None:
        target = s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq,
                                                        SyProcMenuItem.disp_name == "P03-01 POP 메인")).one()
        if target.serl not in link_serls(it.link_to_serl):
            add_menu_item(s, WO_FOLDER, it.disp_name, program_id="02-03", elem_kind=it.elem_kind, x=it.pos_x, y=it.pos_y,
                          links=[*link_serls(it.link_to_serl), target.serl])


def _seed_auth(s) -> None:
    for cd, name, kind, pid, groups, remark in FUNCS:
        add_func(s, cd, name, kind, DOC, program_id=pid, remark=remark)
        for g in groups:
            grant_func(s, g, cd)
    # 8.1절 화면 예외(그룹 예외). 03-01·03-05·03-06·03-09~03-11은 폴더 값이라 행이 없다.
    for g in _folder_groups(s, "03-03"):  # 03-03: 폴더 값(PRODCTL·FOREMAN RW), 폴더에 권한이 있는 다른 그룹은 r
        if g not in ("PRODCTL", "FOREMAN"):
            grant_except(s, "03-03", "r", group_cd=g)
    grant_except(s, "03-04", "RW", group_cd="INSPECTOR")
    for pid in ("03-07", "03-08"):
        grant_except(s, pid, "RW", group_cd="INSPECTOR")
        grant_except(s, pid, "RW", group_cd="QAMGR")
    grant_except(s, "03-02", "r", group_cd="AUDIT")
    grant_except(s, "03-12", "RW", group_cd="SYSADMIN")  # 03-12: SYSADMIN RW, 폴더에 권한이 있는 다른 그룹은 r
    for g in _folder_groups(s, "03-12"):
        if g != "SYSADMIN":
            grant_except(s, "03-12", "r", group_cd=g)


def _seed_panels(s) -> None:
    procs = {p.proc_cd: p.proc_seq for p in s.scalars(select(MdProc))}
    slot_work, slot_quality = code("3508", "작업조건", session=s), code("3508", "품질검사", session=s)
    for plant in s.scalars(select(MdPlant).where(MdPlant.use_yn == True)):  # noqa: E712
        for proc_cd, work_panel, work_doc in PANELS:
            ps = procs.get(proc_cd)
            if ps is None:
                continue
            rows = [(slot_work, work_panel, work_doc), (slot_quality, *QUALITY_PANEL)]
            for slot, panel_cd, owner in rows:
                if panel_cd is None:
                    continue
                exists = s.scalars(select(PpPanelMap).where(PpPanelMap.plant_seq == plant.plant_seq,
                                                            PpPanelMap.proc_seq == ps, PpPanelMap.slot == slot,
                                                            PpPanelMap.use_yn == True)).first()  # noqa: E712
                if exists is None:
                    s.add(PpPanelMap(plant_seq=plant.plant_seq, proc_seq=ps, slot=slot, panel_cd=panel_cd,
                                     owner_doc=owner, sort_no=0, use_yn=True))
    s.flush()


def run(s):
    add_majors(s, MAJORS, extra_cols=EXTRA_COLS)
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, ENV_NODE, key, name, vt, val, description=desc, owner_doc=DOC, sort_order=200 + i)
    _seed_menu(s)
    _seed_auth(s)
    _seed_panels(s)
    # 4.8절: 아침 배치에 들지 않는 간격 작업
    add_job(s, "열린 작업 자동 종료", "PP.OPEN.CLOSE", "간격", interval_min=10, owner_doc=DOC)
    add_job(s, "현장 감시", "PP.WATCH", "간격", interval_min=1, owner_doc=DOC)
