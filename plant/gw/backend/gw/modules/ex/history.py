"""04-04 연동문서이력조회와 04-05 연동작성건조회의 읽기 처리 (그룹웨어 04 5.4·5.5절, 7.9절, 8.1·8.3절).

- **본문·의견·첨부 내용은 어느 곳에도 없다.** 04-04에서 03-04로 가는 링크도 없다. 시스템관리자 권한이 있는 사람에게는 제목이 없고(`show_title` 거짓),
  04-05의 접속 IP는 보안감사의 것이라 시스템관리자에게 내지 않는다(`show_ip` 거짓). 열을 숨기는 것은 화면이 아니라 이 처리가 한다.
- 어긋남은 조회 때 판정하고 저장하지 않는다(7.9절). `완료인데 회신 없음`의 기다림은 03의 `ap.erp_reply_wait_hours`를 같이 쓴다.
- 조회 결과는 건수 배지(전체·진행·완료·반려·회수·어긋남)를 함께 준다. 처리는 커밋하지 않는다.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound

from gw.core import emp_get, emp_label, emp_of_user, in_group

from ..ap.boxes import mask_title
from ..ap.models import ApDoc
from ..ap.services import doc_get
from ..sy.attach_services import attach_import_status
from ..sy.services import env_int
from .mapping import map_fields, shown_value
from .models import ExDocMap, ExDraft, ExDraftReject, ExEvent, ExLink, ExOpenLog, ExReply

GAPS = ("완료인데 회신 없음", "통지 미해결", "ERP 거절로 닫힘", "확정실패 미해결", "확정취소")
REPLY_NONE = "회신 없음"
LIMIT = 2000


def _label(s: Session, emp_no: str | None) -> str | None:
    return emp_label(emp_no, "dept", session=s) if emp_no else None


def _name(s: Session, emp_no: str | None) -> str | None:
    return emp_label(emp_no, "short", session=s) if emp_no else None


# ---------------------------------------------------------------- 어긋남 (5.4절 표)


def link_gaps(s: Session, l: ExLink, at: datetime) -> list[str]:
    """한 연동 문서의 어긋남 종류(5.4절 판정 표)."""
    out = []
    state = code_name(l.link_state, session=s)
    notify = code_name(l.notify_state, session=s)
    last = code_name(l.last_reply_kind, session=s)
    wait_h = env_int("ap.erp_reply_wait_hours", 2, session=s)
    if state == "완료" and l.done_acked_yn and not l.reply_cnt and l.ended_at and l.ended_at + timedelta(hours=wait_h) <= at:
        out.append(GAPS[0])
    warn = timedelta(minutes=env_int("ex.notify_warn_min", 10, session=s))
    if notify in ("실패", "취소") or (notify == "대기" and l.notify_wait_since and l.notify_wait_since + warn <= at):
        out.append(GAPS[1])
    if state == "ERP거절":
        out.append(GAPS[2])
    if last == "확정실패" and l.last_reply_at and l.last_reply_at + timedelta(hours=env_int("ex.fail_open_hours", 24, session=s)) <= at:
        out.append(GAPS[3])
    if last == "확정취소":
        out.append(GAPS[4])
    return out


# ---------------------------------------------------------------- 04-04 연동 문서


def search_links(s: Session, user: Any, cond: dict, at: datetime | None = None) -> dict:
    """조회조건(5.4절): 상신 기간★, 문서 종류, ERP 문서 번호, 결재 문서 ID, 문서번호, 연동문서상태, ERP 처리 결과, 통지상태, ☐어긋난 건만, 어긋남 종류.
    `{show_title, rows, counts}`. 제목은 시스템관리자에게 없다(`show_title` 거짓이면 `title` 키가 없다), 통제기술이고 등급 자격이 없으면 `***`."""
    at = at or clock.now()
    lo, hi = cond.get("submitted_from"), cond.get("submitted_to")
    if not lo or not hi:
        raise Invalid("상신 기간을 입력하십시오.")
    lo_dt = datetime.combine(lo, time.min) if isinstance(lo, date) and not isinstance(lo, datetime) else lo
    hi_dt = (datetime.combine(hi, time.min) if isinstance(hi, date) and not isinstance(hi, datetime) else hi) + timedelta(days=1)
    q = select(ExLink).where(ExLink.submitted_at >= lo_dt, ExLink.submitted_at < hi_dt)
    if cond.get("map_seq"):
        q = q.where(ExLink.map_seq == int(cond["map_seq"]))
    if cond.get("doc_kind_cd"):
        q = q.where(ExLink.doc_kind_cd == cond["doc_kind_cd"].strip())
    if cond.get("erp_doc_no"):
        q = q.where(ExLink.erp_doc_no.contains(cond["erp_doc_no"].strip()))
    if cond.get("doc_id"):
        q = q.where(ExLink.doc_id == cond["doc_id"].strip())
    if cond.get("doc_no"):
        q = q.where(ExLink.doc_no.contains(cond["doc_no"].strip()))
    if cond.get("link_state"):
        q = q.where(ExLink.link_state == cond["link_state"])
    if cond.get("notify_state"):
        q = q.where(ExLink.notify_state == cond["notify_state"])
    rr = cond.get("reply_result")
    if rr == REPLY_NONE:
        q = q.where(ExLink.last_reply_kind.is_(None))
    elif rr:
        q = q.where(ExLink.last_reply_kind == code("4506", rr, session=s))
    show_title = not in_group(user, "SYSADMIN", session=s)
    emp = emp_of_user(getattr(user, "user_seq", user), session=s)
    found = list(s.scalars(q.order_by(ExLink.submitted_at.desc(), ExLink.link_seq.desc()).limit(LIMIT)))
    counts = {"all": 0, "run": 0, "done": 0, "closed": 0, "gap": 0, **{f"gap{i + 1}": 0 for i in range(len(GAPS))}}
    rows = []
    for l in found:
        gaps = link_gaps(s, l, at)
        st = code_name(l.link_state, session=s)
        counts["all"] += 1
        counts["run"] += st == "진행"
        counts["done"] += st == "완료"
        counts["closed"] += st in ("반려", "회수")
        if gaps:
            counts["gap"] += 1
        for g in gaps:
            counts[f"gap{GAPS.index(g) + 1}"] += 1
        if cond.get("gap_only") and not gaps:
            continue
        if cond.get("gap_kind") and cond["gap_kind"] not in gaps:
            continue
        rows.append(_link_row(s, l, gaps, show_title, emp))
    return {"show_title": show_title, "rows": rows, "counts": counts}


def _link_row(s: Session, l: ExLink, gaps: list[str], show_title: bool, emp: str | None) -> dict:
    doc = s.get(ApDoc, l.doc_seq)
    sent = list(s.scalars(select(ExEvent.send_state).where(ExEvent.link_seq == l.link_seq)))
    ok_state = code("4507", "성공", session=s)
    st = code_name(l.link_state, session=s)
    row = {"link_seq": l.link_seq, "doc_kind_cd": l.doc_kind_cd, "erp_doc_no": l.erp_doc_no, "appr_round": l.appr_round, "doc_id": l.doc_id,
           "doc_no": l.doc_no or "미부여", "form_name_snap": l.form_name_snap, "sec_grade": l.sec_grade, "drafter": _label(s, l.drafter_emp_no),
           "submitted_at": l.submitted_at, "link_state": l.link_state,
           "badge": code_name(doc.badge, session=s) if (doc is not None and st == "진행" and doc.badge) else None,
           "events": f"{len(sent)} / {sum(1 for x in sent if x == ok_state)}", "last_notified_at": l.last_notified_at,
           "notify_state": l.notify_state, "last_reply_kind": l.last_reply_kind, "slip_no": l.slip_no, "acct_slip_no": l.acct_slip_no,
           "confirmed_at": l.confirmed_at, "last_reply_at": l.last_reply_at, "gaps": ", ".join(gaps) or None}
    if show_title:
        row["title"] = mask_title(s, doc, emp) if doc is not None else None
    return row


def link_of(s: Session, link_seq: Any) -> ExLink:
    l = s.get(ExLink, int(link_seq)) if link_seq not in (None, "") else None
    if l is None:
        raise NotFound("이미 없는 연동 문서입니다. 다시 조회하십시오.")
    return l


def link_events(s: Session, link_seq: int) -> list[dict]:
    """탭 [이벤트]: `ex_event`. 의견 내용은 없고 "의견 실음"만 있다."""
    out = []
    for e in s.scalars(select(ExEvent).where(ExEvent.link_seq == link_seq).order_by(ExEvent.event_serl)):
        out.append({"event_serl": e.event_serl, "event_kind": e.event_kind, "actor": _name(s, e.actor_emp_no) or e.actor_name,
                    "line_no": e.line_no, "line_kind": e.line_kind, "acting": ("대결 (원 결재자 " + (_name(s, e.orig_emp_no) or e.orig_emp_no) + ")") if e.acting_yn else None,
                    "comment_sent_yn": bool(e.comment_sent_yn), "event_at": e.event_at, "send_state": e.send_state, "http_status": e.http_status,
                    "acked_at": e.acked_at, "last_error": (e.last_error or None) and e.last_error[:200]})
    return out


def link_replies(s: Session, l: ExLink) -> list[dict]:
    """탭 [회신]: `ex_reply`(늦게 온 작은 순번 포함). 처리결과 필드는 04-02 [처리 결과]의 이름과 값."""
    defs = map_fields(l.map_seq, "처리결과", session=s)
    out = []
    for r in s.scalars(select(ExReply).where(ExReply.link_seq == l.link_seq).order_by(ExReply.reply_serl, ExReply.recv_no)):
        try:
            res = json.loads(r.result_json) if r.result_json else {}
        except ValueError:
            res = {}
        shown = "; ".join(f"{f['label']} {shown_value(f, res[f['key']])}" for f in defs if res.get(f["key"]) not in (None, ""))
        out.append({"reply_serl": r.reply_serl, "recv_no": r.recv_no, "reply_kind": r.reply_kind, "applied_yn": bool(r.applied_yn),
                    "reason": r.reason, "result_text": shown or None, "received_at": r.received_at, "if_request_id": r.if_request_id})
    return out


def link_rounds(s: Session, l: ExLink) -> list[dict]:
    """탭 [회차]: 같은 문서 종류 + ERP 문서 번호의 모든 회차(03 03-07의 ERP 회차 관계와 같은 값). 결재 문서가 되지 못한 작성 건 회차도 보인다."""
    out: dict[int, dict] = {}
    for d in s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == l.doc_kind_cd, ExDraft.erp_doc_no == l.erp_doc_no).order_by(ExDraft.appr_round, ExDraft.draft_seq)):
        out[d.draft_seq] = {"appr_round": d.appr_round, "draft_no": d.draft_no, "draft_status": d.status, "doc_id": None, "link_state": None,
                            "last_reply_kind": None, "draft_seq": d.draft_seq}
    for x in s.scalars(select(ExLink).where(ExLink.doc_kind_cd == l.doc_kind_cd, ExLink.erp_doc_no == l.erp_doc_no)):
        row = out.setdefault(x.draft_seq, {"appr_round": x.appr_round, "draft_no": None, "draft_status": None, "draft_seq": x.draft_seq})
        row.update(doc_id=x.doc_id, link_state=x.link_state, last_reply_kind=x.last_reply_kind)
    return sorted(out.values(), key=lambda r: (r["appr_round"], r["draft_seq"]))


# ---------------------------------------------------------------- 04-05 작성 건


def _draft_row(s: Session, d: ExDraft, show_ip: bool) -> dict:
    att = attach_import_status(d.attach_group_seq, session=s) if d.attach_group_seq else None
    denied = s.scalar(select(func.count()).select_from(ExOpenLog).where(ExOpenLog.draft_seq == d.draft_seq,
                                                                         ExOpenLog.result == code("4502", "다른사람", session=s))) or 0
    first_open = s.scalar(select(func.min(ExOpenLog.opened_at)).where(ExOpenLog.draft_seq == d.draft_seq, ExOpenLog.result == code("4502", "성공", session=s)))
    doc = doc_get(d.doc_seq, session=s) if d.doc_seq else None
    return {"draft_seq": d.draft_seq, "draft_no": d.draft_no, "doc_kind_cd": d.doc_kind_cd, "erp_doc_no": d.erp_doc_no, "appr_round": d.appr_round,
            "drafter": _label(s, d.drafter_emp_no), "draft_dept_cd": d.draft_dept_cd, "received_at": d.received_at, "expires_at": d.expires_at,
            "status": d.status, "token_issue_cnt": d.token_issue_cnt, "first_open_at": first_open, "submitted_at": d.submitted_at,
            "doc_id": doc["doc_id"] if doc else None, "attach_count": d.attach_count,
            "attach_state": ("받는 중" if att["pending"] else "실패" if att["failed"] else "완료") if att else None,
            "suggest_block_cnt": d.suggest_block_cnt, "open_deny_cnt": int(denied), "close_reason": d.close_reason}


def search_drafts(s: Session, user: Any, cond: dict) -> dict:
    """5.5절 조회조건: 받은 기간★, 문서 종류, ERP 문서 번호, 작성 건 번호, 기안자, 작성건상태, ☐거부 기록이 있는 건만.
    `{show_ip, drafts, opens, rejects}`. 접속 IP는 시스템관리자에게 내지 않는다(`show_ip` 거짓이면 `client_ip` 키가 없다). 토큰·토큰 해시는 어디에도 없다."""
    lo, hi = cond.get("received_from"), cond.get("received_to")
    if not lo or not hi:
        raise Invalid("받은 기간을 입력하십시오.")
    lo_dt = datetime.combine(lo, time.min) if not isinstance(lo, datetime) else lo
    hi_dt = (datetime.combine(hi, time.min) if not isinstance(hi, datetime) else hi) + timedelta(days=1)
    show_ip = not in_group(user, "SYSADMIN", session=s)
    q = select(ExDraft).where(ExDraft.received_at >= lo_dt, ExDraft.received_at < hi_dt)
    if cond.get("map_seq"):
        q = q.where(ExDraft.map_seq == int(cond["map_seq"]))
    if cond.get("erp_doc_no"):
        q = q.where(ExDraft.erp_doc_no.contains(cond["erp_doc_no"].strip()))
    if cond.get("draft_no"):
        q = q.where(ExDraft.draft_no == cond["draft_no"].strip())
    if cond.get("drafter_emp_no"):
        q = q.where(ExDraft.drafter_emp_no == cond["drafter_emp_no"].strip())
    if cond.get("status"):
        q = q.where(ExDraft.status == cond["status"])
    drafts = []
    for d in s.scalars(q.order_by(ExDraft.received_at.desc(), ExDraft.draft_seq.desc()).limit(LIMIT)):
        row = _draft_row(s, d, show_ip)
        if cond.get("reject_only") and not row["open_deny_cnt"]:
            continue
        drafts.append(row)
    return {"show_ip": show_ip, "drafts": drafts, "opens": open_log_rows(s, lo_dt, hi_dt, cond, show_ip), "rejects": reject_rows(s, lo_dt, hi_dt, cond)}


def open_log_rows(s: Session, lo: datetime, hi: datetime, cond: dict, show_ip: bool, draft_seq: int | None = None) -> list[dict]:
    q = select(ExOpenLog).where(ExOpenLog.opened_at >= lo, ExOpenLog.opened_at < hi)
    if draft_seq is not None:
        q = q.where(ExOpenLog.draft_seq == draft_seq)
    if cond.get("draft_no"):
        q = q.where(ExOpenLog.req_draft_no == cond["draft_no"].strip())
    out = []
    for x in s.scalars(q.order_by(ExOpenLog.opened_at.desc(), ExOpenLog.open_seq.desc()).limit(LIMIT)):
        who = None
        if x.emp_no:
            who = f"{(emp_get(x.emp_no, session=s) or {}).get('name') or x.emp_no} / {x.emp_no}"
        row = {"open_seq": x.open_seq, "opened_at": x.opened_at, "req_draft_no": x.req_draft_no, "result": x.result, "who": who,
               "session_hash": (x.session_hash or "")[:12] or None}
        if show_ip:
            row["client_ip"] = x.client_ip
        out.append(row)
    return out


def reject_rows(s: Session, lo: datetime, hi: datetime, cond: dict) -> list[dict]:
    q = select(ExDraftReject).where(ExDraftReject.received_at >= lo, ExDraftReject.received_at < hi)
    if cond.get("map_seq"):
        m = s.get(ExDocMap, int(cond["map_seq"]))
        q = q.where(ExDraftReject.doc_kind_cd == (m.doc_kind_cd if m else "-"))
    if cond.get("erp_doc_no"):
        q = q.where(ExDraftReject.erp_doc_no.contains(cond["erp_doc_no"].strip()))
    return [{"rej_seq": x.rej_seq, "received_at": x.received_at, "doc_kind_cd": x.doc_kind_cd, "erp_doc_no": x.erp_doc_no, "appr_round": x.appr_round,
             "drafter_emp_no": x.drafter_emp_no, "http_status": x.http_status, "reason_cd": x.reason_cd, "message": x.message,
             "if_request_id": x.if_request_id}
            for x in s.scalars(q.order_by(ExDraftReject.received_at.desc(), ExDraftReject.rej_seq.desc()).limit(LIMIT))]

