"""알림 규칙 행 `AP-` 열네 개 (그룹웨어 03 7.10절). `add_nt_rule`(01)로 넣는다."""

from __future__ import annotations

from ...nt.seed.s200_rules import add_nt_rule
from ..notify import PARAM_DESC

ORDER = 720

TYPE = ("문서 종류", "{form_name}")
TITLE = ("문서 제목", "{doc_title}")
LINK = "/approval/docs/{doc_id}?from=noti"
REQ_LINES = [TYPE, TITLE, ("기안자", "{drafter_label}"), ("기안일", "{drafted_at}"), ("원 결재자", "{orig_line}"),
             ("협조 반대 의견", "{coop_note}")]


def rules() -> list[dict]:
    return [
        dict(rule_cd="AP-REQUEST", name="결재요청", importance="높음", mail=True, mandatory=True, roles=["결재자", "대결자"],
             title="(전자결재) 결재요청", head="[결재요청] {drafter_name} - {doc_title}", lines=REQ_LINES,
             subject="[결재요청] {doc_title}", remind=True, remind_first_days=2, remind_interval_days=1, remind_max=3,
             remind_escalate_role="결재관리자", remind_checker="ap_remind_check", recipient_desc="결재자, 대결자", sort_no=1),
        dict(rule_cd="AP-COOP-REQUEST", name="협조요청", importance="높음", mail=True, mandatory=True, roles=["협조자", "대결자"],
             title="(전자결재) 협조요청", head="[협조요청] {drafter_name} - {doc_title}", lines=REQ_LINES,
             subject="[협조요청] {doc_title}", remind=True, remind_first_days=2, remind_interval_days=1, remind_max=3,
             remind_escalate_role="결재관리자", remind_checker="ap_remind_check", recipient_desc="협조자, 대결자", sort_no=2),
        dict(rule_cd="AP-DONE", name="결재완료", mail=True, roles=["기안자", ("결재자", False, False), ("협조자", False, False)],
             title="(전자결재) 결재완료", head="[결재완료] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("최종 결재자", "{final_approver}"), ("결재일", "{ended_at}"), ("결재 의견", "{comment}"),
                    ("문서번호", "{doc_no}")], subject="[결재완료] {doc_title}", recipient_desc="기안자", sort_no=3),
        dict(rule_cd="AP-REJECT", name="반려", importance="높음", mail=True, mandatory=True, roles=["기안자", "협조자", "결재자"],
             title="(전자결재) 반려", head="[반려] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("반려자", "{actor_label}"), ("반려일", "{ended_at}"), ("반려 의견", "{comment}")],
             subject="[반려] {doc_title}", recipient_desc="기안자, 앞서 처리한 협조자·결재자", sort_no=4),
        dict(rule_cd="AP-HOLD", name="보류", importance="높음", mail=True, mandatory=True, roles=["기안자"],
             title="(전자결재) 보류", head="[보류] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("보류자", "{actor_label}"), ("보류일", "{hold_since}"), ("보류 의견", "{comment}")],
             subject="[보류] {doc_title}", recipient_desc="기안자", sort_no=5),
        dict(rule_cd="AP-RECEIVE", name="수신", mail=True, mail_group="일일 알림 메일", roles=["수신자"],
             title="(전자결재) 수신", head="[수신] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("문서번호", "{doc_no}"), ("기안자", "{drafter_label}"), ("결재일", "{ended_at}")],
             subject="[수신] {doc_title}", recipient_desc="수신자", sort_no=6),
        dict(rule_cd="AP-REF", name="열람 지정", mail=False, roles=["열람자"],
             title="(전자결재) 열람", head="[열람] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("기안자", "{drafter_label}"), ("기안일", "{drafted_at}")], subject="[열람] {doc_title}",
             recipient_desc="열람자", sort_no=7),
        dict(rule_cd="AP-RECALL", name="회수", mail=False, roles=["결재자", "협조자", "대결자", "열람자"],
             title="(전자결재) 회수", head="[회수] {drafter_name} - {doc_title}",
             lines=[TYPE, TITLE, ("회수일", "{ended_at}"), ("회수 사유", "{reason}")], subject="[회수] {doc_title}",
             recipient_desc="결재자, 협조자, 대결자, 열람자", sort_no=8),
        dict(rule_cd="AP-LINE-CHANGE", name="결재선 변경", importance="높음", mail=True, mandatory=True,
             roles=["기안자", "결재자", "보안감사"], title="(전자결재) 결재선 변경", head="[결재선 변경] {doc_id}",
             lines=[TYPE, ("결재 문서 ID", "{doc_id}"), ("칸", "{line_text}"), ("앞 사람 → 새 사람", "{change_text}"),
                    ("바꾼 사람", "{actor_label}"), ("사유", "{reason}")], subject="[결재선 변경] {doc_id}",
             recipient_desc="기안자, 빠진 사람·새 사람, 보안감사", sort_no=9),
        dict(rule_cd="AP-ERP-RESULT", name="ERP 처리 결과", mail=True, roles=["기안자", "결재자"],
             title="(전자결재) ERP 처리 결과", head="[{kind}] {doc_title}",
             lines=[TYPE, TITLE, ("구분", "{kind}"), ("전표번호·ERP 상태", "{slip_text}"), ("실패 사유", "{erp_reason}"),
                    ("회신일", "{replied_at}")], subject="[{kind}] {doc_title}", recipient_desc="기안자, 최종 결재자", sort_no=10),
        dict(rule_cd="AP-COMMENT", name="결재 댓글", mail=False, roles=["기안자"],
             title="(전자결재) 결재 댓글", head="[댓글] {actor_label} - {doc_title}",
             lines=[TITLE, ("작성자", "{actor_label}"), ("작성일", "{ended_at}")], subject="[댓글] {doc_title}",
             recipient_desc="기안자", sort_no=11),
        dict(rule_cd="AP-HOLD-AGED", name="오래된 보류", timing="일일", mail=True, mail_group="일일 알림 메일", roles=["결재자", "기안자"],
             extractor="ap_hold_aged_targets", title="(전자결재) 보류 {hold_days}영업일", head="{doc_title}",
             lines=[TYPE, ("보류자", "{actor_label}"), ("보류일", "{hold_since}"), ("보류 의견", "{comment}")],
             subject="[보류 {hold_days}영업일] {doc_title}", recipient_desc="보류한 결재자, 기안자", sort_no=12),
        dict(rule_cd="AP-ERP-NOREPLY", name="ERP 회신 없음", importance="높음", mail=True, roles=["결재관리자", "시스템관리자"],
             title="(전자결재) ERP 회신 없음", head="{count}건",
             lines=[("결재 문서 ID", "{items_text}"), ("양식", "{form_name}"), ("완료 일시", "{done_at}"), ("지난 시간", "{elapsed}")],
             subject="ERP 회신 없음 {count}건", recipient_desc="결재관리자, 시스템관리자", sort_no=13),
        dict(rule_cd="AP-DENY-BURST", name="열람 거부 반복", importance="높음", mail=True, mandatory=True, roles=["보안감사"],
             title="(보안) 결재 문서 열람 거부 반복", head="{user_label}",
             lines=[("10분 동안 거부 건수", "{deny_count}"), ("요청한 결재 문서 ID 수", "{doc_count}"), ("접속 IP", "{ip}")],
             subject="결재 문서 열람 거부 반복 {user_label}", recipient_desc="보안감사", sort_no=14),
    ]


def run(s):
    for r in rules():
        add_nt_rule(s, r.pop("rule_cd"), r.pop("name"), "03", link=r.pop("link", LINK), params=dict(PARAM_DESC), screen=True, **r)
