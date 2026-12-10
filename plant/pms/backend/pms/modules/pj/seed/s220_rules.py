"""02의 알림 규칙 `PJ-…` 7개 (PMS 02 3.2절 표, 01 7.8절 "다른 문서가 등록하는 규칙").

- 모두 즉시형이고 `nt_put`으로 넣는다. 메일 묶음은 설계서가 적지 않아 01 4.7절대로 `일일 알림 메일`로 뒀다.
- 중요도·메일 여부·문구 틀은 설계서가 정하지 않아 이 파일이 정했다(02 12절). 단 `PJ-NEW`의 줄 문구는 설계서 9.1절 그대로다.
- `link_tpl`은 `01.site.base_url` 뒤에 붙는 상대 주소다. 바로가기 화면: 02-06 `/projects/{pjt_seq}/tasks`,
  02-03 `/projects/{pjt_seq}/summary`, 02-11 `/projects/{pjt_seq}/baseline-diff`, 02-04 `/projects/{pjt_seq}/info`,
  02-13 `/settings/stages`.
"""

from __future__ import annotations

from pms.modules.sy.seed.s150_rules import add_rule

ORDER = 220

# (규칙코드, 알림 이름, 중요도, 수신자, 제목 틀, 줄 틀, 링크 틀, 값 이름)
RULES = [
    ("PJ-NEW", "프로젝트 생성", "보통", "PM",
     "새 프로젝트가 생성되었습니다", "새 프로젝트 {pjt_name}이 생성되었습니다. WBS를 만들어 주세요",
     "/projects/{pjt_seq}/tasks", "pjt_name, pjt_no, pjt_seq"),
    ("PJ-TEAM-ADD", "팀 구성에 추가됨", "보통", "추가된 사람",
     "프로젝트 팀에 추가되었습니다", "[{pjt_no}] {pjt_name}: {actor_name}님이 팀원으로 추가했습니다(역할: {roles}).",
     "/projects/{pjt_seq}/summary", "pjt_no, pjt_name, actor_name, roles, pjt_seq"),
    ("PJ-ERP-CHANGE", "ERP 차수 변경 반영", "높음", "PM",
     "ERP 차수 변경이 반영되었습니다",
     "[{pjt_no}] {pjt_name}: ERP 차수 {erp_rev}이 반영되었습니다({changed_items}). 일정을 검토하세요.",
     "/projects/{pjt_seq}/summary", "pjt_no, pjt_name, erp_rev, changed_items, pjt_seq"),
    ("PJ-BL-SAVED", "변경계획 저장", "보통", "프로젝트 PMO",
     "변경계획이 저장되었습니다", "[{pjt_no}] {pjt_name}: {actor_name}님이 {bl_no} {bl_name}을(를) 저장했습니다.",
     "/projects/{pjt_seq}/baseline-diff", "pjt_no, pjt_name, actor_name, bl_no, bl_name, pjt_seq"),
    ("PJ-PMO-CLEARED", "PMO 칸 비움", "높음", "PM, PMO 권한그룹",
     "PMO 지정이 해제되었습니다",
     "[{pjt_no}] {pjt_name}: ERP에서 PM이 {pm_name}님으로 바뀌어 PMO({pmo_name}님)와 같아졌으므로 PMO 칸을 비웠습니다. PMO를 다시 지정하세요.",
     "/projects/{pjt_seq}/info", "pjt_no, pjt_name, pm_name, pmo_name, pjt_seq"),
    ("PJ-TYPE-NEW", "프로젝트유형 자동 생성", "보통", "시스템 관리자 권한그룹",
     "새 프로젝트유형이 생성되었습니다",
     "ERP에서 처음 보는 프로젝트유형 {type_name}({erp_type_cd})이 자동으로 생성되었습니다. 표준 STAGE와 기본 템플릿을 지정하세요.",
     "/settings/stages", "type_name, erp_type_cd"),
    ("PJ-LOCK-FORCED", "편집 잠금 강제 해제", "높음", "잠금을 쥐었던 사람",
     "편집 잠금이 해제되었습니다",
     "[{pjt_no}] {pjt_name}: {actor_name}님이 편집 잠금을 해제했습니다. 저장하지 않은 바꿈은 버려졌습니다.",
     "/projects/{pjt_seq}/tasks", "pjt_no, pjt_name, actor_name, pjt_seq"),
]


def run(s):
    for i, (cd, name, imp, rcpt, title, line, link, pdesc) in enumerate(RULES, start=21):
        add_rule(s, cd, name, "02", "즉시", imp, "일일 알림 메일", mail=True, screen=True, mandatory=False, optout=False,
                 recipient_desc=rcpt, title_tpl=title, line_tpl=line, link_tpl=link, param_desc=pdesc, sort_no=i)
