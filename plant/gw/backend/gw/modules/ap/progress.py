"""03-11 결재진행조회의 읽기 (그룹웨어 03 5.11절, 8.4절). 결재관리자가 멈춘 문서를 찾는 화면이다.

- **본문·첨부·의견·댓글을 내지 않는다**. 이 처리는 `ap_can_view`를 거치지 않는 대신(결재관리자는 관계가 없으면 문서를 못 연다, 7.6절) 내용이 되는 칸이 출력에 아예 없다.
- 제목: 통제기술 문서이고 보는 사람에게 등급 자격이 없으면 `***`. **시스템관리자 권한이 있는 사람에게는 제목 열이 없다**(`title`이 None, 개요 8절).
- `in_group(user, 'APPRADMIN')`을 처리 안에서 다시 본다(규칙 ⑤. 2단계 인증 조건 포함). 화면 권한표에는 보안감사의 읽기가 있으나 규칙 ⑤가 처리 안에서 결재관리자만 통과시켜
  더 막는 쪽을 골랐다(보고).
- 고른 문서마다 `ap_view_log`에 한 줄(경로 `결재진행조회`, 관계 `결재관리자`, 결과 `보기`)을 남긴다(`ap_progress_lines`). 목록 조회만으로는 남기지 않는다.
- 이 화면에서 03-04로 가는 길은 없다. 처리는 커밋하지 않는다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound

from gw.core import dept_tree, emp_get, emp_of_user, env_int, in_group
from gw.modules.al.services import delegate_of
from gw.modules.nt.services import business_days_between

from . import hooks
from .boxes import mask_title
from .models import ApDoc, ApLine
from .util import C, ST_DONE, ST_DRAFT, ST_RUN, N, S, current_line, lines_of, now, today
from .view import write_view_log


def _need_admin(s: Session, user_seq: int) -> None:
    if not in_group(user_seq, "APPRADMIN", session=s):
        raise Forbidden("결재관리자만 볼 수 있습니다.")


def _dept_scope(s: Session, dept_cd: str, include_sub: bool) -> set[str]:
    if not include_sub:
        return {dept_cd}
    rows = dept_tree(None, False, session=s)
    scope, grew = {dept_cd}, True
    while grew:
        grew = False
        for r in rows:
            if r["up_dept_cd"] in scope and r["dept_cd"] not in scope:
                scope.add(r["dept_cd"])
                grew = True
    return scope


def stuck_reason(s: Session, doc: ApDoc, cur: ApLine | None, day: date) -> tuple[str | None, int | None]:
    """멈춘 사유(5.11절 시트): 칸의 `blocked_reason`(`AP.DAILY` 단계 4와 `ap_on_org_change`가 맞춘다) → `보류 n영업일` → `대기 n영업일`.
    보류·대기는 `ap.hold_aged_biz_days`(3) 영업일 이상일 때. `(사유, 대기 영업일)`."""
    if cur is None or doc.status != C("3501", ST_RUN, s):
        return None, None
    limit = env_int("ap.hold_aged_biz_days", 3, session=s)
    held = N(cur.status, s) == "보류"
    since = doc.hold_since if held else cur.arrived_at
    waited = business_days_between(since.date(), day) if since else None
    if cur.blocked_reason:
        return cur.blocked_reason, waited
    if waited is not None and waited >= limit:
        return (f"보류 {waited}영업일" if held else f"대기 {waited}영업일"), waited
    return None, waited


def ap_progress_search(user_seq: int, from_date: date | datetime, to_date: date | datetime, *, form_seq: int | None = None,
                       status: str | None = "진행", dept_cd: str | None = None, include_sub: bool = False, doc_id: str | None = None,
                       stuck_only: bool = False, session: Session | None = None) -> dict:
    """조회조건: 상신 기간★, 양식, 문서상태(기본 `진행`, None·`전체`는 임시저장 뺀 전부), 기안 부서(☐아래 부서 포함), 결재 문서 ID, ☐멈춘 문서만.
    `{show_title, rows}`. 한 줄: `{doc_id, form_name, sec_grade, title, drafter_label, submitted_at, status, badge, current{line_no, line_kind, emp_no, label,
    arrived_at, wait_days}, delegate{emp_no, name}|None, stuck_reason, erp_reply}`.
    `title`은 통제기술이고 자격이 없으면 `***`, 시스템관리자 권한이 있으면 None(`show_title` 거짓). 본문·첨부·의견은 없다."""
    s = S(session)
    _need_admin(s, user_seq)
    if not from_date or not to_date:
        raise Invalid("상신 기간을 입력하십시오.")
    lo = from_date.date() if isinstance(from_date, datetime) else from_date
    hi = to_date.date() if isinstance(to_date, datetime) else to_date
    day = today()
    me = emp_of_user(user_seq, session=s)
    show_title = not in_group(user_seq, "SYSADMIN", session=s)
    draft = C("3501", ST_DRAFT, s)
    q = select(ApDoc).where(ApDoc.doc_id.is_not(None), ApDoc.status != draft, ApDoc.submitted_at >= datetime.combine(lo, datetime.min.time()),
                            ApDoc.submitted_at < datetime.combine(hi + timedelta(days=1), datetime.min.time()))
    if status and status != "전체":
        q = q.where(ApDoc.status == C("3501", status, s))
    if form_seq is not None:
        q = q.where(ApDoc.form_seq == form_seq)
    if dept_cd:
        q = q.where(ApDoc.draft_dept_cd.in_(_dept_scope(s, dept_cd, include_sub)))
    if doc_id:
        q = q.where(ApDoc.doc_id == doc_id.strip())
    rows = []
    for d in s.scalars(q.order_by(ApDoc.submitted_at.desc(), ApDoc.doc_seq.desc())):
        lines = lines_of(s, d.doc_seq)
        cur = current_line(s, d, lines)
        reason, waited = stuck_reason(s, d, cur, day)
        if stuck_only and not reason:
            continue
        current = delegate = None
        if cur is not None:
            current = {"line_no": cur.line_no, "line_kind": N(cur.line_kind, s), "emp_no": cur.emp_no,
                       "label": f"{cur.name_snap} {cur.grade_name_snap}".strip(), "arrived_at": cur.arrived_at, "wait_days": waited}
            dd = delegate_of(cur.emp_no, day, d.sec_grade, d.drafter_emp_no, session=s) if cur.line_no > 0 else {"none": True}
            if not dd["none"]:
                delegate = {"emp_no": dd["delegate_emp_no"], "name": (emp_get(dd["delegate_emp_no"], session=s) or {}).get("name")}
        erp = None
        if N(d.origin_kind, s) == "연동" and d.status == C("3501", ST_DONE, s) and d.ended_at and not (hooks.call_ex("ex_result_of", d.doc_seq) or []):
            erp = f"회신 없음 {int((now() - d.ended_at).total_seconds() // 3600)}시간"
        rows.append({"doc_id": d.doc_id, "form_name": d.form_name, "sec_grade": N(d.sec_grade, s),
                     "title": mask_title(s, d, me) if show_title else None, "drafter_label": d.drafter_label, "submitted_at": d.submitted_at,
                     "status": N(d.status, s), "badge": N(d.badge, s), "current": current, "delegate": delegate, "stuck_reason": reason,
                     "erp_reply": erp})
    return {"show_title": show_title, "rows": rows}


def ap_progress_lines(doc_id: str, user_seq: int, *, client_ip: str | None = None, session: Session | None = None) -> dict:
    """고른 문서의 결재선(시트 둘째). 순번, 구분, 사람(처리 당시 부서·직책), 상태, 도착·처리 일시, 대결 여부. **의견은 내지 않는다.**
    이 호출이 `ap_view_log`에 한 줄을 남긴다(경로 `결재진행조회`, 관계 `결재관리자`, 결과 `보기`). 없는 문서·임시저장 문서는 `NotFound`."""
    s = S(session)
    _need_admin(s, user_seq)
    d = s.scalars(select(ApDoc).where(ApDoc.doc_id == (doc_id or "").strip())).first()
    if d is None:
        raise NotFound("문서를 찾을 수 없습니다.")
    me = emp_of_user(user_seq, session=s)
    write_view_log(s, doc=d, req_key=d.doc_id, emp=me, user_seq=user_seq, relation="결재관리자", path="결재진행조회", allowed=True, reason=None,
                   client_ip=client_ip)
    show_title = not in_group(user_seq, "SYSADMIN", session=s)
    lines = []
    for ln in lines_of(s, d.doc_seq):
        lines.append({"line_no": ln.line_no, "line_kind": N(ln.line_kind, s), "name": f"{ln.name_snap} {ln.grade_name_snap}".strip(),
                      "dept_name": ln.dept_name_snap, "duty_name": ln.duty_name_snap, "status": N(ln.status, s), "arrived_at": ln.arrived_at,
                      "acted_at": ln.acted_at, "acting_yn": bool(ln.acting_yn), "actor_name": ln.actor_name_snap if ln.acting_yn else None,
                      "blocked_reason": ln.blocked_reason})
    return {"doc_id": d.doc_id, "form_name": d.form_name, "drafter_label": d.drafter_label, "sec_grade": N(d.sec_grade, s),
            "title": mask_title(s, d, me) if show_title else None, "status": N(d.status, s), "lines": lines}
