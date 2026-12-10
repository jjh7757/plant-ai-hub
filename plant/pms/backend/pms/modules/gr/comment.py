"""04 댓글 (설계서 04 6.5절 `dv_comment`, 9.2절 `comment_add`·`comment_list`).

주인 종류: `ISSUE`(이슈 상세의 댓글 탭), `TASK`(02·03의 작업 댓글), `DVDOC`(산출물 — 04-15의 댓글 탭. 쓰면 등록자에게 알림 DV-01). 목록은 `services.comment_list`다.
부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..pj.models import WbTask
from .models import DvComment, DvDoc, IsIssue

OWNER_KINDS = ("DVDOC", "ISSUE", "TASK")
MAX_LEN = 4000


def add(s: Session, *, owner_kind: str, owner_key: str | int, pjt_seq: int | None, body: str, user_seq: int | None = None) -> dict:
    """댓글 쓰기. 본문은 비면 안 되고 4000자 안이다. 주인이 이슈면 있는 이슈여야 하고(취소된 이슈는 조회만, 4.3절) 프로젝트가 맞아야 한다.
    출력 `{"comment_seq": int}`."""
    kind = (owner_kind or "").strip().upper()
    if kind not in OWNER_KINDS:
        raise Invalid(f"댓글을 달 수 없는 대상입니다({owner_kind}).")
    text = (body or "").strip()
    if not text:
        raise Invalid("댓글 내용을 넣으십시오.")
    if len(text) > MAX_LEN:
        raise Invalid(f"댓글은 {MAX_LEN}자까지 쓸 수 있습니다.")
    key = str(owner_key)
    if kind == "ISSUE":
        issue = s.get(IsIssue, int(key)) if key.isdigit() else None
        if issue is None:
            raise NotFound("이슈를 찾을 수 없습니다.")
        if code_name(issue.status_cd, session=s) == "취소":
            raise Conflict("취소된 이슈에는 댓글을 달 수 없습니다.")
        pjt_seq = issue.pjt_seq
    elif kind == "TASK":
        t = s.get(WbTask, int(key)) if key.isdigit() else None
        if t is None:
            raise NotFound("작업을 찾을 수 없습니다.")
        pjt_seq = t.pjt_seq
    else:
        doc = s.get(DvDoc, int(key)) if key.isdigit() else None
        if doc is None or doc.is_deleted:
            raise NotFound("산출물 글을 찾을 수 없습니다.")
        pjt_seq = doc.pjt_seq
    c = DvComment(owner_kind=kind, owner_key=key, pjt_seq=pjt_seq, body=text, is_deleted=False, created_by=user_seq)
    s.add(c)
    s.flush()
    if kind == "DVDOC":  # DV-01(산출물 댓글): 등록자에게 즉시, 본인 댓글은 뺀다(04 5.14절 규칙 4)
        from . import deliv

        deliv.notify_comment(s, doc=doc, comment_seq=c.comment_seq, user_seq=user_seq)
    return {"comment_seq": c.comment_seq}


def remove(s: Session, *, comment_seq: int, user_seq: int) -> dict:
    """내 댓글 삭제(5.8절 댓글 목록): 쓴 사람만 지운다. `is_deleted`만 켠다."""
    c = s.get(DvComment, comment_seq)
    if c is None or c.is_deleted:
        raise NotFound("댓글을 찾을 수 없습니다.")
    if c.created_by != user_seq:
        raise Forbidden("내가 쓴 댓글만 삭제할 수 있습니다.")
    c.is_deleted = True
    s.flush()
    return {"comment_seq": c.comment_seq, "removed": True}


def counts(s: Session, owner_kind: str, owner_keys: list[str | int]) -> dict[str, int]:
    """주인마다 지우지 않은 댓글 수(목록의 `댓글` 열). 키는 문자열."""
    from sqlalchemy import func

    keys = [str(k) for k in owner_keys]
    if not keys:
        return {}
    rows = s.execute(select(DvComment.owner_key, func.count()).where(DvComment.owner_kind == owner_kind, DvComment.owner_key.in_(keys),
                                                                    DvComment.is_deleted == False)  # noqa: E712
                     .group_by(DvComment.owner_key)).all()
    return {r[0]: r[1] for r in rows}
