"""05가 소유하는 설정값 (PMS 05 3.2절 표 전부). 키는 설계서 글자 그대로 `MF_…`이다.

설정 화면의 묶음은 `제조`다. 형식은 설계서의 `정수`→`숫자`, `예/아니오`→`예아니오`다. `선택(현재 / 최초)`과 `정수 목록`은 01에 그 형식이 없어
`글`로 두고 값을 코드가 검사한다(`MF_OTD_BASE`는 `현재`·`최초`, `MF_DUE_SOON_DAYS`는 쉼표 글이고 `config_list`가 목록으로 읽는다). 숫자의 최소·최대는
설계서가 적지 않아 이 파일이 정했다(05 12절).
"""

from __future__ import annotations

from ...sy.seed.s130_config import add_config

ORDER = 510

GROUP = "제조"

# (키, 설정명, 형식, 값, 최소, 최대, 설명)
CONFIGS = [
    ("MF_OTD_TARGET", "목표 납기 준수율(%)", "숫자", 85, 1, 100, "05-10과 06 대시보드 카드의 목표 n% 대비. `otd_rate`가 목표로 돌려준다"),
    ("MF_OTD_BASE", "납기 준수율 기준 납기", "글", "현재", None, None, "`현재`(ERP 차수에 반영된 지금의 납품예정일) 또는 `최초`(7.7절)"),
    ("MF_DUE_WARN_DAYS", "납기 주의 여유 일수", "숫자", 14, 1, 365, "미납품 호기의 출하 여유가 0 이상이고 이 값보다 작으면 판정 `주의`(7.6절)"),
    ("MF_DUE_WARN_WINDOW", "납기 주의를 보는 기간(일)", "숫자", 90, 1, 730, "현재 납품예정일이 기준일부터 이 일수 안인 호기만 `주의`로 판정한다(7.6절)"),
    ("MF_DUE_SOON_DAYS", "납품 예정 알림 일수", "글", "30, 7", None, None, "미납품 호기의 납품예정일 D-n에 PM 알림. 쉼표로 나눈 정수 목록(7.8절 MF-04)"),
    ("MF_NOPO_WARN_DAYS", "미발주 경고 일수", "숫자", 30, 1, 365, "발주 전 자재의 연결 조달 작업 계획완료일이 이 일수 안이면 `미발주` 경고(7.5절)"),
    ("MF_NCR_ISSUE_AUTO", "NCR 이슈 자동 생성", "예아니오", True, None, None, "미결 NCR을 받으면 04 이슈를 만든다(7.3절)"),
    ("MF_MODULE_NO_FMT", "모듈 번호 형식", "글", "MOD-{nn}", None, None, "호기 안 순번 2자리(7.2절)"),
]


def run(s):
    for key, name, vtype, value, lo, hi, desc in CONFIGS:
        add_config(s, key, GROUP, name, vtype, value, min_val=lo, max_val=hi, description=desc, owner_doc="05")
