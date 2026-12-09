"""표준류·도면 새 개정 알림 `SY-DOC-REV` (MES 01 7.10절 "새 개정 알림", 7.12절).

새 개정이 유효가 되는 같은 트랜잭션에서 `md.doc_services._make_effective`가 부른다(즉시 유효와 `MD.DOC.EFFECTIVE` 작업 두 길 모두).
수신자는 적용 범위의 작업반(POP 띠)이다.
- 표준류: 적용 범위 줄마다 워크센터가 있으면 그 워크센터의 작업반. 없으면 그 공정(·품목·공정흐름유형 범위)의 워크센터 작업반 모두.
- 도면: 범위 칸이 없으므로 연결 품목의 공정 워크센터 작업반 모두.
수신자가 없으면 넣지 않는다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..md.models import (MdCrew, MdDrawingItem, MdItemProcWc, MdRoutingStep, MdStdDocScope)
from .services import nt_put

KIND_DWG = "도면"


def _wcs_for_process(s: Session, proc_seq: int, item_seq: int | None, routing_seq: int | None) -> set[int]:
    q = (select(MdItemProcWc.wc_seq)
         .join(MdRoutingStep, (MdRoutingStep.routing_seq == MdItemProcWc.routing_seq)
               & (MdRoutingStep.step_no == MdItemProcWc.step_no))
         .where(MdRoutingStep.proc_seq == proc_seq))
    if item_seq is not None:
        q = q.where(MdItemProcWc.item_seq == item_seq)
    if routing_seq is not None:
        q = q.where(MdItemProcWc.routing_seq == routing_seq)
    return set(s.scalars(q))


def target_crews(s: Session, kind: str, doc: Any) -> list[int]:
    """새 개정 알림을 받을 작업반 키(사용 중인 것만, 키 순)."""
    wcs: set[int] = set()
    if kind == KIND_DWG:
        items = list(s.scalars(select(MdDrawingItem.item_seq).where(MdDrawingItem.dwg_seq == doc.dwg_seq)))
        if items:
            wcs |= set(s.scalars(select(MdItemProcWc.wc_seq).where(MdItemProcWc.item_seq.in_(items))))
    else:
        for sc in s.scalars(select(MdStdDocScope).where(MdStdDocScope.doc_seq == doc.doc_seq)):
            if sc.wc_seq is not None:
                wcs.add(sc.wc_seq)
            else:
                wcs |= _wcs_for_process(s, sc.proc_seq, sc.item_seq, sc.routing_seq)
    if not wcs:
        return []
    return list(s.scalars(select(MdCrew.crew_seq).where(MdCrew.wc_seq.in_(wcs), MdCrew.use_yn == True)  # noqa: E712
                          .order_by(MdCrew.crew_seq)))


def notify_doc_rev(s: Session, kind: str, doc: Any, rev: Any) -> list[int]:
    """`SY-DOC-REV`를 적용 범위 작업반에 넣는다. 새로 만든 알림 키 목록."""
    crews = target_crews(s, kind, doc)
    if not crews:
        return []
    if kind == KIND_DWG:
        seq, no, ttl = rev.dwg_rev_seq, doc.drawing_no, doc.title
        table = "md_drawing_rev"
    else:
        seq, no, ttl = rev.doc_rev_seq, doc.doc_no, doc.title
        table = "md_std_doc_rev"
    return nt_put("SY-DOC-REV", [("C", c) for c in crews],
                  {"ref_table": table, "ref_seq": seq, "sec_grade": rev.sec_grade},
                  {"title": ttl, "doc_no": no, "rev_no": rev.rev_no}, f"SY-DOC-REV:{table}:{seq}", session=s)
