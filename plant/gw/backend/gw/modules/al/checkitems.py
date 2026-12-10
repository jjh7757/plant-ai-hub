"""점검 항목(`al_check_item`)의 낮은 층 (그룹웨어 02 4.5절, 6.9절). 같은 대상·같은 종류의 열린 항목이 있으면 새로 만들지 않고 발견 시각만 고친다."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from .models import AlCheckItem
from .util import C, N

SRC_ORG, SRC_DAILY = "조직변동", "매일점검"


def open_check(s: Session, kind: str, ref_table: str, ref_key: str, summary: str, *, emp_no: str | None = None,
               change_text: str | None = None, source: str = SRC_DAILY) -> tuple[AlCheckItem, bool]:
    """열린 점검 항목을 만들거나 고친다. `(항목, 새로 만들었나)`. 같은 사건을 두 번 받아도 열린 항목은 하나다(7.9절)."""
    now = clock.now()
    k = C("2513", kind, s)
    it = s.scalars(select(AlCheckItem).where(AlCheckItem.check_kind == k, AlCheckItem.ref_table == ref_table,
                                             AlCheckItem.ref_key == ref_key, AlCheckItem.status == C("2514", "열림", s))).first()
    if it is not None:
        it.found_at = now
        it.summary = summary[:300]
        if change_text:
            it.change_text = change_text[:100]
        s.flush()
        return it, False
    it = AlCheckItem(found_at=now, first_found_at=now, check_kind=k, emp_no=emp_no, change_text=(change_text or None) and change_text[:100],
                     ref_table=ref_table, ref_key=ref_key, summary=summary[:300], status=C("2514", "열림", s), source=source)
    s.add(it)
    s.flush()
    return it, True


def open_items(s: Session, ref_table: str, ref_key: str | None = None) -> list[AlCheckItem]:
    q = select(AlCheckItem).where(AlCheckItem.ref_table == ref_table, AlCheckItem.status == C("2514", "열림", s))
    if ref_key is not None:
        q = q.where(AlCheckItem.ref_key == ref_key)
    return list(s.scalars(q))


def item_view(s: Session, it: AlCheckItem) -> dict:
    return {"check_seq": it.check_seq, "found_at": it.found_at, "first_found_at": it.first_found_at,
            "kind": N(it.check_kind, s), "emp_no": it.emp_no, "change_text": it.change_text, "ref_table": it.ref_table,
            "ref_key": it.ref_key, "summary": it.summary, "status": N(it.status, s), "handled_by": it.handled_by,
            "handled_at": it.handled_at, "handle_note": it.handle_note, "source": it.source}
