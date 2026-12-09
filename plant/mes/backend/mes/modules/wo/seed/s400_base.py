"""02 작업지시의 기준 seed — 코드(3.1절), 환경설정(3.2절), 화면(2절)과 프로세스 메뉴 그림(4.1절), 기능 권한(8.2절),
화면 예외(8.1절), 공정별 배분 가능 워크센터(3.3절), 예약 작업(4.6절).

- 채번 규칙은 넣지 않는다: 02는 번호를 새로 만들지 않는다(3.4절).
- 알림 규칙(7.12절)은 알림 엔진이 있는 `nt` seed 몫이다. 규칙코드: WO-RECEIVED, WO-DISPATCHED, WO-CHANGED, WO-STOPPED,
  WO-CANCELED, WO-CANCEL-REJECTED, WO-REWORK, WO-ASSIGN-BLOCKED, WO-NOT-DISPATCHED, WO-LATE, WO-ASSIGN-QUAL.
- 시연 자료(작업지시·배정 등)는 넣지 않는다.
"""

from __future__ import annotations

from datetime import time

from sqlalchemy import select

from mes.modules.md.models import MdProc, MdWorkcenter
from mes.modules.sy.seed.s100_codes import add_majors
from mes.modules.sy.seed.s110_menus import add_menu_item, add_program
from mes.modules.sy.seed.s120_groups import _folder_groups, add_func, grant_except, grant_func
from mes.modules.sy.seed.s140_env import add_env
from mes.modules.sy.seed.s160_jobs import add_job
from mes.modules.wo.models import WoProcWc

ORDER = 400

DOC = "02"
FOLDER = "[MES] 현장공정"

# 3.1절 표: (대분류, 이름, [소분류], 고정, 담당 문서). 소분류 코드 = 대분류 + 표의 순서 3자리
MAJORS = [
    ("2501", "작업지시상태", ["접수", "배분", "진행", "공정완료", "완료", "취소"], True, DOC),
    ("2502", "작업지시이력사건", ["수신작성", "재작업수신", "수신변경", "수신완료", "수신완료되돌림", "수신취소", "수신중단",
                          "수신중단취소", "배분", "배분변경", "배분취소", "시작", "시작취소", "공정완료", "공정완료취소"], True, DOC),
    ("2503", "수신구분", ["작성", "재작업지시", "변경", "완료", "완료되돌림", "취소", "중단", "중단취소", "같음"], True, DOC),
    ("2504", "수신처리결과", ["반영", "경고", "무시", "거부", "보류"], True, DOC),
    ("2505", "조업계획", ["주간", "야간", "주야"], True, DOC),
    ("2506", "배정역할", ["작업자", "용접사", "검사원", "보조"], True, DOC),
    ("2507", "자격확인결과", ["허용", "경고", "차단"], True, DOC),
    ("2508", "배정상태", ["배정", "자격만료", "해제"], True, DOC),
    ("2509", "배분동작", ["배분", "변경", "순서변경", "배분취소"], True, DOC),
    ("2510", "늦음구분", ["정상", "시작늦음", "종료늦음"], True, DOC),
    ("2511", "자격확인계기", ["배정", "일정변경", "작업반변경", "매일재확인"], True, DOC),
]

