"""읽는 처리 (그룹웨어 03 9.2절). 본문은 내지 않는다. 열람 판정·결재함 계산은 다음 에이전트의 몫이다."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gw.core import env, nt_remind_check
from gw.modules.nt.services import business_days_between

from .models import ApActionLog, ApDoc, ApLine, ApRecvMember
from .util import C, N, S, ST_DONE, ST_DRAFT, ST_RUN, LS_COOP_TURN, LS_HOLD, LS_TURN, lines_of, recv_of, today


def doc_get(doc_seq: int, *, session: Session | None = None) -> dict | None:
    """문서 머리(본문 없음). 더한 칸 `row_ver`(상신 뒤 처리 화면이 If-Match로 보낸다)."""
    s = S(session)
    d = s.get(ApDoc, doc_seq)
    if d is None:
        return None
    return {"doc_seq": d.doc_seq, "doc_id": d.doc_id, "doc_no": d.doc_no, "status": N(d.status, s), "badge": N(d.badge, s),
            "origin_kind": N(d.origin_kind, s), "draft_seq": d.draft_seq, "form_seq": d.form_seq, "form_name": d.form_name,
            "title": d.title, "drafter_emp_no": d.drafter_emp_no, "draft_dept_cd": d.draft_dept_cd,
            "sec_grade": N(d.sec_grade, s), "data_origin": N(d.data_origin, s), "pjt_no": d.pjt_no, "amount": d.amount,
            "submitted_at": d.submitted_at, "ended_at": d.ended_at, "final_approver_emp_no": d.final_approver_emp_no,
            "final_actor_emp_no": d.final_actor_emp_no, "current_line_no": d.current_line_no, "row_ver": d.row_ver}


def doc_line_get(doc_seq: int, for_erp: bool = True, *, session: Session | None = None) -> list[dict]:
    """기안 칸이 첫 줄, 결재·협조 칸, 수신·열람 줄이 끝. `for_erp`이고 통제기술이면 `comment`를 비운다."""
    s = S(session)
    d = s.get(ApDoc, doc_seq)
    if d is None:
        return []
    mask = for_erp and N(d.sec_grade, s) == "통제기술"
    out = []
    for ln in lines_of(s, doc_seq):
        acting = ({"emp_no": ln.actor_emp_no, "name": ln.actor_name_snap} if ln.acting_yn else None)
        out.append({"line_no": ln.line_no, "line_kind": N(ln.line_kind, s), "emp_no": ln.emp_no, "name": ln.name_snap,
                    "dept_name": ln.dept_name_snap, "duty_name": ln.duty_name_snap, "status": N(ln.status, s),
                    "acted_at": ln.acted_at, "comment": None if mask else ln.comment, "acting": acting,
                    "coop_opinion": N(ln.coop_opinion, s)})
    members = {m.recv_seq: m for m in s.scalars(select(ApRecvMember).where(ApRecvMember.doc_seq == doc_seq))}
    for r in recv_of(s, doc_seq):
        m = members.get(r.recv_seq)
        out.append({"line_no": None, "line_kind": N(r.recv_kind, s), "emp_no": r.emp_no, "name": r.label_snap, "dept_name": r.dept_cd,
                    "duty_name": None, "status": N(m.status, s) if m else "미확인", "acted_at": m.confirmed_at if m else None,
                    "comment": None, "acting": None, "coop_opinion": None})
    return out


def doc_view_url(doc_id: str, *, session: Session | None = None) -> str:
    base = (env("sy.base_url", "", session=S(session)) or "").rstrip("/")
    return f"{base}/approval/docs/{doc_id}?from=erp"


def ap_form_doc_counts(form_seq: int, *, session: Session | None = None) -> dict:
    """`{open: 임시저장·진행 문서 수, total: 모든 문서 수}`."""
    s = S(session)
    op = [C("3501", ST_DRAFT, s), C("3501", ST_RUN, s)]
    total = s.scalar(select(func.count()).select_from(ApDoc).where(ApDoc.form_seq == form_seq)) or 0
    opn = s.scalar(select(func.count()).select_from(ApDoc).where(ApDoc.form_seq == form_seq, ApDoc.status.in_(op))) or 0
    return {"open": opn, "total": total}


def ap_doc_brief(doc_id: str, *, session: Session | None = None) -> dict | None:
    s = S(session)
    d = s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).first()
    if d is None:
        return None
    done = d.status == C("3501", ST_DONE, s)
    return {"doc_id": d.doc_id, "doc_no": d.doc_no, "form_seq": d.form_seq, "title": d.title, "status": N(d.status, s),
            "completed_at": d.ended_at if done else None, "sec_grade": N(d.sec_grade, s)}


def ap_waiting_steps_of(emp_no: str, *, session: Session | None = None) -> list[dict]:
    """그 사람이 원 결재자인 차례 칸(보류 포함)."""
    s = S(session)
    st = [C("3503", n, s) for n in (LS_TURN, LS_COOP_TURN, LS_HOLD)]
    q = (select(ApDoc, ApLine).join(ApLine, (ApLine.doc_seq == ApDoc.doc_seq) & (ApLine.line_no == ApDoc.current_line_no))
         .where(ApDoc.status == C("3501", ST_RUN, s), ApLine.emp_no == emp_no, ApLine.status.in_(st)).order_by(ApDoc.doc_seq))
    return [{"doc_seq": d.doc_seq, "doc_id": d.doc_id, "title": d.title, "form_name": d.form_name,
             "line_kind": N(ln.line_kind, s), "since": ln.arrived_at} for d, ln in s.execute(q)]


def ap_delegated_actions(absence_seq: int, *, session: Session | None = None) -> list[dict]:
    """그 부재로 대결자가 처리한 처리 이력."""
    s = S(session)
    skip = {C("3504", n, s) for n in ("대결되돌림",)}
    q = select(ApActionLog).where(ApActionLog.absence_seq == absence_seq, ApActionLog.acting_yn.is_(True)).order_by(ApActionLog.act_seq)
    return [{"acted_at": r.acted_at, "doc_id": r.doc_id, "form_name": r.form_name, "title": r.title_snap, "action": N(r.action, s),
             "actor_emp_no": r.actor_emp_no} for r in s.scalars(q) if r.action not in skip]


def ap_remind_check_for(s: Session, doc_seq: int | None, key: str, on: date | None = None) -> dict[str, Any]:
    on = on or today()
    try:
        line_no = int(key.rsplit(":L", 1)[1])
    except (IndexError, ValueError):
        return {"open": False, "days_waiting": None}
    d = s.get(ApDoc, doc_seq) if doc_seq else None
    if d is None or d.status != C("3501", ST_RUN, s) or d.current_line_no != line_no:
        return {"open": False, "days_waiting": None}
    ln = s.get(ApLine, (d.doc_seq, line_no))
    if ln is None or N(ln.status, s) not in ("결재대기", "협조대기"):  # 보류 칸은 리마인더가 멈춘다
        return {"open": False, "days_waiting": None}
    return {"open": True, "days_waiting": business_days_between(ln.arrived_at.date(), on) if ln.arrived_at else None}


@nt_remind_check("AP-REQUEST")
@nt_remind_check("AP-COOP-REQUEST")
def ap_remind_check(item) -> dict:
    """리마인더 확인(7.10절): `{open, days_waiting}`."""
    from plant_common.db.engine import current_session

    return ap_remind_check_for(current_session(), item.ref_seq, item.dedup_key)


def ap_retain_overdue_count(*, session: Session | None = None) -> dict:
    s = S(session)
    return {"docs": s.scalar(select(func.count()).select_from(ApDoc).where(ApDoc.retain_until < today())) or 0}
