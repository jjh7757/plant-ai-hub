"""05의 알림 규칙 6개 `MF-01`~`MF-06` (PMS 05 7.8절 표). 01 7.8절 "다른 문서가 등록하는 규칙" 표와 01 4.7절 마지막 문단과 대조했다.

- 시점은 `즉시`가 `nt_put`을 부르는 규칙(MF-01·MF-03·MF-05·MF-06), `일일`이 09:00 `NT.DAILY`가 `@nt_extractor`로 뽑는 규칙(MF-02·MF-04)이다.
  MF-03은 매일 배치 `MF.DAILY`가 `nt_put`을 부르므로 시점은 `즉시`다(01 7.8절 표의 05 줄이 "즉시 / 05 매일 배치"). 메일은 7.9절 견본대로 다음 아침 일일 메일에 실린다.
- 메일 묶음은 모두 `일일 알림 메일`이다. `MF-01`은 "화면 즉시, 메일은 다음 배치"(01 4.7절), 나머지 즉시 규칙은 05가 묶음을 적지 않아 4.7절 기본(`일일 알림 메일`)을 따랐다.
- 중요도·필수·끌 수 있는지는 설계서가 적지 않아 이 파일이 정했다(05 12절): MF-01·MF-03은 `높음`, 나머지는 `보통`. 필수 규칙은 없다(모두 개인 수신 설정으로 끌 수 있다).
- 줄·제목·링크 틀은 `{이름}` 자리표시자이고 값은 부르는 쪽(`nt_put`의 `target`·`params`)이 채운다. 이름은 `param_desc`에 적었다.
  `{site_name}`은 쓰지 않는다. 링크는 `01.site.base_url` 뒤에 붙는 상대 주소다.
"""

from __future__ import annotations

from ...sy.seed.s150_rules import add_rule

ORDER = 520

# (규칙코드, 알림 이름, 시점, 중요도, 수신자, 메일, 화면, 추출 처리, 제목 틀, 줄 틀, 링크 틀, 값 이름)
RULES = [
    ("MF-01", "NCR 발행", "즉시", "높음", "PM (조치자는 04의 이슈 알림, 같은 사람이면 `merge_key`로 합친다)", True, True,
     None, "NCR 발행: {ncr_no}",
     "[{pjt_no}] {pjt_name} · NCR {ncr_no} {proc_name} 부적합이 발행되었습니다 ({task_name})",
     "/projects/{pjt_seq}/ncr?ncr={ncr_seq}", "pjt_no, pjt_name, ncr_no, proc_name, task_name, pjt_seq, ncr_seq. merge_key = NCR:{부적합번호}"),
    ("MF-02", "조달 경고", "일일", "보통", "PM, 연결된 조달 작업·소요 작업의 담당자", True, False,
     "mf_extract_mat_alert", "조달 경고",
     "[{pjt_no}] {pjt_name} · {item_name}({unit_text}): {alert_text}",
     "/projects/{pjt_seq}/procurement?mat={mat_seq}", "pjt_no, pjt_name, item_name, unit_text, alert_text, pjt_seq, mat_seq"),
    ("MF-03", "납기 위험", "즉시", "높음", "PM, 그 프로젝트의 PMO(`pj_project.pmo_user_seq`)", True, True,
     None, "납기 위험: {unit_text}",
     "[{pjt_no}] {pjt_name} · {unit_text} 납기 판정이 {before_judge}에서 {after_judge}(으)로 바뀌었습니다 (납품예정일 {due_date}, 출하 여유 {float_days}일)",
     "/projects/{pjt_seq}/units?unit={unit_seq}", "pjt_no, pjt_name, unit_text, before_judge, after_judge, due_date, float_days, pjt_seq, unit_seq"),
    ("MF-04", "납품 예정", "일일", "보통", "PM", True, False,
     "mf_extract_due_soon", "납품 예정",
     "[{pjt_no}] {pjt_name} · {unit_text} 납품예정일({due_date})까지 {days_left}일 남았습니다",
     "/projects/{pjt_seq}/units?unit={unit_seq}", "pjt_no, pjt_name, unit_text, due_date, days_left, pjt_seq, unit_seq"),
    ("MF-05", "납품예정일 변경", "즉시", "보통", "PM", False, True,
     None, "납품예정일 변경: {unit_text}",
     "[{pjt_no}] {pjt_name} · {unit_text} 납품예정일이 {before_date}에서 {after_date}(으)로 바뀌었습니다 (ERP {rev}차)",
     "/projects/{pjt_seq}/units?unit={unit_seq}", "pjt_no, pjt_name, unit_text, before_date, after_date, rev, pjt_seq, unit_seq"),
    ("MF-06", "미연결 NCR", "즉시", "보통", "PM", False, True,
     None, "미연결 NCR: {ncr_no}",
     "[{pjt_no}] {pjt_name} · NCR {ncr_no}이(가) 어느 작업에도 연결되지 않았습니다. 작업을 골라 연결하세요",
     "/projects/{pjt_seq}/ncr?ncr={ncr_seq}&link=none", "pjt_no, pjt_name, ncr_no, pjt_seq, ncr_seq"),
]


def run(s):
    for i, (cd, name, timing, imp, rcpt, mail, screen, extractor, title, line, link, pdesc) in enumerate(RULES, start=1):
        add_rule(s, cd, name, "05", timing, imp, "일일 알림 메일", mail=mail, screen=screen, mandatory=False, optout=True,
                 recipient_desc=rcpt, extractor=extractor, title_tpl=title, line_tpl=line, link_tpl=link, param_desc=pdesc,
                 sort_no=500 + i, phase=1)