# 3.2절 표: (키, 환경설정명, 형식, 기본값, 뜻). 노드는 모두 `현장공정`
ENV_NODE = "현장공정"
ENVS = [
    ("wo.pop_lookahead_days", "POP 작업 목록에 미리 보일 일수", "number", "7", "예정 시작일이 기준일 + n일 안인 배분 건을 보인다(7.9절)"),
    ("wo.board_days", "작업지시관리 기본 표시 일수", "number", "14", "02-03 조회조건 기본값"),
    ("wo.dispatch_lead_days", "미배분 경고 앞 일수", "number", "3", "ERP 작업예정일 − n일이 지나도 `접수`면 `WO-NOT-DISPATCHED`"),
    ("wo.weld_proc_cds", "용접사 자격 검사를 하는 공정", "text", "P50",
     "공정코드 쉼표. 이 공정의 작업지시에 역할 `용접사`를 배정하면 `welder_check`를 부른다. 가용접을 하는 조립(P40)도 넣을 수 있다"),
    ("wo.qual_warn_in_period", "예정 기간 안 만료 경고", "check", "1", "예정 종료일 기준으로 만료면 `경고`(7.8절)"),
    ("wo.sort_gap", "작업 순서 간격", "number", "10", "순서를 다시 매길 때 10, 20, 30 …"),
    ("wo.log_years", "수신·배분·자격 확인 기록 보관(년)", "number", "10", "제작 기록의 보존 기간(01 `att.retain_years`)과 같게"),
]

# 2절 표: (화면 ID, 화면 이름, 폴더, 종류, 차수).
# 종류: 설계서는 `조회·처리`처럼 둘을 쓰기도 하고 `출력`을 쓰지만 01 `1528 화면종류`는 입력·조회·처리·설정·POP뿐이다.
# 01 seed가 `조회·처리`(01-32)를 `처리`로 둔 것에 맞춰 처리가 있으면 `처리`, `조회·입력`은 `입력`, `출력`은 `조회`로 둔다.
# 02-08은 메뉴에 넣지 않는 출력 양식이지만 권한을 폴더(현장공정)의 `출력` 권한에서 받으므로 폴더에 둔다(2절 끝 글).
PROGRAMS = [
    ("02-01", "작업지시접수", FOLDER, "처리", 1),
    ("02-02", "작업지시배분", FOLDER, "처리", 1),
    ("02-03", "작업지시관리", FOLDER, "처리", 1),
    ("02-04", "작업지시조회", FOLDER, "조회", 1),
    ("02-05", "작업지시진행조회", FOLDER, "조회", 1),
    ("02-06", "작업지시이력조회", FOLDER, "조회", 1),
    ("02-07", "공정별배분워크센터등록", FOLDER, "입력", 1),
    ("02-08", "작업지시목록", FOLDER, "조회", 1),
    ("02-09", "작업반일정표", FOLDER, "입력", 2),
]

# 4.1절 그림. (표시명, 종류, 화면 ID, x, y, 화살표가 가는 요소들의 표시명)
# 03이 같은 폴더에 POP 작업진행·공정실적 쪽을 이어 붙인다(`pp/seed/s500_base.py`, 02-03에서 P03-01로).
FIG = [
    ("ERP 작업지시 수신(IF-MES-02)", "연결", None, 0, 0, ["02-01 작업지시접수"]),
    ("ERP 재작업지시 수신(IF-MES-08)", "연결", None, 0, 80, ["02-01 작업지시접수"]),
    ("02-01 작업지시접수", "화면", "02-01", 200, 40, ["02-02 작업지시배분"]),
    ("02-07 공정별배분워크센터등록", "화면", "02-07", 200, 140, ["02-02 작업지시배분"]),
    ("02-02 작업지시배분", "화면", "02-02", 400, 40, ["02-03 작업지시관리", "용접 자격 확인(04 welder_check)"]),
    ("용접 자격 확인(04 welder_check)", "판단", None, 400, 140, []),
    ("02-03 작업지시관리", "화면", "02-03", 600, 40, []),
    ("02-04 작업지시조회", "화면", "02-04", 200, 300, []),
    ("02-05 작업지시진행조회", "화면", "02-05", 200, 380, []),
    ("02-06 작업지시이력조회", "화면", "02-06", 200, 460, []),
    ("02-09 작업반일정표", "화면", "02-09", 200, 540, []),
]

