"""04 알림 규칙 14개 (PMS 04 7.12절, 01 7.8절 "다른 문서가 등록하는 규칙").

- 시점·수신자·필수(GR-01·IS-05)·링크는 04 7.12절 표 그대로다. 메일 묶음은 문서에 적히지 않아 01 4.7절대로 모두 `일일 알림 메일`이다
  (즉시 규칙도 메일은 다음 배치에 묶여 나간다).
- 중요도와 문구 틀(`title_tpl`·`line_tpl`·`link_tpl`)은 설계서가 정하지 않아 이 파일이 정했다(04 12절). 자리표시자는 `param_desc`에 적었다.
- 일일 규칙의 `extractor`(`gr_due_soon_targets`, `gr_delay_targets`, `gr_cond_targets`, `is_overdue_targets`, `rk_overdue_targets`)는
  다음 일에서 `@nt_extractor(규칙코드)`로 등록한다. 지금은 이름만 적는다.
- 원천이 NCR인 이슈의 IS-01·IS-02·IS-05는 부르는 쪽이 `merge_key` `NCR:(부적합번호)`를 넣는다.
"""

from __future__ import annotations

from pms.modules.sy.seed.s150_rules import add_rule

ORDER = 430

IMM, DAILY = "즉시", "일일"
GROUP = "일일 알림 메일"

