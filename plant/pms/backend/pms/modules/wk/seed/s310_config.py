"""03이 소유하는 설정값 (PMS 03 3.2절 표 전부). 키는 설계서 글자 그대로 `wk.…`이다.

설정 화면의 묶음은 `실적·지연`이다. 숫자의 최소·최대는 설계서가 적지 않아 이 파일이 정했다(03 12절).
보고주기 시작일·마일스톤 알림 일수는 날짜·목록 형식이 없어 `글`로 둔다(`config_list`가 쉼표 글을 목록으로 읽는다).
"""

from __future__ import annotations

from ...sy.seed.s130_config import add_config

ORDER = 310

GROUP = "실적·지연"

# (키, 설정명, 형식, 값, 최소, 최대, 설명)
CONFIGS = [
    ("wk.project_delay_gap", "프로젝트 지연 문턱(%p)", "숫자", 10, 1, 100, "기준선 계획 진척률 − 실적 진척률이 이 값 이상이면 지연(7.8절)"),
    ("wk.project_delay_baseline", "프로젝트 지연 판정 기준선", "글", "초기계획", None, None, "`초기계획` 또는 `최근 변경계획`(7.8절)"),
    ("wk.overrun_alert_days", "Over-run PM 알림 문턱(일)", "숫자", 14, 1, 365, "추가 필요 기간이 이 값 이상이면 저장 즉시 PM에게 알림(7.10절)"),
    ("wk.overrun_unconfirmed_days", "Over-run 미확인 재알림(일)", "숫자", 3, 1, 30, "PM 알림 뒤 이 일수가 지나도 확인하지 않으면 일일 알림에 한 번(7.10절)"),
    ("wk.start_delay_issue_days", "착수지연 이슈 등록 문턱(일)", "숫자", 1, 1, 30, "착수지연 일수가 이 값 이상일 때만 지연 이슈를 만든다(7.9절)"),
    ("wk.delay_issue_high_days", "지연 이슈 심각도 H 문턱(일)", "숫자", 14, 1, 365, "지연일수가 이 값 이상이면 심각도 긴급(H), 아니면 중요(M)(7.9절)"),
    ("wk.report_week_start", "보고주기 시작일", "글", "2025-12-29", None, None, "월요일이어야 한다. ERP 진척보고 주기의 시작일과 같은 값(7.14절)"),
    ("wk.milestone_alert_days", "마일스톤 알림 일수", "글", "7, 3, 0", None, None, "계획완료까지 남은 일수. 쉼표로 나눈다(7.15절, 2차)"),
    ("wk.task_start_button", "`작업시작` 버튼 사용", "예아니오", True, None, None, "5.1절"),
    ("wk.pm_can_approve_all", "PM이 지정 승인자 대신 승인", "예아니오", True, None, None, "7.3절"),
]


def run(s):
    for key, name, vtype, value, lo, hi, desc in CONFIGS:
        add_config(s, key, GROUP, name, vtype, value, min_val=lo, max_val=hi, description=desc, owner_doc="03")
