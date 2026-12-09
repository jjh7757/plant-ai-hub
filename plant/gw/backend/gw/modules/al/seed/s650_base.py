"""결재선 쪽 환경설정(`al.`)·화면(02-03~02-08)·기능 권한(`AL.`) (그룹웨어 02 2절, 3.2절, 8.1·8.2절).

- 02-03·04·05·08은 묶음 `SY-ORGFORM`(묶음 값은 01 `s120_groups`가 이미 넣었다). 02-06 부재설정과 02-07 결재선 지정은 메뉴 밖의 `all_staff`다.
  02-07은 03 작성 화면이 띄우는 창이라 `route`는 자리 값이다. 2차 화면 02-09(본문틀편집)는 넣지 않는다.
- 8.1절 화면 예외: 02-05는 SYSADMIN `-`(개인 사정이 보인다).
- 순서: 이 파일은 fm의 seed(코드 600, 양식 610·620) 뒤에 돈다(ORDER 650).
"""

from __future__ import annotations

from ...sy.seed.s110_menus import add_program
from ...sy.seed.s120_groups import add_func, grant_except, grant_func
from ...sy.seed.s140_env import add_env
from ...sy.services import code

ORDER = 650
NODE = "양식·결재선"

# 3.2절 `al.` 열한 개 (키, 환경설정명, 형식, 기본값(코드는 아래에서 풀음), 뜻)
ENV = [
    ("al.max_approval_steps", "결재 칸 최대 수", "number", "8", "기안 칸은 세지 않는다(7.3절)"),
    ("al.max_line_steps", "결재·협조 칸 합 최대", "number", "12", ""),
    ("al.max_receivers", "수신 최대(사람·부서)", "number", "50", "부서는 하나로 센다"),
    ("al.max_viewers", "열람 최대(사람)", "number", "50", ""),
    ("al.fav_max", "개인 즐겨찾는 결재선 최대", "number", "20", ""),
    ("al.absence_max_days", "본인 부재 설정 최대 일수", "number", "30", "넘으면 결재관리자가 02-05에서 설정한다(장기 출장·병가)"),
    ("al.absence_backdate", "본인이 지난 날부터 부재를 시작할 수 있음", "check", "0",
     "본인은 오늘 이후만. 결재관리자는 오늘부터 가능(지난 날은 누구도 안 됨, 7.6절)"),
    ("al.delegate_min_duty", "대결자 최소 직책", "code", "파트장", "7.6절. 이보다 낮으면 본인 설정은 막고 결재관리자 설정은 경고"),
    ("al.reg_need_doc", "전결 규정 확정에 근거 결재 문서 필요", "check", "1", "7.5절"),
    ("al.reg_min_lead_days", "전결 규정 적용 시작일까지의 최소 일수", "number", "1", "확정일 + 1일 이후만. 소급 적용을 막는다"),
    ("al.check_notify", "점검 항목이 생기면 결재관리자에게 알림", "check", "1", "7.9절"),
]

# (화면 ID, 이름, 묶음, 종류, all_staff, 주소 약칭(모듈) | 전체 주소 앞부분, 화면 앱 경로)
PROGRAMS = [
    ("02-03", "결재선규칙", "SY-ORGFORM", "입력", False, "al", None),
    ("02-04", "전결규정", "SY-ORGFORM", "입력", False, "al", None),
    ("02-05", "부재관리", "SY-ORGFORM", "입력", False, "al", None),
    ("02-06", "부재설정", None, "입력", True, "al/my-absences", "/approval/settings/absence"),
    ("02-07", "결재선 지정", None, "처리", True, "al/line", "/approval/compose/line"),
    ("02-08", "결재선점검현황", "SY-ORGFORM", "처리", False, "al", None),  # 2절의 "조회·처리"는 종류 넷 중 `처리`
]

# 8.2절 `AL.` 기능: (기능코드, 이름, 화면, 부여 그룹)
FUNCS = [
    ("AL.REG.CONFIRM", "전결 규정 확정·확정 취소", "02-04", ["APPRADMIN"]),
    ("AL.ABSENCE.OTHERS", "다른 사람의 부재 설정·바꿈·취소", "02-05", ["APPRADMIN"]),
    ("AL.CHECK.CLOSE", "점검 항목 처리됨·무시", "02-08", ["APPRADMIN"]),
]


def run(s):
    for i, (key, name, typ, value, desc) in enumerate(ENV, start=6):  # fm. 다섯 다음 순서
        if typ == "code":
            value = code("2005", value, session=s)  # 직책 이름 → ERP 2005 코드값
        add_env(s, NODE, key, name, typ, value, description=desc, owner_doc="02", sort_order=i)
    for pid, name, menu, kind, all_staff, module, route in PROGRAMS:
        add_program(s, pid, name, menu, kind, all_staff=all_staff, owner_doc="02", route=route,
                    module=None if all_staff else module, api_prefix=module if all_staff else None)
    grant_except(s, "02-05", "-", group_cd="SYSADMIN")
    for cd, name, pid, groups in FUNCS:
        add_func(s, cd, name, "02", program_id=pid)
        for g in groups:
            grant_func(s, g, cd)
