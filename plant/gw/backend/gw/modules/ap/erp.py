"""ERP 쪽 자리 (그룹웨어 03 7.12절, 9.2절): `ap_on_erp_result`, `ap_close_by_erp`."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .models import ApDoc
from .notify import close_all_requests, notify_erp_result
from .util import C, N, S, ST_RECALL, ST_RUN, SYSTEM, add_years, get_doc, lines_of, log_action, now
from .util import LS_END
from gw.modules.fm.services import form_retain_years


def ap_on_erp_result(doc_seq: int, reply: dict[str, Any], *, session: Session | None = None) -> None:
    """04가 IF-GW-04 회신을 저장한 같은 트랜잭션에서 부른다. 처리 이력 `ERP회신`(`detail_json`에 회신 순번·구분)과 `AP-ERP-RESULT`.
    문서 상태는 바꾸지 않는다(확정실패여도 완료, 확정취소여도 완료). 회신마다 한다."""
    s = S(session)
    doc = get_doc(s, doc_seq)
    log_action(s, doc, "ERP회신", actor_emp_no=SYSTEM, detail={"reply_serl": reply.get("reply_serl"), "kind": reply.get("kind")})
    notify_erp_result(s, doc, reply)


def ap_close_by_erp(doc_seq: int, reason: str, event_serl: int | None = None, *, session: Session | None = None) -> dict:
    """ERP가 상신 이벤트를 409로 거절했을 때 04가 부른다. 문서를 `회수`로 닫는다(차례인 칸과 뒤 칸 `종료`). 처리자 `SYSTEM`,
    `ex_emit`은 부르지 않는다. 진행이 아니면 바꾸지 않고 `{closed: False, status}`. 돌려주는 값 `{closed, status}`."""
    s = S(session)
    doc = get_doc(s, doc_seq, lock=True)
    if doc.status != C("3501", ST_RUN, s):
        return {"closed": False, "status": N(doc.status, s)}
    t = now()
    lines = lines_of(s, doc_seq)
    end = C("3503", LS_END, s)
    for ln in lines:
        if doc.current_line_no is not None and ln.line_no >= doc.current_line_no:
            ln.status = end
    doc.status = C("3501", ST_RECALL, s)
    doc.badge, doc.current_line_no, doc.hold_since, doc.ended_at = None, None, None, t
    doc.retain_until = add_years(t.date(), form_retain_years(doc.form_seq, session=s))
    doc.row_ver += 1
    s.flush()
    log_action(s, doc, "ERP거절", actor_emp_no=SYSTEM, line_no=0, comment=(reason or "")[:1000],
               detail={"event_serl": event_serl} if event_serl is not None else None)
    close_all_requests(s, doc, lines)
    return {"closed": True, "status": ST_RECALL}
