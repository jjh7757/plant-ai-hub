"""01-19·01-20이 함께 쓰는 도우미."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...sy.models import SyUser
from ..models import MdWorker


def user_labels(s: Session, user_seqs: set[Any]) -> dict[int, str]:
    """사용자 키 → 작업자 이름(없으면 사용자ID). 개정의 작성자·승인자 칸 표시용."""
    ids = {u for u in user_seqs if u}
    if not ids:
        return {}
    out: dict[int, str] = {}
    for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids))):
        w = s.get(MdWorker, u.worker_seq) if u.worker_seq else None
        out[u.user_seq] = w.worker_name if w else u.user_id
    return out


def view_rows(s: Session, table: str, rev_seqs: list[int], rev_nos: dict[int, str], limit: int = 30) -> list[dict]:
    """문서의 최근 열람 기록(탭 [열람], 01-21의 요약)."""
    from ...sy.models import SyDocViewLog, SyPopTerminal

    if not rev_seqs:
        return []
    logs = list(s.scalars(select(SyDocViewLog).where(SyDocViewLog.doc_table == table,
                                                     SyDocViewLog.doc_rev_seq.in_(rev_seqs))
                          .order_by(SyDocViewLog.viewed_at.desc(), SyDocViewLog.view_seq.desc()).limit(limit)))
    workers = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({x.worker_seq for x in logs})))}
    terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(
        SyPopTerminal.term_seq.in_({x.term_seq for x in logs if x.term_seq})))}
    return [{"view_seq": x.view_seq, "viewed_at": x.viewed_at, "channel": x.channel, "term_no": terms.get(x.term_seq),
             "worker_nm": workers[x.worker_seq].worker_name if x.worker_seq in workers else None,
             "worker_no": workers[x.worker_seq].emp_no if x.worker_seq in workers else None,
             "rev_no": rev_nos.get(x.doc_rev_seq), "result": x.result, "pages_viewed": x.pages_viewed,
             "deny_reason": x.deny_reason} for x in logs]
