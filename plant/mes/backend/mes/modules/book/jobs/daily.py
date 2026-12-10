"""`RP.DAILY`의 단계 30(데이터북)·40(발행본 감시) — MES 06 7.18절.

| 단계 | 일 | 실행 기록 글(06-15가 읽는 키) |
|---|---|---|
| 30 데이터북 | ① `db.auto_create`가 켜져 있으면 생산계획이 있고 데이터북이 없는 호기마다 `조립중` 데이터북을 만든다(만든 방식 `자동`) ② `db.auto_collect`가 켜져 있으면 `조립중`·`개정중` 데이터북마다 자동 모으기와 `book_check(book, '자동')` | `생성=n 수집=n 점검=n` |
| 40 발행본 감시 | `db.issued_watch`가 켜져 있으면 `발행` 데이터북마다 원본 변경을 본다(7.13절) | `감지=n` |

데이터북 하나의 오류는 그 줄만 실패한다(세이브포인트로 그 데이터북의 쓰기만 되돌리고 다음으로).
단계가 돌려주는 `processed`는 0이다 — 처리 수는 `detail`에만 센다(`sy_job_run.processed_count`는 집계 단계의 수라는 rp 시험의 계약, 06 12절). 알림은 넣지 않는다 — 06:30 `NT.DAILY`가 `jobs/alerts.py`로 뽑는다.
`기준일`(어제)은 데이터북에서 쓰지 않는다: 만들기·모으기·점검은 "지금"의 원본으로 하고 데이터북 기준일(도면 개정을 고르는 날)은 발행 때 정한다.
"""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import select

from ...rp.jobs.daily import register_rp_step
from ...sy import services as _sy
from ...sy.job_services import JobContext
from .. import book_services as bs
from ..check_services import run_check
from ..collect import collect_book
from ..models import DbBook
from ..watch_services import watch_book

log = logging.getLogger("mes.book")


def step_books(ctx: JobContext, base_date: date) -> dict:
    s = ctx.session
    sysu = _sy.system_user("SYSTEM", session=s)
    created = collected = checked = errors = 0
    if _sy.env_bool("db.auto_create", True, session=s):
        for plant_seq, unit_no in bs.units_without_book(s):
            try:
                with s.begin_nested():
                    bs.book_create(unit_no, plant_seq, kind="자동", by=sysu, session=s)
                created += 1
            except Exception:  # noqa: BLE001 — 호기 하나의 오류는 그 줄만 실패
                log.warning("데이터북 자동 생성 실패 %s", unit_no, exc_info=True)
                errors += 1
    if _sy.env_bool("db.auto_collect", True, session=s):
        open_cds = [_sy.code("6510", n, session=s) for n in ("조립중", "개정중")]
        for b in list(s.scalars(select(DbBook).where(DbBook.status.in_(open_cds)).order_by(DbBook.book_seq))):
            try:
                with s.begin_nested():
                    collect_book(b, by=sysu, session=s)
                    collected += 1
                    run_check(b, "자동", by=sysu, job_run_seq=ctx.run_seq, session=s)
                    checked += 1
            except Exception:  # noqa: BLE001
                log.warning("데이터북 자동 수집·점검 실패 %s", b.book_no, exc_info=True)
                errors += 1
    return {"errors": errors, "detail": f"생성={created} 수집={collected} 점검={checked}"}


def step_watch(ctx: JobContext, base_date: date) -> dict:
    s = ctx.session
    if not _sy.env_bool("db.issued_watch", True, session=s):
        return {"detail": "감지=0 (감시 꺼짐)"}
    issued = _sy.code("6510", "발행", session=s)
    found = errors = unknown = 0
    for b in list(s.scalars(select(DbBook).where(DbBook.status == issued).order_by(DbBook.book_seq))):
        try:
            with s.begin_nested():
                r = watch_book(s, b)
            found += 1 if r["new"] else 0
            unknown += 1 if r["unknown"] else 0
        except Exception:  # noqa: BLE001
            log.warning("발행본 감시 실패 %s", b.book_no, exc_info=True)
            errors += 1
    return {"errors": errors, "warnings": unknown, "detail": f"감지={found}"}


register_rp_step(30, "데이터북", step_books)
register_rp_step(40, "발행본 감시", step_watch)
