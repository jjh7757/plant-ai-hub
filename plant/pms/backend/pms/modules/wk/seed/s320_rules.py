"""03의 알림 규칙 11개 (PMS 03 7.15절 표, 메일 양식 M1~M5는 5.10절). 01 7.8절 "다른 문서가 등록하는 규칙" 표와 대조했다.

- 일일·주간 규칙의 `extractor`는 7.15절이 적은 이름 그대로다(`@nt_extractor(규칙코드)` 등록은 다음 묶음).
- 줄 틀(`line_tpl`)은 `{이름}` 자리표시자다. 값은 `nt_put`의 `target`(pjt_seq, task_key…)과 `params`가 채운다. `{site_name}`은 01 설정
  `01.site.name`을 부르는 쪽이 `params`로 넘긴다(01 SY-ACCOUNT-NEW와 같은 방식).
- 블록 틀(`block_tpl`)은 표 블록의 열 구성이다. 01 엔진이 읽는 형식을 설계서가 정하지 않아 JSON 글로 정했다(03 12절):
  `{"blocks":[{"title":…, "rows":"params의 목록 이름", "columns":[[열 이름, 행의 키], …]}]}`.
- 수신자가 끌 수 있는지(`optout_yn`)는 필수 규칙이 아니면 켠다(7.15절 "필수 셋은 개인 수신 설정으로 끌 수 없다").
- 2차 규칙(`WK-WEEKLY-REPORT`, `WK-MILESTONE`)은 `phase` 2, `use_yn` 0이다.
"""

from __future__ import annotations

import json

from ...sy.seed.s150_rules import add_rule

ORDER = 320


def _blocks(*blocks) -> str:
    return json.dumps({"blocks": [{"title": t, "rows": rows, "columns": cols} for t, rows, cols in blocks]}, ensure_ascii=False)


# M1 지연 작업 알림 (표 블록)
M1 = _blocks(("지연 작업 알림", "rows", [
    ["프로젝트 코드", "pjt_no"], ["프로젝트 명", "pjt_name"], ["작업", "task_name"], ["계획 시작일", "plan_from"],
    ["계획 완료일", "plan_to"], ["진행률", "rate"], ["지연 구분", "delay_type"], ["지연일수", "delay_days"], ["Over-run", "overrun_text"],
]))
# M2 예정 작업 알림 (월요일만): 금주 작업, 차주 작업
_M2_COLS = [["프로젝트 이름", "pjt_name"], ["작업 이름", "task_name"], ["시작일", "plan_from"], ["종료일", "plan_to"],
            ["진행률", "rate"], ["승인자", "approver_name"]]
M2 = _blocks(("금주 작업", "this_week", _M2_COLS), ("차주 작업", "next_week", _M2_COLS))
# M3 주간 업무 보고 (2차): 이번 주 요약, 지연 위험 작업, 프로젝트 상세 현황 카드
M3 = _blocks(
    ("이번 주 요약", "summary", [["담당 프로젝트", "pjt_cnt"], ["진행 중 작업", "doing_cnt"], ["지연 위험 작업", "risk_cnt"]]),
    ("지연 위험 작업 — 즉시 확인 필요", "risk_rows", [["프로젝트 코드", "pjt_no"], ["프로젝트 명", "pjt_name"], ["작업", "task_name"],
                                              ["상황", "delay_text"], ["바로가기", "link"]]),
    ("프로젝트 상세 현황", "pjt_cards", [["프로젝트 코드", "pjt_no"], ["고객", "cust_name"], ["프로젝트 명", "pjt_name"], ["STAGE", "stage_name"],
                                   ["모듈", "module_name"], ["상태", "status"], ["작업", "rows"]]),
)

