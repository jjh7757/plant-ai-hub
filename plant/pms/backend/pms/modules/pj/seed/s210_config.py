"""02의 시스템 설정 7개 (PMS 02 3.2절 표). `owner_doc`은 `02`다.

숫자의 최소·최대는 설계서에 없어 이 파일이 정했다(02 12절). 묶음 이름은 설정 화면 왼쪽 트리의 `프로젝트와 일정`이다.
"""

from __future__ import annotations

from pms.modules.sy.seed.s130_config import add_config

ORDER = 210

GROUP = "프로젝트와 일정"

# (키, 설정명, 형식, seed 값, 최소, 최대, 설명)
CONFIGS = [
    ("PJ_LOCK_IDLE_MIN", "편집 잠금 유휴 해제 시간(분)", "숫자", 60, 5, 1440,
     "편집 잠금을 쥔 사람이 이 시간 동안 아무 동작이 없으면 잠금을 푼다(7.13절)"),
    ("PJ_AUTO_SCHEDULE_DEFAULT", "새 프로젝트 자동일정 기본값", "예아니오", True, None, None,
     "프로젝트마다 기본정보에서 바꾼다"),
    ("PJ_CRITICAL_FLOAT", "크리티컬 기준 여유(일)", "숫자", 0, 0, 30,
     "전체 여유(일)가 이 값 이하인 말단 작업을 크리티컬로 칠한다"),
    ("PJ_WBS_MAX_DEPTH", "WBS 최대 깊이", "숫자", 6, 2, 6, "PROJECT 아래 작업 깊이 한도(개요 4.1절)"),
    ("PJ_UNIT_NAME_FMT", "호기 펼침 행 이름 형식", "글", "[{n}호기] {작업명}", None, None,
     "호기 펼침으로 만든 행의 이름. {n}은 호기 번호, {작업명}은 원래 작업명"),
    ("PJ_BASELINE0_LOCK", "초기계획 잠금 시점", "글", "실적 승인 뒤", None, None,
     "초기계획을 다시 저장·삭제할 수 없게 되는 시점. `실적 승인 뒤` / `저장 즉시`"),
    ("PJ_MH_PER_DAY", "배정 100%의 하루 시간", "숫자", 8, 1, 24, "계획공수(7.17절)를 셀 때 쓴다"),
]


def run(s):
    for key, name, vtype, value, lo, hi, desc in CONFIGS:
        add_config(s, key, GROUP, name, vtype, value, min_val=lo, max_val=hi, description=desc, owner_doc="02")
