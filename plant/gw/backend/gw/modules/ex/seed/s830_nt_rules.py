"""04가 소유한 알림 규칙 아홉 개 (그룹웨어 04 7.11절 표, 01 7.12절 "다른 문서가 규칙을 더하는 방식").

- 시점·중요도·수신 역할(구성표 기본)·화면·메일·필수·카드 항목은 7.11절 표 그대로다. 문구(제목·머리 줄)는 표를 따르고, 표에 없는 부분
  (링크, 메일 제목)은 이 파일이 정했다.
- 링크는 토큰이 없는 경로다(7.11절 첫 줄). 기안자가 받는 규칙은 기안자가 열 수 있는 알림함으로, 운영자만 받는 규칙은 `설정` 탭의 04 화면으로 잇는다.
- 운영자 카드(`EX-CONFIRM-FAIL`·`EX-CONFIRM-CANCEL`·`EX-MAP-MISMATCH`·`EX-DAILY-CHECK`)에는 문서 제목을 넣지 않는다(시스템관리자는 제목을 보지 않는다).
- 이 파일이 규칙 행을 모두 넣는다. 보내는 처리는 이번 묶음에서 `EX-DRAFT-EXPIRED`·`EX-DRAFT-CANCELED`·`EX-OPEN-DENIED`·`EX-OPEN-BURST`·
  `EX-MAP-MISMATCH`(`ex/notify.py`)만 만들었고 나머지(`EX-SUBMIT-REJECTED`·`EX-CONFIRM-FAIL`·`EX-CONFIRM-CANCEL`·`EX-DAILY-CHECK`)는 뒤 묶음이다.
"""

from __future__ import annotations

from ...nt.seed.s200_rules import add_nt_rule

ORDER = 830

L_INBOX = "/me/inbox"
L_04_05, L_04_04 = "/settings/04-05", "/settings/04-04"