# 규칙 틀에서 같은 줄 틀을 여러 규칙이 쓰지 않으므로 한 곳에 모은다.
# (규칙코드, 알림 이름, 시점, 메일 묶음, 중요도, 수신자, 메일, 화면, 필수, 추출 처리, 제목 틀, 줄 틀, 블록 틀, 링크 틀, 값 이름, 차수)
RULES = [
    ("WK-DELAY-DAILY", "지연 작업 알림", "일일", "일일 알림 메일", "높음", "지연 작업의 담당자(개인별)", True, True, False,
     "wk_delay_targets", "지연 작업 알림", "[{pjt_no}] {pjt_name} · {task_name}이 {delay_text} 중", M1,
     "/projects/{pjt_seq}/tasks?task={task_key}",
     "pjt_no, pjt_name, task_name, delay_text, pjt_seq, task_key, 표: plan_from, plan_to, rate, delay_type, delay_days, overrun_text", 1),
    ("WK-PLAN-WEEK", "금주/차주 예정 작업", "일일", "일일 알림 메일", "보통", "담당자", True, False, False,
     "wk_plan_targets", "금주/차주 예정 작업", "{week_text} 예정: [{pjt_no}] {pjt_name} · {task_name} ({plan_from} ~ {plan_to})", M2,
     "/my/tasks?task={task_key}",
     "week_text, pjt_no, pjt_name, task_name, plan_from, plan_to, task_key, 표: this_week[], next_week[](pjt_name, task_name, plan_from, plan_to, rate, approver_name)", 1),
    ("WK-WEEKLY-REPORT", "주간 업무 보고", "주간", "주간 업무 보고 메일", "보통", "담당 작업이 있는 사람", True, False, False,
     "wk_weekly_targets", "{year}년 {week_no}주차 · {period_text}", "지연 위험 작업 {risk_cnt}건이 있습니다", M3,
     "/my/tasks",
     "year, week_no, period_text, risk_cnt, summary.pjt_cnt, summary.doing_cnt, summary.risk_cnt, risk_rows[](pjt_no, pjt_name, task_name, delay_text, link), "
     "pjt_cards[](pjt_no, cust_name, pjt_name, stage_name, module_name, status, rows[](task_name, owner_name, req_date))", 2),
    ("WK-MILESTONE", "마일스톤 D-7·D-3·D-Day", "일일", "일일 알림 메일", "보통", "마일스톤 담당자, PM", True, True, False,
     "wk_milestone_targets", "마일스톤 알림", "[{pjt_no}] {pjt_name} · {task_name} 마일스톤이 {dday_text}입니다 (계획 완료 {plan_to})", None,
     "/projects/{pjt_seq}/tasks?task={task_key}", "pjt_no, pjt_name, task_name, dday_text, plan_to, pjt_seq, task_key", 2),
    ("WK-PJT-DELAY", "프로젝트 지연(±10%)", "일일", "일일 알림 메일", "높음", "PM(메일·화면), PMO(화면)", True, True, True,
     "wk_pjt_delay_targets", "프로젝트 지연",
     "[{pjt_no}] {pjt_name}: 초기계획 대비 {gap}%p 지연되었습니다 (계획 {base_plan_rate}% · 실적 {rate}%)", None,
     "/projects/{pjt_seq}/delay", "pjt_no, pjt_name, gap, base_plan_rate, rate, pjt_seq", 1),
    ("WK-OVERRUN-2W", "Over-run 2주 이상", "즉시", "단독", "긴급", "PM(메일·화면), PMO(화면)", True, True, True,
     None, "[{site_name}] Over-run 2주 이상: {task_name} +{days}일",
     "[{pjt_no}] {pjt_name} · {task_name} · 담당 {owner_name} · 계획완료 {plan_finish} → 예상 완료 {expect_finish}(+{days}일) · "
     "원인 {cause_text} · 근거 {ref_text}", None,
     "/projects/{pjt_seq}/delay?overrun={overrun_seq}",
     "site_name, pjt_no, pjt_name, task_name, owner_name, plan_finish, expect_finish, days, cause_text, ref_text, pjt_seq, overrun_seq", 1),
    ("WK-OVERRUN-UNCONF", "Over-run 미확인", "일일", "일일 알림 메일", "높음", "PM", True, True, False,
     "wk_overrun_unconf_targets", "Over-run 미확인",
     "[{pjt_no}] {pjt_name} · {task_name}: Over-run +{days}일이 {unconf_days}일째 확인되지 않았습니다", None,
     "/projects/{pjt_seq}/delay?overrun={overrun_seq}", "pjt_no, pjt_name, task_name, days, unconf_days, pjt_seq, overrun_seq", 1),
    ("WK-APPROVE-REQ", "실적 승인 요청 도착", "즉시", "일일 알림 메일", "보통", "승인자", False, True, True,
     None, "실적 승인 요청", "[{pjt_no}] {pjt_name} · {task_name}: {requester_name}님이 실적 승인을 요청했습니다 ({req_text})", None,
     "/projects/approvals?req={req_seq}", "pjt_no, pjt_name, task_name, requester_name, req_text, req_seq", 1),
    ("WK-APPROVE-RESULT", "승인완료·반려 결과", "즉시", "단독", "보통", "요청자(ERP 출처는 대표 담당자)", True, True, False,
     None, "[{site_name}] 작업 {result}: {task_name}",
     "[{pjt_no}] {pjt_name} · {task_name}: {result} (요청 {req_text}) · 처리자 {decider_name} · {decide_text}", None,
     "/my/tasks?task={task_key}", "site_name, pjt_no, pjt_name, task_name, result, req_text, decider_name, decide_text, task_key", 1),
    ("WK-CATCHUP-REQ", "Catch-Up 승인 요청·결과", "즉시", "단독", "높음", "승인 요청은 PMO, 결과는 PM", True, True, False,
     None, "Catch-Up Plan {event_text}", "[{pjt_no}] {pjt_name}: Catch-Up Plan {catchup_no} {title}이(가) {event_text}되었습니다", None,
     "/projects/{pjt_seq}/delay?catchup={catchup_seq}", "pjt_no, pjt_name, catchup_no, title, event_text, pjt_seq, catchup_seq", 1),
    ("WK-CATCHUP-ACTION", "Catch-Up 조치 기한 경과", "일일", "일일 알림 메일", "보통", "조치 담당자, PM", True, True, False,
     "wk_catchup_action_targets", "Catch-Up 조치 기한 경과",
     "[{pjt_no}] {pjt_name} · {catchup_no}: 조치 \"{action_text}\"의 기한({due_date})이 {overdue_days}일 지났습니다", None,
     "/projects/{pjt_seq}/delay?catchup={catchup_seq}", "pjt_no, pjt_name, catchup_no, action_text, due_date, overdue_days, pjt_seq, catchup_seq", 1),
]


def run(s):
    for i, (cd, name, timing, group, imp, rcpt, mail, screen, mand, extractor, title, line, block, link, pdesc, phase) in enumerate(RULES, start=1):
        add_rule(s, cd, name, "03", timing, imp, group, mail=mail, screen=screen, mandatory=mand, optout=not mand,
                 recipient_desc=rcpt, extractor=extractor, title_tpl=title, line_tpl=line, block_tpl=block, link_tpl=link,
                 param_desc=pdesc, sort_no=100 + i, phase=phase, use_yn=(phase == 1))
