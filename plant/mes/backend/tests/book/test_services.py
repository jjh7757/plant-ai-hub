"""06 데이터북(`book`)이 다른 문서에 주는 처리 검사(9.3절). `book_of_unit`은 읽기 처리, `book_check`는 `check_services`가 구현한다(자세한 시험은 `test_check.py`)."""

from __future__ import annotations

import inspect
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.book import services as book
from mes.modules.book.models import DbBook, DbCheckRun, DbIssue, DbTmpl

NOW = datetime(2027, 1, 11, 10, 0, 0)


def _book(s, unit_no, status="조립중", plant_seq=1, no=None, **kw) -> DbBook:
    tmpl = s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == "DBT-HRSG-UNIT")).one()
    v = dict(book_no=no or f"DB-{unit_no}", plant_seq=plant_seq, pjt_no="T-PJT", unit_no=unit_no, pjt_name="시험 프로젝트", cust_name="시험 매출처",
             unit_name="시험 호기품", tmpl_seq=tmpl.tmpl_seq, status=code("6510", status, session=s), base_date=date(2027, 1, 11),
             sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), created_kind="자동")
    v.update(kw)
    b = DbBook(**v)
    s.add(b)
    s.flush()
    return b


def test_signature_matches_design():  # 06 9.3
    p = list(inspect.signature(book.book_of_unit).parameters.values())
    assert [x.name for x in p] == ["unit_no", "plant_seq", "session"] and p[1].default is None
    assert p[2].kind is inspect.Parameter.KEYWORD_ONLY
    p = list(inspect.signature(book.book_check).parameters.values())
    assert [x.name for x in p] == ["book", "kind", "session"] and p[2].kind is inspect.Parameter.KEYWORD_ONLY


def test_book_of_unit_none_when_no_book(db):  # 06 7.15: 데이터북 없음 → NULL
    with db() as s:
        assert book.book_of_unit("T-BK-NONE", session=s) is None
        assert book.book_of_unit(None, session=s) is None and book.book_of_unit("  ", session=s) is None


def test_book_of_unit_assembling(db):  # 06 7.15: 발행 전
    with db() as s:
        b = _book(s, "T-BK-U1", block_cnt=3, warn_cnt=1)
        run = DbCheckRun(book_seq=b.book_seq, run_kind=code("6516", "자동", session=s), run_at=NOW, run_by=1, block_cnt=3, warn_cnt=1,
                         result=code("6515", "막음", session=s))
        s.add(run)
        s.flush()
        b.last_check_seq = run.check_seq
        s.flush()
        r = book.book_of_unit("T-BK-U1", session=s)
        assert r["book_seq"] == b.book_seq and r["book_no"] == "DB-T-BK-U1" and r["status"] == code("6510", "조립중", session=s)
        assert r["status_name"] == "조립중" and r["cur_rev"] is None and r["issued_at"] is None
        assert r["block_cnt"] == 3 and r["last_check_at"] == NOW and r["changed_after_issue"] is False


def test_book_of_unit_issued(db):  # 06 7.15: 마지막 발행일시, 발행 뒤 변경 표시
    with db() as s:
        b = _book(s, "T-BK-U2", status="발행", cur_rev=1, changed_after_issue=True)
        run = DbCheckRun(book_seq=b.book_seq, run_kind=code("6516", "발행전", session=s), run_at=NOW, run_by=1, result=code("6515", "통과", session=s))
        s.add(run)
        s.flush()
        for rev, at in ((0, datetime(2027, 1, 5, 9, 0)), (1, datetime(2027, 1, 9, 9, 0))):
            s.add(DbIssue(book_seq=b.book_seq, rev_no=rev, issue_kind=code("6517", "최초발행" if rev == 0 else "개정발행", session=s), issued_at=at,
                          issued_by=1, check_seq=run.check_seq, base_date=at.date(), pjt_name="p", cust_name="c", unit_name="u", file_cnt=0,
                          retain_until=date(2037, 1, 9), toc_attach_group_seq=1, sec_grade=code("1511", "사내", session=s)))
        s.flush()
        r = book.book_of_unit("T-BK-U2", session=s)
        assert r["status_name"] == "발행" and r["cur_rev"] == 1 and r["issued_at"] == datetime(2027, 1, 9, 9, 0)
        assert r["changed_after_issue"] is True and r["last_check_at"] is None  # 마지막 점검 칸을 채우지 않았다


def test_book_of_unit_ignores_void_and_filters_plant(db):  # 06 7.8: 호기 하나에 데이터북 하나(무효 제외)
    with db() as s:
        _book(s, "T-BK-U3", status="무효", no="DB-T-BK-U3-V")
        assert book.book_of_unit("T-BK-U3", session=s) is None  # 무효뿐이면 없는 것
        live = _book(s, "T-BK-U3", status="조립중", plant_seq=2, no="DB-T-BK-U3-L")
        assert book.book_of_unit("T-BK-U3", session=s)["book_seq"] == live.book_seq
        assert book.book_of_unit("T-BK-U3", 2, session=s)["plant_seq"] == 2
        assert book.book_of_unit("T-BK-U3", 1, session=s) is None


def test_book_check_implemented(db):  # 06 7.11: 구현됨(점검 본문은 `test_check.py`). 없는 데이터북은 BookReject(not_found)
    with db() as s:
        with pytest.raises(book.BookReject) as e:
            book.book_check("DB-HRS-260302-001-01", "수동", session=s)
        assert e.value.code == "not_found"
        b = _book(s, "T-BK-C1")
        c = book.book_check(b.book_no, "수동", session=s)
        assert [i["check_name"] for i in c["items"]][:2] == ["미결부적합", "이동표확인"] and c["check_seq"] and b.last_check_seq == c["check_seq"]


def test_book_reject_and_kinds():  # 06 7.11 kind
    assert book.CHECK_KINDS == ("수동", "자동", "발행전")
    e = book.BookReject("not_found", "데이터북이 없습니다")
    assert e.code == "not_found" and "not_found" in str(e)
