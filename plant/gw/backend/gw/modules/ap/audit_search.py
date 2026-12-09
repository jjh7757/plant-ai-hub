"""01-24 감사기록조회가 부르는 읽기 (그룹웨어 03 9.2절 "01이 부르는 것", 7.7절, 01 5.24절).

`ap_action_log_search`([결재 처리] 탭), `ap_view_log_search`([문서 열람] 탭), `ap_print_log_search`([문서 인쇄] 탭). 기록은 읽기만 한다(고치는 길이 없다, 8.4절).
- **제목 열**은 등급이 `통제기술`이고 보는 사람에게 그 등급의 자격이 없으면 `***`(01 5.24절 규칙 3). 보는 사람은 `viewer_user_seq`(없으면 지금 요청의 사람,
  그것도 없으면 아무도 자격이 없는 것으로 본다 — 더 막는 쪽). 결재 문서 ID와 양식·등급은 보인다. 인쇄 탭에는 제목 열이 없다.
- 문서 본문과 첨부 내용은 나오지 않는다. 화면 권한(`AUDIT`만 연다, 시스템관리자는 못 연다)은 01 `@screen`이 먼저 판정하며 이 처리는 다시 보지 않는다.
- 기간은 양 끝 날짜를 포함한다. 오래된 것부터, `limit`줄까지.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import context as ctxmod

from gw.core import emp_get, emp_label, emp_of_user, grade_cleared, grade_level

from .models import ApActionLog, ApDoc, ApPrintLog, ApViewLog
from .util import C, N, S, today

LIMIT = 5000


def _range(a: date | datetime, b: date | datetime) -> tuple[datetime, datetime]:
    lo = a if isinstance(a, datetime) else datetime.combine(a, datetime.min.time())
    hi = (b + timedelta(milliseconds=1)) if isinstance(b, datetime) else datetime.combine(b + timedelta(days=1), datetime.min.time())
    return lo, hi


class _Mask:
    """보는 사람의 등급 자격(통제기술) 판정을 한 번만 한다."""

    def __init__(self, s: Session, viewer_user_seq: int | None):
        self.s = s
        uid = viewer_user_seq if viewer_user_seq is not None else ctxmod.current().user_seq
        self.emp = emp_of_user(uid, session=s) if uid is not None else None
        self._ok: bool | None = None

    def title(self, sec_grade: str, title: str) -> str:
        if grade_level(sec_grade, session=self.s) < 4:
            return title
        if self._ok is None:
            self._ok = bool(self.emp and grade_cleared(self.emp, sec_grade, today(), session=self.s)["ok"])
        return title if self._ok else "***"


def ap_action_log_search(from_date: date | datetime, to_date: date | datetime, actor_emp_no: str | None = None, doc_id: str | None = None,
                         action: str | None = None, *, limit: int = LIMIT, viewer_user_seq: int | None = None,
                         session: Session | None = None) -> list[dict]:
    """[결재 처리] 탭. `[{acted_at, doc_id, form_name, sec_grade, title, action, actor_label, acting_yn, orig_emp_no, orig_name, client_ip}]`
    + 더한 칸 `actor_emp_no`·`line_no`. `action`은 처리구분(3504) 이름. 의견(`comment`)은 내지 않는다."""
    s = S(session)
    lo, hi = _range(from_date, to_date)
    q = select(ApActionLog).where(ApActionLog.acted_at >= lo, ApActionLog.acted_at < hi)
    if actor_emp_no:
        q = q.where(ApActionLog.actor_emp_no == actor_emp_no)
    if doc_id:
        q = q.where(ApActionLog.doc_id == doc_id.strip())
    if action:
        q = q.where(ApActionLog.action == C("3504", action, s))
    mask = _Mask(s, viewer_user_seq)
    out = []
    for r in s.scalars(q.order_by(ApActionLog.acted_at, ApActionLog.act_seq).limit(limit)):
        orig = (emp_get(r.orig_emp_no, session=s) or {}).get("name") if r.orig_emp_no else None
        out.append({"acted_at": r.acted_at, "doc_id": r.doc_id, "form_name": r.form_name, "sec_grade": N(r.sec_grade, s),
                    "title": mask.title(r.sec_grade, r.title_snap), "action": N(r.action, s), "actor_label": r.actor_label,
                    "acting_yn": bool(r.acting_yn), "orig_emp_no": r.orig_emp_no, "orig_name": orig, "client_ip": r.client_ip,
                    "actor_emp_no": r.actor_emp_no, "line_no": r.line_no})
    return out


def ap_view_log_search(from_date: date | datetime, to_date: date | datetime, viewer_emp_no: str | None = None, doc_id: str | None = None,
                       result: str | None = None, *, limit: int = LIMIT, viewer_user_seq: int | None = None,
                       session: Session | None = None) -> list[dict]:
    """[문서 열람] 탭. `[{viewed_at, doc_id(없는 문서는 요청한 값 `req_key`), form_name, sec_grade, title(가림), viewer_label, path, result, deny_reason,
    client_ip}]` + 더한 칸 `relation`·`viewer_emp_no`. 없는 문서를 요청한 줄은 요청한 값만 보인다(양식·등급·제목 없음). `result`는 `보기`·`거부`."""
    s = S(session)
    lo, hi = _range(from_date, to_date)
    q = (select(ApViewLog, ApDoc).outerjoin(ApDoc, ApDoc.doc_seq == ApViewLog.doc_seq)
         .where(ApViewLog.viewed_at >= lo, ApViewLog.viewed_at < hi))
    if viewer_emp_no:
        q = q.where(ApViewLog.viewer_emp_no == viewer_emp_no)
    if doc_id:
        q = q.where((ApDoc.doc_id == doc_id.strip()) | (ApViewLog.req_key == doc_id.strip()))
    if result:
        q = q.where(ApViewLog.result == C("3507", result, s))
    mask = _Mask(s, viewer_user_seq)
    out = []
    for v, d in s.execute(q.order_by(ApViewLog.viewed_at, ApViewLog.view_seq).limit(limit)):
        out.append({"viewed_at": v.viewed_at, "doc_id": d.doc_id if (d is not None and d.doc_id) else v.req_key,
                    "form_name": d.form_name if d is not None else None, "sec_grade": N(d.sec_grade, s) if d is not None else None,
                    "title": mask.title(d.sec_grade, d.title) if d is not None else None,
                    "viewer_label": emp_label(v.viewer_emp_no, "dept", session=s), "path": N(v.path, s), "result": N(v.result, s),
                    "deny_reason": N(v.deny_reason, s), "client_ip": v.client_ip, "relation": v.relation,
                    "viewer_emp_no": v.viewer_emp_no})
    return out


def ap_print_log_search(from_date: date | datetime, to_date: date | datetime, emp_no: str | None = None, doc_id: str | None = None, *,
                        limit: int = LIMIT, session: Session | None = None) -> list[dict]:
    """[문서 인쇄] 탭. `[{printed_at, doc_id, form_name, sec_grade, emp_label, watermark_yn, seal_use_no, pages, result, deny_reason, client_ip}]`.
    제목 열이 없다(인쇄 기록은 제목을 내지 않는다)."""
    s = S(session)
    lo, hi = _range(from_date, to_date)
    q = (select(ApPrintLog, ApDoc).outerjoin(ApDoc, ApDoc.doc_seq == ApPrintLog.doc_seq)
         .where(ApPrintLog.printed_at >= lo, ApPrintLog.printed_at < hi))
    if emp_no:
        q = q.where(ApPrintLog.emp_no == emp_no)
    if doc_id:
        q = q.where(ApPrintLog.doc_id == doc_id.strip())
    out = []
    for p, d in s.execute(q.order_by(ApPrintLog.printed_at, ApPrintLog.print_seq).limit(limit)):
        out.append({"printed_at": p.printed_at, "doc_id": p.doc_id, "form_name": d.form_name if d is not None else None,
                    "sec_grade": N(p.sec_grade, s), "emp_label": emp_label(p.emp_no, "dept", session=s),
                    "watermark_yn": bool(p.watermark_yn), "seal_use_no": p.seal_use_no, "pages": p.pages, "result": N(p.result, s),
                    "deny_reason": p.deny_reason, "client_ip": p.client_ip})
    return out
