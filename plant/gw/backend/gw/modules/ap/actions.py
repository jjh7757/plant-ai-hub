"""결재 처리 `ap_act` (그룹웨어 03 7.3절, 전이표 4.5절). 한 처리가 한 트랜잭션이고 순서는 4.5절 표의 열 순서다:
문서 잠금과 검사 → 칸 상태 → 다음 차례 → 문서 상태와 배지 → 문서번호(완료 때) → 처리 이력 → 알림 → 04 `ex_emit`.
`ex_emit`이 예외를 던지면 호출한 쪽의 트랜잭션이 통째로 되돌려진다(여기서는 커밋하지 않는다)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden, Invalid

from gw.core import dept_members, emp_can_draft, emp_of_user, env_bool, grade_cleared, grade_level, next_no
from gw.modules.al.services import can_final_approve, delegate_of
from gw.modules.fm.services import form_no_head, form_retain_years

from . import hooks
from .models import ApActionLog, ApDoc, ApLine, ApRecv, ApRecvMember
from .notify import (
    close_all_requests, close_request, notify_done, notify_hold, notify_receive, notify_recall, notify_reject, notify_request,
    viewers_of,
)
from .util import (
    C, KIND_APPR, KIND_COOP, KIND_RECV, LS_COOP, LS_COOP_TURN, LS_END, LS_FINAL, LS_HOLD, LS_OK, LS_REJECT, LS_SKIP, LS_TURN, N, S,
    ST_DONE, ST_RECALL, ST_REJECT, ST_RUN, add_years, calc_badge, comment_max, get_doc_by_id, lines_of, log_action,
    now, recv_of, snap_of, today,
)

ACTS = ("승인", "전결", "반려", "보류", "협조", "회수")


def _grade_gate(s: Session, doc: ApDoc, emp: str) -> None:
    """통제기술 문서는 처리하는 사람도 등급 자격이 있어야 한다(7.6절 9번, 8.3절). 열람 판정 전체는 다음 에이전트의 몫이다."""
    if grade_level(doc.sec_grade, session=s) >= 4:
        r = grade_cleared(emp, doc.sec_grade, today(), session=s)
        if not r["ok"]:
            raise Forbidden(f"이 등급의 문서를 다룰 자격이 없습니다({r['reason']}).")


def _who(s: Session, doc: ApDoc, line: ApLine, emp: str) -> dict[str, Any]:
    """차례인 칸에 대해 `나`를 판정한다(7.3절 표): 원 결재자 / 대결자 / 그 밖(거절)."""
    if emp == line.emp_no:
        return {"acting": False, "absence_seq": None}
    d = delegate_of(line.emp_no, today(), doc.sec_grade, doc.drafter_emp_no, session=s)
    if not d["none"] and d["delegate_emp_no"] == emp:
        return {"acting": True, "absence_seq": d["absence_seq"]}
    raise Forbidden("지금은 이 문서를 처리할 차례가 아닙니다.")


def _write_actor(s: Session, line: ApLine, emp: str, who: dict, text: str | None, t: datetime) -> None:
    sn = snap_of(s, emp)
    line.acted_at, line.actor_emp_no, line.acting_yn, line.absence_seq = t, emp, who["acting"], who["absence_seq"]
    line.actor_name_snap, line.actor_dept_name_snap = sn["name"], sn["dept_name"]
    line.actor_grade_name_snap, line.actor_duty_name_snap = sn["grade"], sn["duty"]
    line.comment = text
    line.blocked_reason = None


def _emit(s: Session, doc: ApDoc, event: str, emp: str, text: str | None, line: ApLine | None, who: dict | None,
          t: datetime, **extra: Any) -> None:
    ctx = {"line_no": line.line_no if line else None, "line_kind": N(line.line_kind, s) if line else None,
           "acting_yn": bool(who and who["acting"]), "orig_emp_no": line.emp_no if (line and who and who["acting"]) else None,
           "orig_name": snap_of(s, line.emp_no)["name"] if (line and who and who["acting"]) else None, "acted_at": t,
           "doc_id": doc.doc_id}
    ctx.update(extra)
    hooks.call_ex("ex_emit", doc.doc_seq, event, emp, text, ctx)


def _end(s: Session, doc: ApDoc, status: str, t: datetime) -> None:
    doc.status = C("3501", status, s)
    doc.badge, doc.current_line_no, doc.hold_since = None, None, None
    doc.ended_at = t
    doc.retain_until = add_years(t.date(), form_retain_years(doc.form_seq, session=s))


def _close_lines(s: Session, lines: list[ApLine], from_no: int) -> None:
    end = C("3503", LS_END, s)
    for ln in lines:
        if ln.line_no >= from_no:
            ln.status = end


def ap_act(doc_id: str, action: str, user_seq: int, comment: str | None = None, opinion: str | None = None,
           row_ver: int | None = None, *, client_ip: str | None = None, session_hash: str | None = None,
           session: Session | None = None) -> dict:
    """`ap_act(doc_id, action, user_seq, comment, opinion, row_ver)`. 처리는 `승인`·`전결`·`반려`·`보류`·`협조`(= 협조 확인)·`회수`.
    `opinion`은 협조 칸의 `동의`·`반대 의견`. 돌려주는 값 `{doc_id, status, badge, doc_no, row_ver, line_no, acting_yn}`.

    오류: `row_ver`가 다르면 `Conflict`(409 "다른 사람이 먼저 처리했습니다"), 차례가 아니거나 자격이 없으면 `Forbidden`,
    상태가 맞지 않으면 `Conflict`, 의견 필수·전결 불가는 `Invalid`."""
    s = S(session)
    act = "협조" if action in ("협조", "협조 확인") else action
    if act not in ACTS:
        raise Invalid(f"처리 이름이 아닙니다: {action}")
    doc = get_doc_by_id(s, doc_id, lock=True)  # 1. 갱신 잠금
    if row_ver is None or row_ver != doc.row_ver:
        raise Conflict("다른 사람이 먼저 처리했습니다. 문서를 다시 엽니다.")
    emp = emp_of_user(user_seq, session=s)
    if emp is None:
        raise Forbidden("사원 계정이 아닙니다.")
    ok = emp_can_draft(emp, today(), session=s)
    if not ok["ok"]:
        raise Forbidden(f"처리할 수 없는 계정입니다({ok['reason']}).")
    text = (comment or "").strip() or None
    if text and len(text) > comment_max(s):
        raise Invalid(f"의견은 {comment_max(s)}자까지입니다.")
    _grade_gate(s, doc, emp)
    if act == "회수":
        return _recall(s, doc, emp, text, client_ip, session_hash)
    if doc.status != C("3501", ST_RUN, s):
        raise Conflict("진행 중인 문서가 아닙니다.")
    lines = lines_of(s, doc.doc_seq)
    line = next((ln for ln in lines if ln.line_no == doc.current_line_no), None)
    if line is None:
        raise Conflict("차례인 칸이 없습니다.")
    who = _who(s, doc, line, emp)  # 2. 누가
    kind = N(line.line_kind, s)
    st = N(line.status, s)
    coop_op = None
    if act == "협조":
        if kind != KIND_COOP:
            raise Conflict("지금 차례인 칸은 협조 칸이 아닙니다.")
        if st != LS_COOP_TURN:
            raise Conflict("협조 확인할 수 있는 상태가 아닙니다.")
        coop_op = opinion or "동의"
        if coop_op not in ("동의", "반대 의견"):
            raise Invalid("협조의견은 동의 또는 반대 의견입니다.")
        if coop_op == "반대 의견" and not text:
            raise Invalid("반대 의견에는 의견을 적어야 합니다.")
    else:
        if kind == KIND_COOP:
            raise Forbidden("협조자는 승인·전결·반려·보류를 할 수 없습니다. 협조 확인만 할 수 있습니다.")
        if st not in (LS_TURN, LS_HOLD):
            raise Conflict("처리할 수 있는 상태가 아닙니다.")
        if act in ("반려", "보류") and not text:
            raise Invalid(f"{act} 사유(의견)를 입력하십시오.")
        if act == "보류" and st == LS_HOLD:
            raise Conflict("이미 보류한 칸은 다시 보류할 수 없습니다.")
    fin = None
    if act == "전결":
        fin = can_final_approve(doc.form_seq, line.emp_no, doc.amount, doc.reg_rev, "결재", doc.drafter_emp_no,
                                emp if who["acting"] else None, today(), session=s)
        if not fin["ok"]:
            raise Invalid(f"전결할 수 없습니다({fin['reason']}).")
    t = now()
    # 3. 칸
    line.status = C("3503", {"승인": LS_OK, "전결": LS_FINAL, "반려": LS_REJECT, "보류": LS_HOLD, "협조": LS_COOP}[act], s)
    line.action = C("3504", act, s)
    if coop_op:
        line.coop_opinion = C("3512", coop_op, s)
    _write_actor(s, line, emp, who, text, t)
    base_extra: dict[str, Any] = {}
    done = False
    nxt = None
    # 4~5. 다음 차례와 문서
    if act in ("승인", "협조"):
        nxt = next((ln for ln in lines if ln.line_no == line.line_no + 1), None)
        if nxt is None:
            done = True
        else:
            nxt.status = C("3503", LS_COOP_TURN if N(nxt.line_kind, s) == KIND_COOP else LS_TURN, s)
            nxt.arrived_at = t
            doc.current_line_no = nxt.line_no
    elif act == "전결":
        end = C("3503", LS_SKIP, s)
        for ln in lines:
            if ln.line_no > line.line_no:
                ln.status = end
        done = True
    elif act == "반려":
        _close_lines(s, lines, line.line_no + 1)
        _end(s, doc, ST_REJECT, t)
    if act == "보류":
        doc.hold_since = t
    elif not done and act != "반려":
        doc.hold_since = None
    reg = (fin or {}).get("reg_rev"), (fin or {}).get("row_no")
    if done:
        doc.hold_since = None
        doc.doc_no = next_no("AP_DOC_NO", today(), form_no_head(doc.form_seq, today(), session=s), session=s)
        _end(s, doc, ST_DONE, t)
        doc.final_approver_emp_no, doc.final_actor_emp_no = line.emp_no, emp
        _deliver(s, doc, t)
    elif doc.status == C("3501", ST_RUN, s):
        doc.badge = calc_badge(s, doc, lines)
    doc.row_ver += 1
    s.flush()
    # 처리 이력
    ex = dict(line=line, acting=who["acting"], orig_emp_no=line.emp_no if who["acting"] else None, absence_seq=who["absence_seq"],
              client_ip=client_ip, session_hash=session_hash)
    log_action(s, doc, act, actor_emp_no=emp, comment=text, reg_rev=reg[0] if act == "전결" else None,
               reg_row_no=reg[1] if act == "전결" else None,
               detail={"coop_opinion": coop_op} if coop_op else None, **ex)
    if done:
        log_action(s, doc, "완료", actor_emp_no=emp, detail={"doc_no": doc.doc_no}, **ex)
    # 알림
    if act == "보류":
        notify_hold(s, doc, line)
    elif done or act == "반려":
        close_all_requests(s, doc, lines)
        if done:
            notify_done(s, doc, lines, line)
            members = list(s.scalars(select(ApRecvMember).where(ApRecvMember.doc_seq == doc.doc_seq)))
            notify_receive(s, doc, members)
        else:
            notify_reject(s, doc, lines, line)
    else:
        close_request(s, doc, line)
        notify_request(s, doc, nxt, lines)
    # 04
    _emit(s, doc, act, emp, text, line, who, t)
    if done:
        _emit(s, doc, "완료", emp, None, line, who, t, doc_no=doc.doc_no, final_approver_emp_no=doc.final_approver_emp_no,
              final_actor_emp_no=doc.final_actor_emp_no)
    return {"doc_id": doc.doc_id, "status": N(doc.status, s), "badge": N(doc.badge, s), "doc_no": doc.doc_no,
            "row_ver": doc.row_ver, "line_no": line.line_no, "acting_yn": who["acting"]}


def _deliver(s: Session, doc: ApDoc, t: datetime) -> None:
    """수신 전달(완료 처리 4번): 수신 줄을 사람으로 펼쳐 `ap_recv_member`(미확인). 부서는 완료 때 재직 사원."""
    kind = C("2506", KIND_RECV, s)
    sub = env_bool("ap.recv_dept_include_sub", False, session=s)
    seen: set[str] = set()
    for r in recv_of(s, doc.doc_seq):
        if r.recv_kind != kind:
            continue
        emps = [r.emp_no] if r.emp_no else dept_members(r.dept_cd, include_sub=sub, session=s)
        for e in emps:
            if e and e not in seen:
                seen.add(e)
                s.add(ApRecvMember(doc_seq=doc.doc_seq, emp_no=e, recv_seq=r.recv_seq, delivered_at=t,
                                   status=C("3510", "미확인", s)))
    s.flush()


def _recall(s: Session, doc: ApDoc, emp: str, text: str | None, client_ip: str | None, session_hash: str | None) -> dict:
    if emp != doc.drafter_emp_no:
        raise Forbidden("기안자 본인만 회수할 수 있습니다.")
    if doc.status != C("3501", ST_RUN, s):
        raise Conflict("진행 중인 문서만 회수할 수 있습니다.")
    if not text:
        raise Invalid("회수 사유를 입력하십시오.")
    acted = s.scalars(select(ApActionLog.act_seq).where(
        ApActionLog.doc_seq == doc.doc_seq,
        ApActionLog.action.in_([C("3504", n, s) for n in ("승인", "협조", "보류", "전결")]))).first()
    if acted is not None:
        raise Conflict("첫 결재·협조 칸이 이미 처리해서 회수할 수 없습니다.")
    t = now()
    lines = lines_of(s, doc.doc_seq)
    cur = next(ln for ln in lines if ln.line_no == doc.current_line_no)
    _close_lines(s, lines, cur.line_no)
    _end(s, doc, ST_RECALL, t)
    doc.row_ver += 1
    s.flush()
    log_action(s, doc, "회수", actor_emp_no=emp, line_no=0, comment=text, client_ip=client_ip, session_hash=session_hash)
    close_all_requests(s, doc, lines)
    notify_recall(s, doc, cur, viewers_of(s, doc), text)
    hooks.call_ex("ex_emit", doc.doc_seq, "회수", emp, text,
                  {"line_no": 0, "line_kind": "기안", "acting_yn": False, "orig_emp_no": None, "acted_at": t,
                   "doc_id": doc.doc_id, "recall_reason": text})
    return {"doc_id": doc.doc_id, "status": ST_RECALL, "badge": None, "doc_no": None, "row_ver": doc.row_ver, "line_no": 0,
            "acting_yn": False}


def ap_recall(doc_id: str, user_seq: int, reason: str | None, row_ver: int | None, *, session: Session | None = None) -> dict:
    """회수(기안자, 사유 필수). `ap_act(doc_id, '회수', …)`와 같다."""
    return ap_act(doc_id, "회수", user_seq, reason, None, row_ver, session=session)