RULES = [
    dict(rule_cd="EX-DRAFT-EXPIRED", name="연동 작성 건 만료", timing="즉시", importance="보통", mail_group="단독", screen=True, mail=False,
         roles=["기안자"], recipient_desc="기안자(작성 화면을 연 작성 건이 만료된 때, `EX.DRAFT.EXPIRE` 안)",
         title="(ERP 연동) 작성 만료", head="[만료] {doc_kind_name} {erp_doc_no}",
         lines=[("회차", "{appr_round}"), ("받은 일시", "{received_at}"), ("유효 시각", "{expires_at}"),
                ("안내", "ERP에서 [결재상신]을 다시 누르십시오")],
         link="/approval/box/임시저장", subject="[{company}] ERP 작성 만료 {erp_doc_no}",
         params={"doc_kind_name": "문서 종류 이름", "erp_doc_no": "ERP 문서 번호", "appr_round": "회차", "received_at": "받은 일시",
                 "expires_at": "유효 시각"}, sort_no=400),
    dict(rule_cd="EX-DRAFT-CANCELED", name="연동 작성 건 취소", timing="즉시", importance="높음", mail_group="단독", screen=True, mail=True,
         mandatory=True, roles=["기안자", "보안감사"], recipient_desc="기안자, 보안감사",
         title="(ERP 연동) 작성 건 취소", head="[취소] {draft_no}",
         lines=[("문서 종류", "{doc_kind_name}"), ("ERP 문서 번호", "{erp_doc_no}"), ("취소한 사람", "{canceled_by}"), ("사유", "{reason}")],
         link=L_INBOX, subject="[{company}] ERP 작성 건 취소 {draft_no}",
         params={"draft_no": "작성 건 번호", "doc_kind_name": "문서 종류 이름", "erp_doc_no": "ERP 문서 번호",
                 "canceled_by": "취소한 사람 이름", "reason": "취소 사유"}, sort_no=401),
    dict(rule_cd="EX-OPEN-DENIED", name="다른 사람이 작성 주소를 엶", timing="즉시", importance="높음", mail_group="단독", screen=True,
         mail=True, mandatory=True, roles=["기안자", "보안감사"], recipient_desc="기안자, 보안감사",
         title="(보안) ERP 작성 주소 열기 거부", head="{draft_no}",
         lines=[("연 사람", "{opener}"), ("일시", "{opened_at}"), ("접속 IP", "{client_ip}"), ("남은 허용 횟수", "{remain}")],
         link=L_INBOX, subject="[{company}] (보안) ERP 작성 주소 열기 거부 {draft_no}",
         params={"draft_no": "작성 건 번호", "opener": "연 사람(이름 / 사번)", "opened_at": "일시",
                 "client_ip": "접속 IP(보안감사 카드만)", "remain": "남은 허용 횟수 또는 \"주소를 폐기했습니다\""}, sort_no=402),
    dict(rule_cd="EX-OPEN-BURST", name="작성 주소 열기 실패 반복", timing="즉시", importance="높음", mail_group="단독", screen=True,
         mail=True, mandatory=True, roles=["보안감사"], recipient_desc="보안감사",
         title="(보안) ERP 작성 주소 넘겨짚기 의심", head="{client_ip}",
         lines=[("10분 동안 실패 건수", "{fail_count}건"), ("요청한 작성 건 번호 수", "{draft_count}개"), ("로그인한 사람", "{who}")],
         link=L_04_05, subject="[{company}] (보안) ERP 작성 주소 넘겨짚기 의심 {client_ip}",
         params={"client_ip": "접속 IP", "fail_count": "실패 건수", "draft_count": "요청한 작성 건 번호 수", "who": "로그인한 사람(있으면)"},
         sort_no=403),
    dict(rule_cd="EX-SUBMIT-REJECTED", name="ERP가 상신을 받지 않음", timing="즉시", importance="높음", mail_group="단독", screen=True,
         mail=True, mandatory=True, roles=["기안자", "결재자", "협조자", "결재관리자"],
         recipient_desc="기안자, 결재자·협조자(이미 처리한 사람), 결재관리자",
         title="(ERP 연동) 상신 거절", head="[거절] {doc_title}",
         lines=[("문서 종류", "{doc_kind_name}"), ("ERP 문서 번호", "{erp_doc_no}"), ("회차", "{appr_round}"),
                ("결재 문서 ID", "{doc_id}"), ("사유", "{reason}"), ("안내", "ERP에서 다시 [결재상신]하십시오")],
         link="/approval/docs/{doc_id}", subject="[{company}] ERP 상신 거절 {doc_title}",
         params={"doc_title": "문서 제목", "doc_kind_name": "문서 종류 이름", "erp_doc_no": "ERP 문서 번호", "appr_round": "회차",
                 "doc_id": "결재 문서 ID", "reason": "사유"}, sort_no=404),
    dict(rule_cd="EX-CONFIRM-FAIL", name="ERP 확정 실패 (운영자)", timing="즉시", importance="높음", mail_group="단독", screen=True,
         mail=True, roles=["결재관리자", "시스템관리자"], recipient_desc="결재관리자, 시스템관리자",
         title="(ERP 연동) 확정 실패 — 운영자 확인", head="{doc_id}",
         lines=[("문서 종류", "{doc_kind_name}"), ("ERP 문서 번호", "{erp_doc_no}"), ("회신 순번", "{reply_serl}"), ("사유", "{reason}"),
                ("안내", "ERP 담당이 원인을 없앤 뒤 [확정재실행]·[승인재시도]")],
         link=L_04_04, subject="[{company}] ERP 확정 실패 {doc_id}",
         params={"doc_id": "결재 문서 ID", "doc_kind_name": "문서 종류 이름", "erp_doc_no": "ERP 문서 번호", "reply_serl": "회신 순번",
                 "reason": "사유"}, sort_no=405),
    dict(rule_cd="EX-CONFIRM-CANCEL", name="ERP 확정취소 (운영자)", timing="즉시", importance="보통", mail_group="단독", screen=True,
         mail=False, roles=["결재관리자", "보안감사"], recipient_desc="결재관리자, 보안감사",
         title="(ERP 연동) 확정취소", head="{doc_id}",
         lines=[("문서 종류", "{doc_kind_name}"), ("ERP 문서 번호", "{erp_doc_no}"), ("취소 일시", "{canceled_at}"),
                ("취소한 ERP 사용자", "{canceled_by}"), ("사유", "{reason}")],
         link=L_04_04, subject="[{company}] ERP 확정취소 {doc_id}",
         params={"doc_id": "결재 문서 ID", "doc_kind_name": "문서 종류 이름", "erp_doc_no": "ERP 문서 번호", "canceled_at": "취소 일시",
                 "canceled_by": "취소한 ERP 사용자", "reason": "사유"}, sort_no=406),
    dict(rule_cd="EX-MAP-MISMATCH", name="ERP 설정과 매핑 불일치", timing="즉시", importance="높음", mail_group="단독", screen=True,
         mail=True, roles=["결재관리자", "시스템관리자"], recipient_desc="결재관리자, 시스템관리자(하루 한 번)",
         title="(ERP 연동) 매핑 불일치", head="{doc_kind_cd}",
         lines=[("그룹웨어 양식코드", "{gw_form_cd}"), ("ERP가 보낸 양식코드", "{erp_form_cd}"), ("처음 거절 일시", "{first_at}"),
                ("거절 건수", "{reject_count}건")],
         link="/settings/04-01", subject="[{company}] ERP 매핑 불일치 {doc_kind_cd}",
         params={"doc_kind_cd": "문서 종류 코드", "gw_form_cd": "그룹웨어 양식코드", "erp_form_cd": "ERP가 보낸 양식코드",
                 "first_at": "처음 거절 일시", "reject_count": "거절 건수"}, sort_no=407),
    dict(rule_cd="EX-DAILY-CHECK", name="ERP 연동 매일 점검", timing="일일", importance="보통", mail_group="일일 알림 메일", screen=True,
         mail=True, roles=["결재관리자", "시스템관리자"], recipient_desc="결재관리자, 시스템관리자(`EX.DAILY`)",
         title="(ERP 연동) 매일 점검", head="{date}",
         lines=[("통지 미해결", "{notify_n}건"), ("확정실패 미해결", "{fail_n}건"), ("ERP 거절", "{reject_n}건"), ("짝 불일치", "{mismatch_n}건"),
                ("바로가기", "[연동문서이력조회]")],
         link=L_04_04, subject="[{company}] ERP 연동 매일 점검 {date}",
         params={"date": "날짜", "notify_n": "통지 미해결 건수", "fail_n": "확정실패 미해결 건수", "reject_n": "ERP 거절 건수",
                 "mismatch_n": "짝 불일치 건수"}, sort_no=408),
]


def run(s):
    for r in RULES:
        add_nt_rule(s, owner_doc="04", **r)
