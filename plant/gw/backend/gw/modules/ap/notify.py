"""결재 사건의 알림 (그룹웨어 03 7.10절). 01의 엔진(`nt_put`·`nt_close`)에 규칙 행 `AP-`를 더한 것을 부른다.

- 중복 키: 결재요청·협조요청은 `DOC:{doc_id}:L{line_no}`(칸마다), 그 밖은 `DOC:{doc_id}`. 합치기 키는 `DOC:{doc_id}`.
- 수신자는 사용자 계정이 있어야 한다(`user_of_emp`가 None이면 건너뛴다). 로그인할 수 없는 사람은 01 `nt_put`이 건너뛴다.
- 업무 트랜잭션 안에서 부른다. 커밋하지 않는다(업무가 되돌려지면 알림도 생기지 않는다).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from gw.core import group_members, nt_close, nt_put, user_of_emp
from gw.modules.al.services import delegate_of, delegate_problem

from .models import ApDoc, ApLine, ApRecvMember
from .util import (
    KIND_APPR, KIND_COOP, KIND_VIEW, LS_COOP, LS_OK, N, SYSTEM, C, doc_key, req_key, snap_of, today,
)

# 규칙의 자리표시자 목록(`add_nt_rule`의 `params`). 값이 없는 자리는 빈 글로 채운다.
PARAM_DESC = {
    "drafter_name": "기안자 이름", "drafter_label": "기안자 이름 직급(부서)", "doc_title": "문서 제목", "form_name": "양식 이름",
    "doc_id": "결재 문서 ID", "doc_no": "문서번호(없으면 미부여)", "drafted_at": "기안일", "orig_line": "원 결재자(대결일 때)",
    "coop_note": "협조 반대 의견 건수", "final_approver": "최종 결재자", "ended_at": "끝난 날", "comment": "의견", "actor_label": "처리한 사람",
    "actor_name": "처리한 사람 이름(머리 줄)", "reason": "사유", "line_text": "칸", "change_text": "앞 사람 → 새 사람", "kind": "구분", "slip_text": "전표번호·ERP 상태",
    "erp_reason": "실패 사유", "replied_at": "회신일", "count": "건수", "items_text": "문서 목록", "hold_days": "보류 영업일",
    "hold_since": "보류일", "ip": "접속 IP", "user_label": "이름(사번)", "deny_count": "10분 동안 거부 건수",
    "doc_count": "요청한 결재 문서 ID 수", "done_at": "완료 일시", "elapsed": "지난 시간",
}


def uid(s: Session, emp_no: str | None) -> int | None:
    return user_of_emp(emp_no, session=s) if emp_no and emp_no != SYSTEM else None


def base_params(s: Session, doc: ApDoc, **extra: Any) -> dict[str, Any]:
    p: dict[str, Any] = {k: "" for k in PARAM_DESC}
    p.update(drafter_name=snap_of(s, doc.drafter_emp_no)["name"], drafter_label=doc.drafter_label, doc_title=doc.title,
             form_name=doc.form_name, doc_id=doc.doc_id or "", doc_no=doc.doc_no or "미부여",
             drafted_at=(doc.submitted_at if doc.submitted_at else ""))  # 견본: 기안일 2027-01-15 14:20
    p.update(extra)
    return p


def put(s: Session, rule: str, recipients: list[tuple[int | None, str]], doc: ApDoc, params: dict[str, Any], dedup: str | None,
        importance: str | None = None) -> int:
    """`(user_seq, 역할)` 목록 가운데 계정이 있는 사람에게 넣는다. 만든 건수를 돌려준다."""
    rec = [(u, r) for u, r in recipients if u is not None]
    if not rec:
        return 0
    made = nt_put(rule, rec, {"ref_table": "ap_doc", "ref_seq": doc.doc_seq, "sec_grade": doc.sec_grade}, params, dedup,
                  importance, doc_key(doc), session=s)
    return len(made)


# ---------------------------------------------------------------- 결재요청·협조요청 (차례가 올 때)


def request_rule(s: Session, line: ApLine) -> str:
    return "AP-COOP-REQUEST" if N(line.line_kind, s) == KIND_COOP else "AP-REQUEST"


def notify_request(s: Session, doc: ApDoc, line: ApLine, lines: list[ApLine]) -> dict[str, Any]:
    """차례가 온 칸의 원 결재자에게 결재요청(협조 칸이면 협조요청). 원 결재자가 부재이고 02 `delegate_of`가 대결자를 돌려주면
    대결자에게도 같은 카드(원 결재자 줄 포함). 대결자가 "없음"이고 why가 `부재 아님`이 아니면 02 `delegate_problem`(7.4절)."""
    rule = request_rule(s, line)
    role = "협조자" if rule == "AP-COOP-REQUEST" else "결재자"
    oppose = C("3512", "반대 의견", s)
    n_oppose = sum(1 for ln in lines if ln.line_no < line.line_no and ln.coop_opinion == oppose)
    base = base_params(s, doc, coop_note=f"{n_oppose}건" if n_oppose else "")
    key = req_key(doc, line.line_no)
    made = put(s, rule, [(uid(s, line.emp_no), role)], doc, base, key)
    d = delegate_of(line.emp_no, today(), doc.sec_grade, doc.drafter_emp_no, session=s)
    delegate = None
    if not d["none"]:
        delegate = d["delegate_emp_no"]
        orig = f"{snap_of(s, line.emp_no)['name']} {snap_of(s, line.emp_no)['grade']} " \
               f"(부재 {d['from_date'].strftime('%Y-%m-%d')} ~ {d['to_date'].strftime('%m-%d')})"
        made += put(s, rule, [(uid(s, delegate), "대결자")], doc, {**base, "orig_line": orig}, key)
    elif d["why"] != "부재 아님" and d.get("absence_seq"):
        delegate_problem(d["absence_seq"], doc.doc_id, d["why"], session=s)
    return {"notified": made, "delegate_emp_no": delegate, "why": None if not d["none"] else d["why"]}


def close_request(s: Session, doc: ApDoc, line: ApLine) -> None:
    """그 칸의 결재요청(협조요청)을 원 결재자와 대결자 것 모두 닫는다. 리마인더도 멈춘다."""
    nt_close(request_rule(s, line), req_key(doc, line.line_no), session=s)


def close_all_requests(s: Session, doc: ApDoc, lines: list[ApLine]) -> None:
    for ln in lines:
        if ln.line_no > 0:
            close_request(s, doc, ln)


# ---------------------------------------------------------------- 끝남·보류·회수·수신·열람


def _handled(s: Session, lines: list[ApLine], before: int | None = None) -> list[ApLine]:
    ok = {C("3503", LS_OK, s), C("3503", LS_COOP, s)}
    return [ln for ln in lines if ln.line_no > 0 and ln.status in ok and (before is None or ln.line_no < before)]


def _people(s: Session, ln: ApLine) -> list[tuple[int | None, str]]:
    """칸의 원 결재자와(대결로 처리했으면) 실제 처리자."""
    role = "협조자" if N(ln.line_kind, s) == KIND_COOP else "결재자"
    out = [(uid(s, ln.emp_no), role)]
    if ln.acting_yn and ln.actor_emp_no and ln.actor_emp_no != ln.emp_no:
        out.append((uid(s, ln.actor_emp_no), role))
    return out


def notify_done(s: Session, doc: ApDoc, lines: list[ApLine], final: ApLine) -> int:
    """`AP-DONE`: 기안자. 결재·협조자는 구성표에서 켜면(기본 꺼짐) 간다."""
    rec: list[tuple[int | None, str]] = [(uid(s, doc.drafter_emp_no), "기안자")]
    for ln in _handled(s, lines) + [final]:
        rec += _people(s, ln)
    p = base_params(s, doc, final_approver=_name_title(s, final.emp_no), ended_at=doc.ended_at.date(), comment=final.comment or "")
    return put(s, "AP-DONE", rec, doc, p, doc_key(doc))


def _name_title(s: Session, emp_no: str) -> str:
    """카드의 사람 표기 `노은정 차장 (구매팀)`(01 7.17절 견본). 부서가 없으면 괄호를 뺀다."""
    sn = snap_of(s, emp_no)
    base = f"{sn['name']} {sn['grade']}".strip()
    return f"{base} ({sn['dept_name']})" if sn["dept_name"] else base


def notify_receive(s: Session, doc: ApDoc, members: list[ApRecvMember]) -> int:
    p = base_params(s, doc, ended_at=doc.ended_at.date())
    return put(s, "AP-RECEIVE", [(uid(s, m.emp_no), "수신자") for m in members], doc, p, doc_key(doc))


def notify_ref(s: Session, doc: ApDoc, viewer_emp_nos: list[str]) -> int:
    return put(s, "AP-REF", [(uid(s, e), "열람자") for e in viewer_emp_nos], doc, base_params(s, doc), doc_key(doc))


def notify_reject(s: Session, doc: ApDoc, lines: list[ApLine], line: ApLine) -> int:
    """`AP-REJECT`: 기안자와 그 문서에서 앞서 처리한 결재·협조자(대결로 처리했으면 대결자도)."""
    rec: list[tuple[int | None, str]] = [(uid(s, doc.drafter_emp_no), "기안자")]
    for ln in _handled(s, lines, before=line.line_no):
        rec += _people(s, ln)
    p = base_params(s, doc, actor_label=_name_title(s, line.actor_emp_no or line.emp_no), ended_at=doc.ended_at,
                    comment=line.comment or "")  # 견본: 반려일 2026-11-17 10:20
    return put(s, "AP-REJECT", rec, doc, p, doc_key(doc))


def notify_hold(s: Session, doc: ApDoc, line: ApLine) -> int:
    p = base_params(s, doc, actor_label=_name_title(s, line.actor_emp_no or line.emp_no), hold_since=doc.hold_since,
                    comment=line.comment or "")
    return put(s, "AP-HOLD", [(uid(s, doc.drafter_emp_no), "기안자")], doc, p, doc_key(doc))


def notify_recall(s: Session, doc: ApDoc, first: ApLine | None, viewers: list[str], reason: str) -> int:
    """`AP-RECALL`: 첫 칸의 사람과 대결자, 열람자."""
    rec: list[tuple[int | None, str]] = []
    if first is not None:
        role = "협조자" if N(first.line_kind, s) == KIND_COOP else "결재자"
        rec.append((uid(s, first.emp_no), role))
        d = delegate_of(first.emp_no, today(), doc.sec_grade, doc.drafter_emp_no, session=s)
        if not d["none"]:
            rec.append((uid(s, d["delegate_emp_no"]), "대결자"))
    rec += [(uid(s, e), "열람자") for e in viewers]
    p = base_params(s, doc, ended_at=doc.ended_at.date(), reason=reason)
    return put(s, "AP-RECALL", rec, doc, p, doc_key(doc))


def notify_line_change(s: Session, doc: ApDoc, line: ApLine, old_emp: str, new_emp: str, changer_emp: str, reason: str) -> int:
    """`AP-LINE-CHANGE`: 기안자, 빠진 사람, 새 사람, 보안감사. 보안감사 카드에는 제목을 넣지 않는다(틀에 제목이 없다)."""
    p = base_params(s, doc, line_text=f"{line.line_no}번째 칸", reason=reason, actor_label=_name_title(s, changer_emp),
                    change_text=f"{_name_title(s, old_emp)} → {_name_title(s, new_emp)}")
    rec: list[tuple[int | None, str]] = [(uid(s, doc.drafter_emp_no), "기안자"), (uid(s, old_emp), "결재자"),
                                         (uid(s, new_emp), "결재자")]
    rec += [(u, "보안감사") for u in group_members("AUDIT", session=s)]
    return put(s, "AP-LINE-CHANGE", rec, doc, p, f"{doc_key(doc)}:{line.line_no}:{new_emp}:{today().isoformat()}")


def notify_erp_result(s: Session, doc: ApDoc, reply: dict[str, Any]) -> int:
    """`AP-ERP-RESULT`: 기안자와 최종 결재자(대결자가 처리했으면 대결자도). 확정실패·확정취소는 중요도 높음, 확정성공은 보통."""
    rec: list[tuple[int | None, str]] = [(uid(s, doc.drafter_emp_no), "기안자"), (uid(s, doc.final_approver_emp_no), "결재자")]
    if doc.final_actor_emp_no and doc.final_actor_emp_no != doc.final_approver_emp_no:
        rec.append((uid(s, doc.final_actor_emp_no), "결재자"))
    slip = reply.get("slip_no") or reply.get("erp_status") or ""
    p = base_params(s, doc, kind=reply.get("kind") or "", slip_text=slip, erp_reason=reply.get("reason") or "",
                    replied_at=reply.get("replied_at") or "")
    imp = "보통" if reply.get("kind") == "확정성공" else "높음"
    return put(s, "AP-ERP-RESULT", rec, doc, p, f"{doc_key(doc)}:R{reply.get('reply_serl')}", imp)


def viewers_of(s: Session, doc: ApDoc) -> list[str]:
    from .util import recv_of

    kind = C("2506", KIND_VIEW, s)
    return [r.emp_no for r in recv_of(s, doc.doc_seq) if r.recv_kind == kind and r.emp_no]
