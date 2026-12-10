"""03-06 열람이력 창의 읽기 (그룹웨어 03 5.6절, 7.7절).

열 수 있는 사람(5.6절 규칙 ①): 그 문서를 지금 볼 수 있는(7.6절) 기안자, 결재·협조 칸의 원 결재자, 그 문서의 칸을 처리한 대결자 — `ap_can_view`의 `can_history`.
수신자·열람자·관계 없는 사람은 열 수 없다(`Forbidden`. 볼 수 없는 문서는 `NotFound`). 보안감사는 이 창 대신 01-24에서 기록을 본다.
접속 IP는 이 창에 보이지 않는다(규칙 ②). 거부도 보인다(규칙 ③). 이 창을 연 것을 프로그램 사용 기록에 남기는 것은 화면 API(`@screen`)의 몫이다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden

from gw.core import attach_view_list, emp_label

from .models import ApComment, ApPrintLog, ApViewLog
from .util import N, S
from .view import require_view


def _who(s: Session, emp_no: str | None) -> str:
    return emp_label(emp_no, "dept", session=s) if emp_no else ""


def ap_view_history(doc_id: str, user_seq: int, *, session: Session | None = None) -> dict:
    """`{doc_id, title, views[], attachments[], prints[]}`.

    - `views`([문서 열람]): `{viewed_at, viewer_label, relation, path, result, deny_reason}`. 경로 `결재진행조회`의 줄은 관계가 `결재관리자`다("결재관리자 진행 조회").
    - `attachments`([첨부 열람]): 문서 첨부 묶음과 댓글 첨부의 묶음. `{viewed_at, name, file_name, result}`.
    - `prints`([인쇄]): `{printed_at, label, seal_use_no, watermark_yn, options, pages, result, deny_reason}`.
    """
    s = S(session)
    doc, _emp, r = require_view(s, doc_id, user_seq)
    if not r["can_history"]:
        raise Forbidden("열람이력을 볼 수 있는 사람이 아닙니다.")
    views = []
    for v in s.scalars(select(ApViewLog).where(ApViewLog.doc_seq == doc.doc_seq).order_by(ApViewLog.viewed_at, ApViewLog.view_seq)):
        views.append({"viewed_at": v.viewed_at, "viewer_label": _who(s, v.viewer_emp_no), "relation": v.relation,
                      "path": N(v.path, s), "result": N(v.result, s), "deny_reason": N(v.deny_reason, s)})
    groups = [g for g in [doc.attach_group_seq] if g]
    groups += [g for g in s.scalars(select(ApComment.attach_group_seq).where(ApComment.doc_seq == doc.doc_seq,
                                                                            ApComment.attach_group_seq.is_not(None)))]
    atts = []
    for g in groups:
        for a in attach_view_list(g, session=s):
            atts.append({"viewed_at": a["viewed_at"], "name": a["name"], "file_name": a["file_name"], "result": a["result"]})
    atts.sort(key=lambda a: a["viewed_at"])
    prints = [{"printed_at": p.printed_at, "label": _who(s, p.emp_no), "seal_use_no": p.seal_use_no, "watermark_yn": bool(p.watermark_yn),
               "options": p.options, "pages": p.pages, "result": N(p.result, s), "deny_reason": p.deny_reason}
              for p in s.scalars(select(ApPrintLog).where(ApPrintLog.doc_seq == doc.doc_seq).order_by(ApPrintLog.printed_at,
                                                                                                    ApPrintLog.print_seq))]
    return {"doc_id": doc.doc_id, "title": doc.title, "views": views, "attachments": atts, "prints": prints}
