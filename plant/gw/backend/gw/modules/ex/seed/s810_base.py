"""04 환경설정(`ex.`, 3.2절)·화면 04-01~04-05(2절)·화면 권한(8.1절)·기능 권한(8.2절).

- 04-01·04-04·04-05는 묶음 `SY-ERPMAP`, 04-02는 `SY-SLIPFLD`(묶음 권한은 01 `s120_groups`의 8.1절 표 그대로). 04-03은 `all_staff`다.
- 8.1절 화면 예외(04-04·04-05의 SYSADMIN `r`)와 8.2절 기능은 `sy/seed/s900_cross_auth.py`도 넣는다. 같은 값이라 겹쳐도 그대로다.
- 로그인 뒤 돌아갈 경로 `/approval/compose/erp/`는 01 `acct.login_next_prefixes`의 기본값에 이미 있다(3.5절).
"""

from __future__ import annotations

from ...sy.seed.s110_menus import add_program
from ...sy.seed.s120_groups import add_func, grant_except, grant_func
from ...sy.seed.s140_env import add_env

ORDER = 810
NODE = "ERP 연동"

# (키, 환경설정명, 값, 뜻) — 3.2절 표 그대로(형식은 모두 숫자)
ENV = [
    ("ex.compose_valid_min", "작성 화면 유효시간(분)", "30", "작성 건의 유효 시각 = 받은 시각 + 이 값. ERP의 `결재 작성 화면 유효시간`과 같은 값"),
    ("ex.submit_margin_min", "상신 마감 여유(분)", "2", "유효 시각 − 이 값이 지나면 상신을 막는다"),
    ("ex.open_deny_max", "다른 사람이 연 횟수 한도", "3", "기안자가 아닌 사람이 이 횟수만큼 주소를 열면 그 토큰을 폐기한다"),
    ("ex.open_rate_per_min", "주소 열기 요청 한도(분당, 접속 IP마다)", "10", "넘으면 429. 토큰 넘겨짚기 막기"),
    ("ex.open_burst_count", "열기 실패 반복 경고(10분 건수)", "20", "같은 접속 IP의 `주소오류`·`토큰불일치`가 10분 안에 이 수를 넘으면 `EX-OPEN-BURST`"),
    ("ex.notify_warn_min", "ERP 통지 대기 표시 기준(분)", "10", "보낸 이벤트가 이 시간 넘게 `대기`면 03-04에 \"ERP 통지 대기\""),
    ("ex.fail_open_hours", "확정 실패 미해결 경고(시간)", "24", "마지막 회신이 `확정실패`인 채 이 시간이 지나면 `EX.DAILY`가 다시 알린다"),
    ("ex.expired_body_keep_days", "끝난 작성 건의 본문 보관(일)", "7", "만료·취소된 작성 건의 본문 사본과 ERP 첨부 사본을 이 날이 지나면 비운다"),
    ("ex.body_max_kb", "IF-GW-02 본문 최대 크기(KB)", "1024", "넘으면 422 `본문형식`"),
    ("ex.spec_row_max", "연동 명세표 최대 행", "500", "일반 양식(`fm.spec_row_max` 100)보다 크게 둔다"),
    ("ex.attach_max_files", "연동 첨부 최대 파일 수", "20", "넘으면 422 `첨부형식`"),
]

# (화면 ID, 이름, 묶음, 종류, all_staff, 주소(약칭 또는 api_prefix), 화면 앱 경로) — 2절 표
PROGRAMS = [
    ("04-01", "ERP연동문서매핑", "SY-ERPMAP", "입력", False, "ex", None),
    ("04-02", "전표필드연동정의", "SY-SLIPFLD", "입력", False, "ex", None),
    ("04-03", "연동 작성 화면 열기", None, "처리", True, "ex/compose", "/approval/compose/erp"),
    ("04-04", "연동문서이력조회", "SY-ERPMAP", "조회", False, "ex", None),
    # 2절의 "조회·처리"는 종류 넷(입력·조회·처리·설정) 중 `처리`(01-21과 같다)
    ("04-05", "연동작성건조회", "SY-ERPMAP", "처리", False, "ex", None),
]

FUNCS = [
    ("EX.MAP.EDIT", "연동 문서 매핑·필드 정의 저장, 사용 켜기·끄기", "04-01", ["APPRADMIN"]),
    ("EX.DRAFT.CANCEL", "연동 작성 건 취소", "04-05", ["APPRADMIN"]),
    ("EX.EXPORT", "연동문서이력조회·연동작성건조회 엑셀", "04-04", ["APPRADMIN", "AUDIT"]),
]


def run(s):
    for i, (key, name, value, desc) in enumerate(ENV, start=1):
        add_env(s, NODE, key, name, "number", value, description=desc, owner_doc="04", sort_order=i)
    for pid, name, menu, kind, all_staff, module, route in PROGRAMS:
        add_program(s, pid, name, menu, kind, all_staff=all_staff, owner_doc="04", route=route,
                    module=None if all_staff else module, api_prefix=module if all_staff else None)
    grant_except(s, "04-04", "r", group_cd="SYSADMIN")  # 제목 열 없음(API가 열을 싣지 않는다)
    grant_except(s, "04-05", "r", group_cd="SYSADMIN")  # 접속 IP 열 없음
    for cd, name, pid, groups in FUNCS:
        add_func(s, cd, name, "04", program_id=pid)
        for g in groups:
            grant_func(s, g, cd)
