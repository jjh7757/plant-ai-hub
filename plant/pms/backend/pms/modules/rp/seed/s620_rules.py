"""06의 알림 규칙 3개 (PMS 06 3.3절 표). 01 7.8절 "다른 문서가 등록하는 규칙" 표(`CT_LOW_BAL`·`RP_EW_HIGH`·`RP_WEEKLY`)와 대조했다.

- 즉시 규칙(`CT_LOW_BAL`, `RP_EW_HIGH`)은 부르는 쪽이 `nt_put`을 직접 부르므로 `extractor`가 없다(IF-PMS-07 수신 뒤, 일별 집계 ④).
  메일 묶음을 설계서가 적지 않아 01 7.8절 "메일 묶음이 문서에 적히지 않은 즉시 규칙은 `일일 알림 메일`"대로 둔다. 그래서 `RP_EW_HIGH`는
  집계(06:30) 뒤 09:00 일일 메일에 실린다(06 7.1절 1).
- `RP_WEEKLY`(2차)는 `rp_weekly_remind` 작업이 `nt_put`을 부르므로 `extractor`가 없다. `phase` 2, `use_yn` 0.
- 중요도·문구 틀·바로가기 틀은 설계서가 정하지 않아 이 파일이 정했다(06 12절). 중복 키는 부르는 쪽이 정한다
  (`CT_LOW_BAL:{pjt_seq}:{과목}:{상태}`, `ew_seq`).
"""

from __future__ import annotations

from ...sy.seed.s150_rules import add_rule

ORDER = 620

# (규칙코드, 알림 이름, 시점, 메일 묶음, 중요도, 수신자, 메일, 화면, 필수, 제목 틀, 줄 틀, 링크 틀, 값 이름, 차수)
RULES = [
    ("CT_LOW_BAL", "예산 잔액 경고", "즉시", "일일 알림 메일", "높음", "그 프로젝트의 PM", True, True, False,
     "예산 잔액 경고",
     "[{pjt_no}] {pjt_name} · {acct_name}: 예산 잔액 {bal_rate}%({state_text}), 잔액 {bal_amt}원",
     "/projects/{pjt_seq}/cost?acct={budget_acct_seq}",
     "pjt_no, pjt_name, acct_name, bal_rate, state_text(문턱 미만 / 초과), bal_amt, pjt_seq, budget_acct_seq", 1),
    ("RP_EW_HIGH", "조기 경보(상)", "즉시", "일일 알림 메일", "높음", "그 프로젝트의 PM과 PMO", True, True, False,
     "조기 경보(상)",
     "[{pjt_no}] {pjt_name} · {target_name}: {message}",
     "/projects/{pjt_seq}/dashboard?ew={ew_seq}",
     "pjt_no, pjt_name, target_name, rule_name, message, pjt_seq, ew_seq", 1),
    ("RP_WEEKLY", "주간보고 작성 안내", "주간", "일일 알림 메일", "보통", "그 주 내 주간보고가 제출 전인 본인", True, True, False,
     "주간보고 작성 안내",
     "{week_cd}({from_date} ~ {to_date}) 주간보고를 아직 제출하지 않았습니다",
     "/reports/my-weekly?week={week_cd}",
     "week_cd, from_date, to_date", 2),
]


def run(s):
    for i, (cd, name, timing, group, imp, rcpt, mail, screen, mand, title, line, link, pdesc, phase) in enumerate(RULES, start=1):
        add_rule(s, cd, name, "06", timing, imp, group, mail=mail, screen=screen, mandatory=mand, optout=not mand,
                 recipient_desc=rcpt, title_tpl=title, line_tpl=line, link_tpl=link, param_desc=pdesc, sort_no=200 + i,
                 phase=phase, use_yn=(phase == 1))
