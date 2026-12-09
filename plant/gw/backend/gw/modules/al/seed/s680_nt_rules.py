"""02가 소유한 알림 규칙 아홉 개 (그룹웨어 02 7.12절 표, 01 7.12절 "다른 문서가 규칙을 더하는 방식").

- 시점·중요도·수신 역할(구성표 기본)·화면·메일·필수·카드 항목은 02 7.12절 표 그대로다. 문구(제목·머리 줄)는 표가 정하지 않아 이 파일이 정했다.
- 자리표시자는 `al/nt_params.py`의 `shape`가 채운다(부르는 쪽 `params`는 사번·번호처럼 날것이고, 카드는 이름·건수 글로 보인다).
- `AL-RULE-CHECK`(일일·막음이면 즉시)와 `FM-SEAL-USE`(일일)는 대상 추출 처리(`@nt_extractor`)가 있다(`al/jobs/nt_rule_check.py`,
  `fm/jobs/nt_seal_use.py`). `AL-RULE-CHECK`의 "막음이면 즉시"는 부르는 자리가 `_notify`로 바로 넣는다.
- 링크는 02 화면의 주소이고 토큰을 넣지 않는다(7.12절 첫 줄).
"""

from __future__ import annotations

from ...nt.seed.s200_rules import add_nt_rule

ORDER = 680

# 02-01 양식관리 / 02-02 직인관리 / 02-06 부재설정(사원 화면) / 02-07 결재선 지정 창 / 02-08 결재선점검현황·02-04 전결규정(설정 탭)
L_FORM, L_SEAL = "/approval/settings/forms", "/approval/settings/seals"
L_ABSENCE, L_LINE = "/approval/settings/absence", "/approval/compose/line"
L_CHECK, L_REG = "/settings/02-08", "/settings/02-04"

