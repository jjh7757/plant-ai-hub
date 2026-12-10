"""06 7.8~7.10절 데이터북 만들기·템플릿·수록 항목·수록 상태, 4.3절 상태 전이(금지), 4.4절 수록 상태, 8.2절 기능 권한(서비스 층)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.book import book_services as bs
from mes.modules.book.collect import collect_book
from mes.modules.book.common import secs_of, used_items
from mes.modules.book.models import DbBook, DbBookHist, DbBookItem, DbBookSec, DbIssue
from mes.modules.book.services import book_of_unit

from ..conftest import _add_worker
from .book_helpers import make_book, make_unit, upload


def _fill(s, b, sec_no):
    sec = next(x for x in secs_of(s, b.book_seq) if x.sec_no == sec_no)
    return code_name(sec.fill_status, session=s), sec


def _hist(s, b):
    return [code_name(h.event, session=s) for h in s.scalars(select(DbBookHist).where(DbBookHist.book_seq == b.book_seq).order_by(DbBookHist.hist_seq))]


def test_create_copies_header_template_and_sections(db):  # 06 7.8 하나·번호·템플릿 고르기·머리 값·납품예정일
    with db() as s:
        u = make_unit(s, "C1", n_plans=2, grade="사내", pjt_no="HRS-T-C1")
        s.flush()
        b = bs.book_create(u.unit_no, u.plant_seq, session=s)
        assert b.book_no == f"DB-{u.unit_no}" and code_name(b.status, session=s) == "조립중" and b.cur_rev is None
        assert (b.pjt_no, b.pjt_name, b.cust_name, b.unit_name) == ("HRS-T-C1", "시험 프로젝트", "시험 매출처", "시험 호기품")  # 02 wo_plan 값
        assert b.deliv_plan_date.isoformat() == "2027-03-01" and b.deliv_date_src == "연동" and b.created_kind == "수동"
        assert code_name(b.sec_grade, session=s) == "사내" and b.block_cnt == 0 and not b.changed_after_issue
        from mes.modules.book.models import DbTmpl

        t = s.get(DbTmpl, b.tmpl_seq)
        assert (t.tmpl_cd, t.rev_no) == ("DBT-HRSG-UNIT", 1)  # 적용 규칙 HRS- (프로젝트번호 머리)
        secs = secs_of(s, b.book_seq)
        assert len(secs) == 22 and secs[0].sec_no == "01" and secs[21].sec_no == "22"
        assert _hist(s, b) == ["생성"]
        assert book_of_unit(u.unit_no, session=s)["book_no"] == b.book_no


def test_create_picks_highest_grade_and_latest_due(db):  # 7.8 머리 값: 호기의 생산계획 등급 중 가장 높은 것, 납품예정일은 가장 최근에 받은 값
    with db() as s:
        u = make_unit(s, "C2", n_plans=2)
        from datetime import datetime

        u.plans[0].sec_grade = code("1511", "대외비", session=s)
        u.plans[0].last_recv_at = datetime(2027, 1, 1)
        u.plans[1].last_recv_at = datetime(2027, 1, 10)
        u.plans[1].unit_due_date = None
        s.flush()
        b = bs.book_create(u.unit_no, u.plant_seq, session=s)
        assert code_name(b.sec_grade, session=s) == "대외비"
        assert b.deliv_plan_date is None and b.deliv_date_src == "없음"  # 가장 최근 계획의 값(비어 있음)을 복사한다


def test_create_rejects(db):  # 7.8 하나(무효 제외)·생산계획 없음·템플릿 없음
    with db() as s:
        u, b = make_book(s, "C3")
        with pytest.raises(Conflict):
            bs.book_create(u.unit_no, u.plant_seq, session=s)
        with pytest.raises(Invalid):
            bs.book_create("T-BK-NOUNIT", u.plant_seq, session=s)
        u2 = make_unit(s, "C3B")
        with pytest.raises(Invalid):
            bs.book_create(u2.unit_no, u2.plant_seq, tmpl_cd="NO-SUCH", session=s)
        bs.book_void(b, "호기를 잘못 골랐다", session=s)
        with pytest.raises(Conflict):  # 무효가 되어도 번호는 이미 쓴 번호다(01 3.3절 `DB_BOOK`)
            bs.book_create(u.unit_no, u.plant_seq, session=s)
        assert book_of_unit(u.unit_no, session=s) is None  # 무효는 없는 것으로 본다


def test_create_explicit_template(db):  # 7.8 템플릿 고르기: 코드를 주면 그 코드의 유효 개정
    with db() as s:
        u = make_unit(s, "C4")
        b = bs.book_create(u.unit_no, u.plant_seq, tmpl_cd="DBT-PV-UNIT", session=s)
        sec14 = next(x for x in secs_of(s, b.book_seq) if x.sec_no == "14")
        assert code_name(sec14.req_kind, session=s) == "필수"  # DBT-PV-UNIT은 순번 14가 필수


def test_fill_status_initial(db):  # 4.4 수록 상태 / 7.10 자동 판정: 이음·원자재 없는 호기
    with db() as s:
        u, b = make_book(s, "F1")
        got = {x.sec_no: code_name(x.fill_status, session=s) for x in secs_of(s, b.book_seq)}
        assert got["01"] == "수록"  # 표지는 만들 재료가 늘 있다
        assert got["02"] == "누락" and got["03"] == "누락" and got["04"] == "누락"  # 필수 · 사람/도면
        assert got["05"] == "판단대기"  # 해당시필수, 판정 없음
        assert got["07"] == "누락"  # 자재 목록: 투입 없음이면 만들 재료가 없다
        assert got["08"] == "해당없음" and got["09"] == "해당없음" and got["10"] == "해당없음" and got["11"] == "해당없음"  # 원자재없음·이음없음
        assert got["12"] == "해당없음" and got["13"] == "해당없음" and got["14"] == "해당없음" and got["18"] == "해당없음"
        assert got["20"] == "해당없음" and got["21"] == "해당없음" and got["22"] == "해당없음"  # 공정없음(P90) · 선택 항목 비어 있음
        sec8 = next(x for x in secs_of(s, b.book_seq) if x.sec_no == "08")
        assert sec8.na_auto and sec8.na_reason == "자동 판정: 원자재없음"
        sec21 = next(x for x in secs_of(s, b.book_seq) if x.sec_no == "21")
        assert sec21.na_auto and sec21.na_reason == "선택 항목 비어 있음"


def test_item_add_manual_and_status(db):  # 5.8 [항목 추가] / 6.5 수록 항목: 사람이 넣은 항목은 `MAN:{일련번호}`, 수록으로 바뀐다
    with db() as s:
        u, b = make_book(s, "A1")
        it = bs.item_add(b, "02", "P-4 서명본", attach_group_seq=upload(s, text="a"), src_no="P4-001", session=s)
        assert it.collect_key == "MAN:1" and it.add_kind == "사람" and it.line_no == 1 and it.file_cnt == 1 and code_name(it.item_status, session=s) == "사용"
        assert it.src_no == "P4-001" and code_name(it.src_kind, session=s) == "사람"
        it2 = bs.item_add(b, "02", "추가 서명본", attach_group_seq=upload(s, text="b"), session=s)
        assert it2.collect_key == "MAN:2" and it2.line_no == 2
        st, sec = _fill(s, b, "02")
        assert st == "수록" and sec.item_cnt == 2 and not sec.na_auto
        assert "항목추가" in _hist(s, b)


def test_item_add_validations(db):  # 7.16 사람이 올린 파일은 데이터북 등급보다 낮게 올릴 수 없다 / 쓴 묶음·다른 소유 묶음·빈 묶음·없는 목차
    with db() as s:
        u, b = make_book(s, "A2", grade="대외비")
        with pytest.raises(Invalid):  # 등급 낮음
            bs.item_add(b, "02", "낮은 등급", attach_group_seq=upload(s, grade="사내"), session=s)
        g = upload(s, grade="대외비")
        bs.item_add(b, "02", "높은 등급", attach_group_seq=g, session=s)
        with pytest.raises(Conflict):  # 이미 쓴 묶음
            bs.item_add(b, "03", "또", attach_group_seq=g, session=s)
        with pytest.raises(Invalid):  # 이 화면에서 올린 묶음이 아님
            bs.item_add(b, "03", "남의 묶음", attach_group_seq=upload(s, grade="대외비", table="cl_calib", owner="05"), session=s)
        with pytest.raises(Invalid):
            bs.item_add(b, "03", "빈 묶음", attach_group_seq=att_empty(s, "대외비"), session=s)
        with pytest.raises(Invalid):
            bs.item_add(b, "99", "없는 목차", attach_group_seq=upload(s, grade="대외비"), session=s)
        with pytest.raises(Invalid):
            bs.item_add(b, "03", "", attach_group_seq=upload(s, grade="대외비"), session=s)
        with pytest.raises(Invalid):  # 파일도 기록도 없음
            bs.item_add(b, "03", "아무것도", session=s)
        b2 = db_book_grade(s, b)
        assert code_name(b2.sec_grade, session=s) == "대외비"


def att_empty(s, grade):
    from mes.modules.sy.attach_services import attach_new_group

    return attach_new_group("06", "db_book_item", None, grade, "자사", session=s)


def db_book_grade(s, b):
    return s.get(DbBook, b.book_seq)


def test_item_add_raises_book_grade_and_other_owner(db):  # 7.16 데이터북 등급 = 호기 등급과 수록 항목 등급 중 가장 높은 것
    with db() as s:
        u, b = make_book(s, "A3", grade="사내")
        bs.item_add(b, "02", "대외비 파일", attach_group_seq=upload(s, grade="대외비"), session=s)
        assert code_name(b.sec_grade, session=s) == "대외비"


def test_item_add_other_users_group_forbidden(db, make_user):  # 다른 사람이 올린 묶음은 못 쓴다(첨부 화면 틀의 "새 묶음은 만든 사람만"과 같다)
    from plant_common import context as ctxmod

    u1, u2 = make_user("tbkaa1", ["INSPECTOR"]), make_user("tbkaa2", ["INSPECTOR"])
    with db() as s:
        unit, b = make_book(s, "A4")
        with ctxmod.use(user_seq=u1.user_seq, actor_kind="user"):
            g = upload(s, text="mine")
        with pytest.raises(Forbidden):
            bs.item_add(b, "02", "남의 파일", attach_group_seq=g, who=_principal(s, u2), session=s)


def _principal(s, u):
    from plant_common.web.principal import Principal

    return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq)


def test_exclude_item_and_key_check(db):  # 6.5 제외(지우지 않는다) / 행 키로 찾은 항목이 이 데이터북의 것인지 대조(404)
    with db() as s:
        u, b = make_book(s, "E1")
        _, b2 = make_book(s, "E2")
        it = bs.item_add(b, "02", "서명본", attach_group_seq=upload(s, text="e1"), session=s)
        other = bs.item_add(b2, "02", "다른 데이터북", attach_group_seq=upload(s, text="e2"), session=s)
        with pytest.raises(NotFound):
            bs.item_exclude(b, other.bitem_seq, "남의 항목", session=s)
        with pytest.raises(NotFound):
            bs.item_exclude(b, 999999, "없는 항목", session=s)
        with pytest.raises(Invalid):
            bs.item_exclude(b, it.bitem_seq, " ", session=s)
        bs.item_exclude(b, it.bitem_seq, "잘못 올림", session=s)
        assert code_name(it.item_status, session=s) == "제외" and it.exclude_reason == "잘못 올림" and it.excluded_at is not None
        assert _fill(s, b, "02")[0] == "누락" and used_items(s, b.book_seq, "02") == []
        with pytest.raises(Conflict):
            bs.item_exclude(b, it.bitem_seq, "또", session=s)
        assert s.get(DbBookItem, it.bitem_seq) is not None  # 지우지 않는다
        assert code_name(other.item_status, session=s) == "사용"


def test_excluded_auto_item_stays_excluded_after_recollect(db):  # 7.9 같은 항목: 사람이 제외한 자동 항목은 다시 모아도 제외로 남는다
    with db() as s:
        u, b = make_book(s, "E3")
        # 이음·재료가 없어 자동 항목이 없으니 자동 항목 하나를 직접 만든다(키 `05NDE:…`, 원천은 곧 사라진다)
        collect_book(b, session=s)
        item = DbBookItem(book_seq=b.book_seq, sec_no="15", line_no=1, title="자동 항목", src_kind=code("6513", "05NDE", session=s), collect_key="05NDE:QI-T-X",
                          attach_group_seq=upload(s, text="auto"), file_cnt=1, sec_grade=b.sec_grade, item_status=code("6521", "사용", session=s), add_kind="자동",
                          added_by=1, added_at=b.created_at)
        s.add(item)
        s.flush()
        collect_book(b, session=s)
        assert code_name(item.item_status, session=s) == "원천없음"  # 7.9 사라진 원천: 지우지 않고 원천없음
        bs.item_exclude(b, item.bitem_seq, "필요 없음", session=s)
        collect_book(b, session=s)
        assert code_name(item.item_status, session=s) == "제외"


def test_sec_na_rules(db):  # 4.4 필수는 해당없음 불가, 해당시필수·선택은 사유와 함께, 항목이 있으면 불가, 항목이 생기면 풀림
    with db() as s:
        u, b = make_book(s, "N1")
        with pytest.raises(Conflict):
            bs.sec_na(b, "02", "필수 항목", session=s)
        with pytest.raises(Invalid):
            bs.sec_na(b, "05", " ", session=s)
        with pytest.raises(Invalid):
            bs.sec_na(b, "99", "없는 목차", session=s)
        bs.sec_na(b, "05", "설계 계산서는 PMS가 따로 제출", session=s)
        st, sec = _fill(s, b, "05")
        assert st == "해당없음" and not sec.na_auto and sec.na_reason == "설계 계산서는 PMS가 따로 제출" and sec.na_at is not None
        collect_book(b, session=s)  # 다시 모아도 사람이 정한 해당없음은 그대로
        assert _fill(s, b, "05")[0] == "해당없음" and not _fill(s, b, "05")[1].na_auto
        bs.item_add(b, "05", "계산서 목록", attach_group_seq=upload(s, text="calc", grade=code_name(b.sec_grade, session=s)), session=s)  # 수록이 생기면 풀린다
        st, sec = _fill(s, b, "05")
        assert st == "수록" and sec.na_by is None and sec.na_reason is None
        with pytest.raises(Conflict):  # 사용 항목이 있으면 불가
            bs.sec_na(b, "05", "다시", session=s)
        assert "해당없음판단" in _hist(s, b)


def test_auto_na_reappears_when_source_appears(db):  # 7.10 자동 해당없음이던 항목에 나중에 원천이 생기면 다음 계산에서 수록
    with db() as s:
        u, b = make_book(s, "N2")
        assert _fill(s, b, "13")[0] == "해당없음"
        bs.item_add(b, "13", "보수 기록", attach_group_seq=upload(s, text="rep"), session=s)
        assert _fill(s, b, "13")[0] == "수록"


def test_void_rules(db):  # 4.3 무효: 발행 이력이 없을 때만, 사유★, 무효 뒤에는 바꾸지 못한다
    with db() as s:
        u, b = make_book(s, "V1")
        with pytest.raises(Invalid):
            bs.book_void(b, " ", session=s)
        bs.book_void(b, "호기 잘못", session=s)
        assert code_name(b.status, session=s) == "무효" and b.void_reason == "호기 잘못" and "무효" in _hist(s, b)
        with pytest.raises(Conflict):
            bs.book_void(b, "또", session=s)
        for call in (lambda: collect_book(b, session=s), lambda: bs.item_add(b, "02", "x", attach_group_seq=upload(s), session=s),
                     lambda: bs.sec_na(b, "05", "x", session=s)):
            with pytest.raises(Conflict):
                call()
        u2, b2 = make_book(s, "V2")
        s.add(DbIssue(book_seq=b2.book_seq, rev_no=0, issue_kind=code("6517", "최초발행", session=s), issued_at=b2.created_at, issued_by=1, check_seq=1,
                      base_date=b2.base_date, pjt_name="p", cust_name="c", unit_name="u", file_cnt=0, retain_until=b2.base_date, toc_attach_group_seq=1,
                      sec_grade=b2.sec_grade))
        s.flush()
        with pytest.raises(Conflict):
            bs.book_void(b2, "발행 이력 있음", session=s)


def test_change_template(db):  # 7.8 템플릿 바꾸기: 발행 이력이 없을 때만, 사람이 넣은 항목은 같은 순번이면 유지·없으면 제외, 이력 템플릿변경
    with db() as s:
        u, b = make_book(s, "T1")
        keep = bs.item_add(b, "02", "유지", attach_group_seq=upload(s, text="k"), session=s)
        with pytest.raises(Conflict):
            bs.book_change_template(b, "DBT-HRSG-UNIT", session=s)  # 이미 이 Rev
        from mes.modules.book import tmpl_services as ts

        from .helpers import make_valid_tmpl, sec

        small = [sec(s, "01", "표지·목차", "필수", "시스템생성"), sec(s, "02", "제작사 데이터 보고서", "필수", "사람"), sec(s, "30", "새 항목", "선택", "사람")]
        make_valid_tmpl(s, "DBT-TCHG", small)
        old3 = bs.item_add(b, "03", "목차에서 빠질 항목", attach_group_seq=upload(s, text="o3"), session=s)
        bs.book_change_template(b, "DBT-TCHG", session=s)
        assert [x.sec_no for x in secs_of(s, b.book_seq)] == ["01", "02", "30"]
        assert code_name(keep.item_status, session=s) == "사용" and code_name(old3.item_status, session=s) == "제외"
        assert "템플릿변경" in _hist(s, b) and ts.tmpl_for("DBT-TCHG", session=s)["tmpl_seq"] == b.tmpl_seq
        assert _fill(s, b, "02")[0] == "수록"
        s.add(DbIssue(book_seq=b.book_seq, rev_no=0, issue_kind=code("6517", "최초발행", session=s), issued_at=b.created_at, issued_by=1, check_seq=1,
                      base_date=b.base_date, pjt_name="p", cust_name="c", unit_name="u", file_cnt=0, retain_until=b.base_date, toc_attach_group_seq=1,
                      sec_grade=b.sec_grade))
        s.flush()
        b.status = code("6510", "발행", session=s)
        with pytest.raises(Conflict):
            bs.book_change_template(b, "DBT-HRSG-UNIT", session=s)


def test_functions_checked_when_who_given(db, make_user):  # 8.2 기능 권한: 서비스가 `who`를 받으면 서버가 본다(DB.ASSEMBLE = QAMGR·INSPECTOR, DB.ISSUE = QAMGR)
    with db() as s:
        u, b = make_book(s, "P1")
        worker = _add_worker(s, "TBKW01", plant="TP1", ext=False, groups=("WORKER",), pop=False, work_status="재직", employ_type=None, job=None,
                             contract_from=None, contract_to=None, name="작업자", email=None)
        insp = _add_worker(s, "TBKW02", plant="TP1", ext=False, groups=("INSPECTOR",), pop=False, work_status="재직", employ_type=None, job=None,
                           contract_from=None, contract_to=None, name="검사원", email=None)
        qa = _add_worker(s, "TBKW03", plant="TP1", ext=False, groups=("QAMGR",), pop=False, work_status="재직", employ_type=None, job=None,
                         contract_from=None, contract_to=None, name="품질", email=None)
        with pytest.raises(Forbidden):
            bs.item_add(b, "02", "x", attach_group_seq=upload(s), who=worker, session=s)
        bs.item_add(b, "02", "검사원이 더함", attach_group_seq=upload(s, text="i"), who=insp, session=s)  # INSPECTOR는 DB.ASSEMBLE
        with pytest.raises(Forbidden):
            bs.book_void(b, "검사원은 무효 불가", who=insp, session=s)
        with pytest.raises(Forbidden):
            bs.book_change_template(b, "DBT-PV-UNIT", who=insp, session=s)
        bs.book_void(b, "품질책임자는 가능", who=qa, session=s)


def test_units_without_book(db):  # 7.8 호기 코드도움 / 자동 생성 대상: 생산계획이 있고 데이터북이 없는 호기
    with db() as s:
        u = make_unit(s, "W1")
        assert (u.plant_seq, u.unit_no) in bs.units_without_book(s)
        bs.book_create(u.unit_no, u.plant_seq, session=s)
        assert (u.plant_seq, u.unit_no) not in bs.units_without_book(s)
