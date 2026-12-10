"""06 데이터북의 일일 알림 대상 추출(MES 06 7.19절): `DB-CHECK-BLOCK`·`DB-DUE-UNISSUED`·`DB-ISSUED-CHANGED`. 06:30 `NT.DAILY`가 부른다.

추출 처리의 모양은 01 `@nt_extractor`: `(기준일) → [(수신자, 대상, 줄 틀 값, dedup_key, 중요도, merge_key)]`. 기준일은 `NT.DAILY`를 도는 날(오늘)이다.
즉시 알림 `DB-ISSUED`·`DB-RESUBMIT`은 추출 처리가 없고 발행 처리(`issue_services.book_issue`)가 넣는다.

| 규칙 | 대상 | 수신자 | dedup_key |
|---|---|---|---|
| `DB-CHECK-BLOCK` | `조립중`·`개정중`이고 마지막 점검 막음 > 0이며 납품예정일 − 오늘 ≤ `db.due_warn_days`(14일 안이면 중요도 `높음`) | 품질책임자(그 공장) | 데이터북번호 |
| `DB-DUE-UNISSUED` | 납품예정일 − 오늘 ≤ `db.due_warn_days`이고 상태가 `발행`이 아님(데이터북 없는 호기 포함) | 품질책임자·생산관리 | 호기번호 |
| `DB-ISSUED-CHANGED` | 오늘 `RP.DAILY`가 `changed_after_issue`를 새로 켠(이력 `원본변경감지`) 데이터북 | 품질책임자 | 데이터북번호 + 기준일 |

납품예정일이 비어 있는 데이터북·호기는 `DB-CHECK-BLOCK`·`DB-DUE-UNISSUED`의 대상이 아니다(7.19절).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...nt.services import nt_extractor
from ...sy import services as _sy
from ...wo.models import WoPlan
from ..check_services import block_summary
from ..models import DbBook, DbBookHist
from ..print_services import check_view


def _target(b: DbBook) -> dict:
    return {"plant_seq": b.plant_seq, "ref_table": "db_book", "ref_seq": b.book_seq, "sec_grade": b.sec_grade}


def _qa(s, plant_seq: int) -> list[tuple[str, int]]:
    return [("U", u) for u in _sy.group_members("QAMGR", plant_seq, session=s)]


@nt_extractor("DB-CHECK-BLOCK")
def db_ext_check_block(base_date: date) -> list[tuple]:
    s = current_session()
    warn = _sy.env_int("db.due_warn_days", 30, session=s)
    open_cds = [_sy.code("6510", n, session=s) for n in ("조립중", "개정중")]
    out = []
    for b in s.scalars(select(DbBook).where(DbBook.status.in_(open_cds), DbBook.block_cnt > 0, DbBook.deliv_plan_date.is_not(None)).order_by(DbBook.book_seq)):
        days = (b.deliv_plan_date - base_date).days
        if days > warn:
            continue
        rec = _qa(s, b.plant_seq)
        if not rec:
            continue
        cv = check_view(s, b.last_check_seq)
        out.append((rec, _target(b), {"book_no": b.book_no, "block_cnt": b.block_cnt, "block_summary": block_summary(cv["items"]) if cv else "",
                                      "deliv_plan_date": b.deliv_plan_date}, b.book_no, "높음" if days <= 14 else None, f"BOOK:{b.book_no}"))
    return out


@nt_extractor("DB-DUE-UNISSUED")
def db_ext_due_unissued(base_date: date) -> list[tuple]:
    s = current_session()
    warn = _sy.env_int("db.due_warn_days", 30, session=s)
    void_cd, issued_cd = _sy.code("6510", "무효", session=s), _sy.code("6510", "발행", session=s)
    books = {(b.plant_seq, b.unit_no): b for b in s.scalars(select(DbBook).where(DbBook.status != void_cd).order_by(DbBook.book_seq))}
    plans: dict[tuple[int, str], WoPlan] = {}
    for p in s.scalars(select(WoPlan).where(WoPlan.unit_no.is_not(None), WoPlan.unit_no != "").order_by(WoPlan.last_recv_at, WoPlan.plan_seq)):
        plans[(p.plant_seq, p.unit_no)] = p  # 가장 최근에 받은 생산계획
    out = []
    for (plant_seq, unit_no), p in plans.items():
        b = books.get((plant_seq, unit_no))
        due = b.deliv_plan_date if b is not None and b.deliv_plan_date else p.unit_due_date
        if due is None or (due - base_date).days > warn:
            continue
        if b is not None and b.status == issued_cd:
            continue
        users = _qa(s, plant_seq) + [("U", u) for u in _sy.group_members("PRODCTL", plant_seq, session=s)]
        if not users:
            continue
        target = _target(b) if b is not None else {"plant_seq": plant_seq, "ref_table": "wo_plan", "ref_seq": p.plan_seq, "sec_grade": p.sec_grade}
        out.append((users, target, {"unit_name": p.unit_name or unit_no, "deliv_plan_date": due, "days": (due - base_date).days,
                                    "book_no": b.book_no if b is not None else "(없음)", "status": _sy.code_name(b.status, session=s) if b is not None else "없음"},
                    unit_no, None, f"BOOK:{b.book_no}" if b is not None else None))
    return out


@nt_extractor("DB-ISSUED-CHANGED")
def db_ext_issued_changed(base_date: date) -> list[tuple]:
    s = current_session()
    ev = _sy.code("6520", "원본변경감지", session=s)
    lo, hi = datetime.combine(base_date, time.min), datetime.combine(base_date + timedelta(days=1), time.min)
    seen: set[int] = set()
    out = []
    for h in s.scalars(select(DbBookHist).where(DbBookHist.event == ev, DbBookHist.at >= lo, DbBookHist.at < hi).order_by(DbBookHist.hist_seq)):
        if h.book_seq in seen:
            continue
        seen.add(h.book_seq)
        b = s.get(DbBook, h.book_seq)
        if b is None or not b.changed_after_issue:
            continue
        rec = _qa(s, b.plant_seq)
        if rec:
            out.append((rec, _target(b), {"book_no": b.book_no, "rev": b.cur_rev, "change_note": b.change_note or ""}, f"{b.book_no}:{base_date.isoformat()}", None,
                        f"BOOK:{b.book_no}"))
    return out
