"""양식 쪽 환경설정(`fm.`)·화면(02-01·02-02)·기능 권한(`FM.`) (그룹웨어 02 2절, 3.2절, 8.1·8.2절).

- 02-01·02-02는 묶음 `SY-ORGFORM`에 넣고 표시 자리만 전자결재 왼쪽 메뉴다(`route`가 `/approval/settings/…`, 2절).
  묶음 값(GENERAL —, APPRADMIN RW, SYSADMIN r, AUDIT R)은 01의 `s120_groups`가 이미 넣었다.
- 8.1절 화면 예외: 02-02는 SYSADMIN `-`(01 `s900_cross_auth`와 같은 행이라 값이 같다).
- 직인(`FM.SEAL.*`) 기능은 화면 권한 표에 있어 행만 넣는다. 직인 처리·seed는 다음 단계다.
"""

from __future__ import annotations

from ...sy.seed.s110_menus import add_program
from ...sy.seed.s120_groups import add_func, grant_except, grant_func
from ...sy.seed.s140_env import add_env

ORDER = 610
NODE = "양식·결재선"

# 3.2절 (키, 환경설정명, 형식, 기본값, 뜻) — `fm.` 다섯
ENV = [
    ("fm.no_head_pattern", "번호 머리 형식", "text", "^[A-Z0-9]{2,10}$", "영문 대문자·숫자 2~10자(01 7.10절 `(P)` 규칙)"),
    ("fm.quick_max", "개인 자주 쓰는 양식 최대", "number", "8", "결재 진행 현황 오른쪽 위 버튼 수"),
    ("fm.body_html_max_kb", "자유 본문 최대 크기(KB)", "number", "200", "7.2절"),
    ("fm.spec_row_max", "명세표 최대 행(일반 양식)", "number", "100", "본문 틀 조각마다 더 작게 둘 수 있다"),
    ("fm.seal_reason_required", "직인 사용 사유 필수", "check", "1", "7.10절"),
]

# 8.2절 `FM.` 기능: (기능코드, 이름, 화면, 부여 그룹)
FUNCS = [
    ("FM.FORM.NOHEAD", "번호 머리 바꾸기", "02-01", ["APPRADMIN"]),
    ("FM.SEAL.MANAGE", "직인 이미지 바꾸기, 허용 대상 바꾸기, 사용 중지", "02-02", ["APPRADMIN"]),
    ("FM.SEAL.EXPORT", "직인 사용 기록 엑셀", "02-02", ["AUDIT"]),
]


def run(s):
    for i, (key, name, typ, value, desc) in enumerate(ENV, start=1):
        add_env(s, NODE, key, name, typ, value, description=desc, owner_doc="02", sort_order=i)
    add_program(s, "02-01", "양식관리", "SY-ORGFORM", "입력", module="fm", owner_doc="02", route="/approval/settings/forms")
    add_program(s, "02-02", "직인관리", "SY-ORGFORM", "입력", module="fm", owner_doc="02", route="/approval/settings/seals")
    grant_except(s, "02-02", "-", group_cd="SYSADMIN")
    for cd, name, pid, groups in FUNCS:
        add_func(s, cd, name, "02", program_id=pid)
        for g in groups:
            grant_func(s, g, cd)
