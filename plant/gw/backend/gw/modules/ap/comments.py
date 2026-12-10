"""결재 댓글 (그룹웨어 03 7.3절 "결재 댓글", 5.4절, 7.10절 `AP-COMMENT`).

그 문서를 지금 볼 수 있는 사람(7.6절 `ap_can_view`)이 단다. 진행·완료·반려·회수 모두(임시저장은 아니다). 본인만 지울 수 있고(삭제 표시) 지운 댓글의 내용은
목록에서 사라지고 "삭제된 댓글입니다"와 일시만 남는다. 댓글은 처리 이력에 남기지 않고 `AP-COMMENT`(기안자, 화면만)로 알린다.
처리는 커밋하지 않는다. 볼 수 없는 문서는 `NotFound`(404 한 가지).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden, Invalid, NotFound

from gw.core import attach_list, attach_put, emp_label

from .models import ApComment, ApDoc
from .notify import _name_title, base_params, put, uid
from .util import C, ST_DRAFT, N, S, comment_max, now, snap_of, today
from .view import DENY_MESSAGE, require_view

DELETED_TEXT = "삭제된 댓글입니다"


def comment_rows(s: Session, doc: ApDoc, user_seq: int | None) -> list[dict]:
    """문서 보기(5.4절)가 쓰는 목록. 판정은 부른 쪽이 이미 했다. 오래된 것부터."""
    from gw.core import emp_of_user

    me = emp_of_user(user_seq, session=s) if user_seq else None
    out = []
    for c in s.scalars(select(ApComment).where(ApComment.doc_seq == doc.doc_seq).order_by(ApComment.written_at, ApComment.cmt_seq)):
        gone = bool(c.deleted_yn)
        out.append({"cmt_seq": c.cmt_seq, "writer_emp_no": c.writer_emp_no, "writer_label": c.writer_label,
                    "body": None if gone else c.body, "deleted_yn": gone, "deleted_text": DELETED_TEXT if gone else None,
                    "written_at": c.written_at, "deleted_at": c.deleted_at,
                    "attachments": [] if (gone or not c.attach_group_seq) else attach_list(c.attach_group_seq, session=s),
                    "mine": me is not None and c.writer_emp_no == me and not gone})
    return out


def ap_comment_list(doc_id: str, user_seq: int, *, session: Session | None = None) -> list[dict]:
    """댓글 목록. 볼 수 없는 문서면 `NotFound`."""
    s = S(session)
    doc, _emp, _r = require_view(s, doc_id, user_seq)
    return comment_rows(s, doc, user_seq)


def ap_comment_add(doc_id: str, user_seq: int, body: str, files: list[dict] | None = None, *, session: Session | None = None) -> dict:
    """댓글 쓰기. `files`가 있으면 문서 등급·출처로 01 `attach_put`(`ap_comment`, 03-04 ☐첨부). 길이는 `ap.comment_max_len`.
    기안자가 아닌 사람이 쓰면 기안자에게 `AP-COMMENT`. 돌려주는 값 `{cmt_seq, written_at}`."""
    s = S(session)
    doc, emp, _r = require_view(s, doc_id, user_seq)
    if doc.status == C("3501", ST_DRAFT, s):
        raise Invalid("임시저장 문서에는 댓글을 달 수 없습니다.")
    text = (body or "").strip()
    if not text:
        raise Invalid("댓글 내용을 입력하십시오.")
    if len(text) > comment_max(s):
        raise Invalid(f"댓글은 {comment_max(s)}자까지입니다.")
    c = ApComment(doc_seq=doc.doc_seq, writer_emp_no=emp, writer_label=emp_label(emp, "dept", session=s), body=text,
                  written_at=now(), deleted_yn=False)
    s.add(c)
    s.flush()
    if files:
        gseq, _serls = attach_put(None, files, doc.sec_grade, doc.data_origin, "03", "ap_comment", c.cmt_seq, session=s)
        c.attach_group_seq = gseq
        s.flush()
    if emp != doc.drafter_emp_no:
        p = base_params(s, doc, actor_name=snap_of(s, emp)["name"],
                        actor_label=_name_title(s, emp), ended_at=today())
        put(s, "AP-COMMENT", [(uid(s, doc.drafter_emp_no), "기안자")], doc, p, f"DOC:{doc.doc_id}:C{c.cmt_seq}")
    return {"cmt_seq": c.cmt_seq, "written_at": c.written_at}


def ap_comment_delete(doc_id: str, cmt_seq: int, user_seq: int, *, session: Session | None = None) -> dict:
    """본인 댓글을 지운다(삭제 표시. 행과 첨부는 남는다). 남의 댓글·없는 댓글은 `NotFound`/`Forbidden`. 이미 지웠으면 그대로."""
    s = S(session)
    doc, emp, _r = require_view(s, doc_id, user_seq)
    c = s.get(ApComment, cmt_seq)
    if c is None or c.doc_seq != doc.doc_seq:
        raise NotFound("댓글을 찾을 수 없습니다.")
    if c.writer_emp_no != emp:
        raise Forbidden("본인이 쓴 댓글만 지울 수 있습니다.")
    if not c.deleted_yn:
        c.deleted_yn, c.deleted_at = True, now()
        s.flush()
    return {"cmt_seq": c.cmt_seq, "deleted_at": c.deleted_at}