# 8.2절: (기능코드, 기능명, 구분, 화면, [부여 그룹], 행 조건)
FUNCS = [
    ("WO.DISPATCH", "작업지시 배분·배분변경·배분취소", "SCR", "02-02", ["PRODCTL"], "데이터 권한의 공장"),
    ("WO.ASSIGN", "배정 인원 넣기·해제·자격 다시 확인", "SCR", "02-02", ["PRODCTL", "FOREMAN"],
     "FOREMAN은 자기가 반장인 작업반(md_crew.leader_worker_seq)에 배분된 작업지시만"),
    ("WO.SEQ", "작업 순서 바꾸기", "SCR", "02-03", ["PRODCTL", "FOREMAN"], "FOREMAN은 자기가 반장인 작업반만"),
    ("WO.PROC_WC", "공정별 배분 워크센터 저장", "SCR", "02-07", ["PRODCTL"], None),
]

# 3.3절 표: (공정, 워크센터, ERP 등록, 비고). 공정·워크센터는 01 기준정보(수신본)에서 코드로 찾는다.
PROC_WCS = [
    ("P10", "WC110", True, None), ("P20", "WC120", True, None), ("P30", "WC130", True, None), ("P40", "WC140", True, None),
    ("P50", "WC150", True, None),
    ("P50", "WC151", False, "2026-12-17 오세훈 등록. 헤더 용접 자격자 배치, 1작업장 부하 분산"),
    ("P60", "WC160", True, None), ("P70", "WC170", True, None), ("P80", "WC180", True, None), ("P90", "WC190", True, None),
]


def _seed_menu(s) -> None:
    for pid, name, folder, kind, phase in PROGRAMS:
        add_program(s, pid, name, folder, kind, phase, module="wo", owner_doc=DOC)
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
    # 8.1절 화면 예외(그룹 예외). 02-02·02-01~05·02-08·02-09는 폴더 값 그대로라 행이 없다.
    grant_except(s, "02-07", "RW", group_cd="PRODCTL")  # 02-07: PRODCTL RW, 폴더에 권한이 있는 다른 그룹은 r
    for g in _folder_groups(s, "02-07"):
        if g != "PRODCTL":
            grant_except(s, "02-07", "r", group_cd=g)
    grant_except(s, "02-06", "r", group_cd="AUDIT")  # 02-06: AUDIT r을 더한다


def _seed_proc_wc(s) -> None:
    procs = {p.proc_cd: p.proc_seq for p in s.scalars(select(MdProc))}
    wcs = {w.wc_cd: w for w in s.scalars(select(MdWorkcenter))}
    for i, (proc_cd, wc_cd, is_erp, reason) in enumerate(PROC_WCS, start=1):
        wc, ps = wcs.get(wc_cd), procs.get(proc_cd)
        if wc is None or ps is None:  # 기준정보 견본(01 200대 seed)이 없는 환경
            continue
        row = s.scalars(select(WoProcWc).where(WoProcWc.plant_seq == wc.plant_seq, WoProcWc.proc_seq == ps,
                                               WoProcWc.wc_seq == wc.wc_seq)).first()
        if row is None:
            s.add(WoProcWc(plant_seq=wc.plant_seq, proc_seq=ps, wc_seq=wc.wc_seq, is_erp=is_erp, sort_no=i * 10,
                           use_yn=True, reason=reason))
    s.flush()


def run(s):
    add_majors(s, MAJORS)
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, ENV_NODE, key, name, vt, val, description=desc, owner_doc=DOC, sort_order=100 + i)
    _seed_menu(s)
    _seed_auth(s)
    _seed_proc_wc(s)
    # 4.6절: 05:20 매일, 선행 `WD.QUAL.DAILY`(04). `NT.DAILY`의 선행에는 01 seed가 이미 `WO.DAILY`를 넣어 두었다.
    add_job(s, "배정 용접사 자격 재확인", "WO.DAILY", "매일", run_time=time(5, 20), prereq=["WD.QUAL.DAILY"], owner_doc=DOC)