RULES = [
    dict(rule_cd="AL-DELEGATE-SET", name="대결자 지정·바꿈·취소", importance="보통", mail_group="단독", screen=True, mail=True,
         mandatory=True, roles=["대결자", "원결재자"], recipient_desc="대결자, 원결재자(결재관리자가 대신 설정한 경우)",
         title="(전자결재) 대결자 {what}", head="[대결자 {what}] {emp_label} 님의 부재 {period}",
         lines=[("원 결재자", "{emp_label}"), ("기간", "{period}"), ("사유 구분", "{reason}"), ("설정한 사람", "{set_by_label}"),
                ("지금 원 결재자 차례인 문서 수", "{waiting}건")],
         link=L_ABSENCE, subject="[{company}] 대결자 {what} {emp_label}",
         params={"what": "지정·바꿈·수정·취소", "emp_label": "원 결재자 이름 직급(부서)", "period": "부재 기간",
                 "reason": "부재 사유 구분", "set_by_label": "설정한 사람", "waiting": "지금 원 결재자 차례인 문서 수"},
         sort_no=100),
    dict(rule_cd="AL-ABSENCE-END", name="부재 중 대결 처리 내역", importance="보통", mail_group="일일 알림 메일", screen=True,
         mail=True, roles=["원결재자"], recipient_desc="원결재자(부재가 끝난 날 AL.DAILY 안에서)",
         title="(전자결재) 부재 중 대결 처리 내역", head="[부재 종료] {period} 대결 처리 {delegated_count}건",
         lines=[("기간", "{period}"), ("대결자", "{delegate_label}"), ("대결 처리 건수(처리별)", "{delegated_text}"),
                ("되돌아온 문서 수", "{returned}건")],
         link=L_ABSENCE, subject="부재 중 대결 처리 내역 {period}",
         params={"period": "부재 기간", "delegate_label": "대결자 이름 직급(부서)", "delegated_count": "대결 처리 건수",
                 "delegated_text": "처리별 건수(결재 3건, 반려 1건 꼴)", "returned": "되돌아온 문서 수"},
         sort_no=101),
    dict(rule_cd="AL-DELEGATE-INVALID", name="대결자를 쓸 수 없음", importance="높음", mail_group="단독", screen=True, mail=True,
         roles=["원결재자", "결재관리자"], recipient_desc="원결재자, 결재관리자",
         title="(전자결재) 대결자를 쓸 수 없음", head="[대결자 사용 불가] {emp_label} → {delegate_label}: {why}",
         lines=[("원 결재자", "{emp_label}"), ("기간", "{period}"), ("대결자", "{delegate_label}"), ("사유", "{why}"),
                ("머무는 문서 수", "{waiting_text}")],
         link=L_ABSENCE, subject="[{company}] 대결자를 쓸 수 없음 {emp_label}",
         params={"emp_label": "원 결재자 이름 직급(부서)", "period": "부재 기간", "delegate_label": "대결자 이름 직급(부서)",
                 "why": "사유(퇴직·휴직·부서이동·직책·거절·기안자 본인·등급·대결자 부재)", "waiting_text": "머무는 문서 수"},
         sort_no=102),
    dict(rule_cd="AL-FAV-STALE", name="즐겨찾는 결재선 점검", importance="보통", mail_group="단독", screen=True, mail=False,
         roles=["본인"], recipient_desc="즐겨찾는 결재선의 주인",
         title="(전자결재) 즐겨찾는 결재선 점검", head="[결재선 점검] {fav_name}",
         lines=[("결재선 이름", "{fav_name}"), ("빠질 사람", "{people_text}")],
         link=L_LINE, subject="즐겨찾는 결재선 점검 {fav_name}",
         params={"fav_name": "결재선 이름", "people_text": "빠질 사람(이름 직급)"}, sort_no=103),
    dict(rule_cd="AL-RULE-CHECK", name="결재선 규칙 점검 필요", timing="일일", importance="높음", mail_group="일일 알림 메일",
         screen=True, mail=True, roles=["결재관리자"], recipient_desc="결재관리자(일일. 막음이면 즉시)",
         extractor="al_rule_check_targets",
         title="(전자결재) 결재선 규칙 점검 필요", head="[규칙 점검] {form_name} {rule_name} {step_text}",
         lines=[("양식", "{form_name}"), ("규칙", "{rule_name}"), ("단계", "{step_text}"), ("사유", "{reason}")],
         link=L_CHECK, subject="결재선 규칙 점검 필요 {form_name}",
         params={"form_name": "양식 이름", "rule_name": "규칙(없으면 점검 종류)", "step_text": "단계(또는 직책·직인)",
                 "reason": "사유"}, sort_no=104),
    dict(rule_cd="AL-REG-CHANGE", name="전결 규정 확정·확정 취소·적용 시작", importance="높음", mail_group="단독", screen=True,
         mail=True, mandatory=True, roles=["결재관리자", "보안감사"], recipient_desc="결재관리자, 보안감사",
         title="(전자결재) 전결 규정 {what}", head="[전결 규정 {what}] {reg_rev}판 {what_text}",
         lines=[("판 번호", "{reg_rev}판"), ("적용 시작일", "{effective_from}"), ("확정자", "{confirmed_by_label}"),
                ("근거 결재 문서 ID", "{basis_doc_id}"), ("바뀐 행 수", "{changed_rows}")],
         link=L_REG, subject="[{company}] 전결 규정 {what} {reg_rev}판",
         params={"what": "확정·확정 취소·적용 시작", "what_text": "부연 문구", "reg_rev": "판 번호",
                 "effective_from": "적용 시작일", "confirmed_by_label": "확정자", "basis_doc_id": "근거 결재 문서 ID",
                 "changed_rows": "바뀐 행 수"}, sort_no=105),
    dict(rule_cd="FM-FORM-CHANGE", name="양식 번호 머리·사용 여부·수정 범위·사용 범위·기본 등급 바꿈, 번호 한도 임박",
         importance="보통", mail_group="단독", screen=True, mail=False, roles=["결재관리자", "보안감사"],
         recipient_desc="결재관리자, 보안감사",
         title="(전자결재) 양식 변경", head="[양식 변경] {form_label}",
         lines=[("양식", "{form_label}"), ("바뀐 칸(전 → 후)", "{changes}"), ("바꾼 사람", "{by_label}")],
         link=L_FORM, subject="양식 변경 {form_label}",
         params={"form_label": "양식 이름(코드)", "changes": "바뀐 칸(전 → 후)", "by_label": "바꾼 사람"}, sort_no=110),
    dict(rule_cd="FM-SEAL-CHANGE", name="직인 이미지·허용 대상·사용 여부 바꿈", importance="높음", mail_group="단독", screen=True,
         mail=True, mandatory=True, roles=["보안감사", "결재관리자"], recipient_desc="보안감사, 결재관리자",
         title="(전자결재) 직인 변경", head="[직인 변경] {seal} - {what}",
         lines=[("직인", "{seal}"), ("바뀐 것", "{what}"), ("바꾼 사람", "{by_name}"), ("사유", "{reason}")],
         link=L_SEAL, subject="[{company}] 직인 변경 {seal}",
         params={"seal": "직인 이름", "what": "바뀐 것", "by_name": "바꾼 사람", "reason": "사유"}, sort_no=111),
    dict(rule_cd="FM-SEAL-USE", name="직인 사용 요약", timing="일일", importance="보통", mail_group="일일 알림 메일",
         screen=False, mail=True, roles=["결재관리자"], recipient_desc="결재관리자(전날 직인 사용·거부 건)",
         extractor="fm_seal_use_targets",
         title="(전자결재) 직인 사용 요약", head="[직인 {result}] {use_no} {doc_id}",
         lines=[("사용번호", "{use_no}"), ("문서 ID", "{doc_id}"), ("사용자", "{user_label}"), ("결과", "{result}")],
         link=L_SEAL, subject="직인 사용 요약 {use_no}",
         params={"use_no": "직인 사용번호(거부 건은 -)", "doc_id": "결재 문서 ID", "user_label": "사용자 이름 직급 / 부서",
                 "result": "출력·거부"}, sort_no=112),
]


def run(s) -> None:
    for spec in RULES:
        spec = dict(spec)
        add_nt_rule(s, spec.pop("rule_cd"), spec.pop("name"), "02", **spec)