# (규칙코드, 알림 이름, 시점, 중요도, 수신자, 필수, 추출 처리, 제목 틀, 줄 틀, 링크 틀, 값 이름)
RULES = [
    ("GR-01", "게이트 심사 요청", IMM, "높음", "승인자, 점검자", True, None,
     "게이트 심사 요청: {gate_label}", "[{pjt_no}] {pjt_name}: {gate_label}의 {review_no}차 심사가 요청되었습니다.",
     "/projects/{pjt_seq}/gate-review?gate={gate_seq}", "pjt_no, pjt_name, gate_label, review_no, pjt_seq, gate_seq"),
    ("GR-02", "게이트 판정 결과", IMM, "보통", "PM, 프로젝트 팀원", False, None,
     "게이트 판정 결과: {gate_label}", "[{pjt_no}] {pjt_name}: {gate_label}의 {review_text} 결과는 {result}입니다.",
     "/projects/{pjt_seq}/gate-review?gate={gate_seq}", "pjt_no, pjt_name, gate_label, review_no, review_text, result, pjt_seq, gate_seq"),
    ("GR-03", "게이트 심사 임박", DAILY, "보통", "PM, 승인자", False, "gr_due_soon_targets",
     "게이트 심사 임박", "[{pjt_no}] {pjt_name}: {gate_label} 계획일({plan_to})까지 {days_left}일 남았습니다.",
     "/projects/{pjt_seq}/gate-review?gate={gate_seq}", "pjt_no, pjt_name, gate_label, plan_to, days_left, pjt_seq, gate_seq"),
    ("GR-04", "게이트 지연", DAILY, "높음", "PM, 승인자", False, "gr_delay_targets",
     "게이트 지연", "[{pjt_no}] {pjt_name}: {gate_label}이(가) 계획일({plan_to})보다 {delay_days}일 지연되었습니다.",
     "/projects/{pjt_seq}/gate-review?gate={gate_seq}", "pjt_no, pjt_name, gate_label, plan_to, delay_days, pjt_seq, gate_seq"),
    ("GR-05", "조건 기한 3일 전 / 기한경과", DAILY, "높음", "조건 담당, PM", False, "gr_cond_targets",
     "게이트 조건 기한", "[{pjt_no}] {pjt_name}: {gate_label} 조건 \"{cond_text}\" 기한({due_date}) {when}.",
     "/projects/{pjt_seq}/gate-review?gate={gate_seq}&tab=cond", "pjt_no, pjt_name, gate_label, cond_text, due_date, when, pjt_seq, gate_seq"),
    ("IS-01", "이슈 조치자 지정", IMM, "보통", "조치자", False, None,
     "이슈 조치자로 지정되었습니다", "[{pjt_no}] {issue_label} {title}: 조치자로 지정되었습니다(조치희망일 {want_date}).",
     "/projects/{pjt_seq}/issues?issue={issue_seq}", "pjt_no, issue_label, title, want_date, pjt_seq, issue_seq"),
    ("IS-02", "심각도 H 이슈 등록·상향", IMM, "긴급", "PM", False, None,
     "긴급 이슈", "[{pjt_no}] {issue_label} {title}: 심각도 긴급(H) 이슈입니다.",
     "/projects/{pjt_seq}/issues?issue={issue_seq}", "pjt_no, issue_label, title, pjt_seq, issue_seq"),
    ("IS-03", "조치희망일 지남", DAILY, "보통", "조치자", False, "is_overdue_targets",
     "조치희망일이 지난 이슈", "[{pjt_no}] {issue_label} {title}: 조치희망일({want_date})이 {delay_days}일 지났습니다.",
     "/issues?action_user=me&issue={issue_seq}", "pjt_no, issue_label, title, want_date, delay_days, issue_seq"),
    ("IS-04", "이슈 조치완료", IMM, "보통", "제기자(시스템 이슈면 PM)", False, None,
     "이슈 조치완료", "[{pjt_no}] {issue_label} {title}: 조치가 완료되었습니다. 확인 후 종료하십시오.",
     "/projects/{pjt_seq}/issues?issue={issue_seq}", "pjt_no, issue_label, title, pjt_seq, issue_seq"),
    ("IS-05", "GR 블로커 지정", IMM, "높음", "PM, 대상 게이트 승인자", True, None,
     "GR 블로커 지정", "[{pjt_no}] {issue_label} {title}: {gate_label}을(를) 막는 이슈로 지정되었습니다.",
     "/projects/{pjt_seq}/issues?issue={issue_seq}", "pjt_no, issue_label, title, gate_label, pjt_seq, issue_seq"),
    ("RK-01", "리스크 주의 필요 진입", IMM, "높음", "PM", False, None,
     "주의 필요 리스크", "[{pjt_no}] {risk_label} {title}: 위험도 {score}로 주의 필요가 되었습니다.",
     "/projects/{pjt_seq}/risks?risk={risk_seq}", "pjt_no, risk_label, title, score, pjt_seq, risk_seq"),
    ("RK-02", "리스크 대응 기한 지남", DAILY, "보통", "담당", False, "rk_overdue_targets",
     "리스크 대응 기한 지남", "[{pjt_no}] {risk_label} {title}: 대응 기한({due_date})이 지났습니다.",
     "/projects/{pjt_seq}/risks?risk={risk_seq}", "pjt_no, risk_label, title, due_date, pjt_seq, risk_seq"),
    ("DV-01", "산출물 댓글", IMM, "보통", "산출물 등록자", False, None,
     "산출물에 댓글이 달렸습니다", "[{pjt_no}] 산출물 \"{title}\"에 {user_name}님이 댓글을 남겼습니다.",
     "/projects/{pjt_seq}/deliverables?doc={doc_seq}", "pjt_no, title, user_name, pjt_seq, doc_seq"),
    ("DV-02", "산출물 평가 보완필요·부적합", IMM, "높음", "산출물 등록자", False, None,
     "산출물 평가 결과", "[{pjt_no}] 산출물 \"{title}\"의 평가가 {eval_name}입니다. {opinion}",
     "/projects/{pjt_seq}/deliverables?doc={doc_seq}", "pjt_no, title, eval_name, opinion, pjt_seq, doc_seq"),
]


def run(s):
    for i, (cd, name, timing, imp, rcpt, mand, extractor, title, line, link, pdesc) in enumerate(RULES, start=1):
        add_rule(s, cd, name, "04", timing, imp, GROUP, mail=True, screen=True, mandatory=mand, optout=False,
                 recipient_desc=rcpt, extractor=extractor, title_tpl=title, line_tpl=line, link_tpl=link,
                 param_desc=pdesc, sort_no=i)
