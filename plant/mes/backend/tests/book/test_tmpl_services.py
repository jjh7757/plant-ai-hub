"""06 데이터북 템플릿 처리(`tmpl_services`) — 06 5.7절 규칙 ①~⑤, 6.4절, 7.8절."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.book import tmpl_services as ts
from mes.modules.book.models import DbBook, DbTmpl, DbTmplSec
from mes.modules.sy.models import SyDataChangeLog

from .helpers import default_secs, head, make_tmpl, make_valid_tmpl, sec
from .test_services import _book


def _fields(exc) -> set[tuple]:
    return {(e.block, e.row, e.field) for e in exc.errors}


def test_seed_templates_readable(db):  # 06 3.3: seed의 두 템플릿이 유효로 조회되고 목차가 22줄, 순번 순
    with db() as s:
        h = ts.tmpl_for("DBT-HRSG-UNIT", session=s)
        p = ts.tmpl_for("DBT-PV-UNIT", session=s)
        assert (h["rev_no"], h["rev_status_name"], h["apply_pjt_prefix"], len(h["secs"])) == (1, "유효", "HRS-", 22)
        assert (p["rev_no"], p["apply_pjt_prefix"], len(p["secs"])) == (0, None, 22)
        assert [x["sec_no"] for x in h["secs"]] == [f"{i:02d}" for i in range(1, 23)]
        assert h["secs"][0]["src_kind_name"] == "시스템생성" and h["secs"][0]["req_kind_name"] == "필수"
        assert next(x for x in p["secs"] if x["sec_no"] == "14")["req_kind_name"] == "필수"
        assert ts.tmpl_get(h["tmpl_seq"], session=s)["tmpl_cd"] == "DBT-HRSG-UNIT" and ts.tmpl_get(999999, session=s) is None
        assert ts.tmpl_for("NOPE", session=s) is None


def test_tmpl_for_default_and_prefix(db):  # 06 7.8 템플릿 고르기: 적용 규칙에 맞으면 그 템플릿, 없으면 db.default_tmpl
    with db() as s:
        assert ts.tmpl_for(session=s)["tmpl_cd"] == "DBT-HRSG-UNIT"  # 기본
        assert ts.tmpl_for(pjt_no="HRS-260202-001", session=s)["tmpl_cd"] == "DBT-HRSG-UNIT"
        make_valid_tmpl(s, "DBT-T-PFX", prefix="TSTP-")
        assert ts.tmpl_for(pjt_no="TSTP-1", session=s)["tmpl_cd"] == "DBT-T-PFX"
        assert ts.tmpl_for(pjt_no="ZZZ-1", session=s)["tmpl_cd"] == "DBT-HRSG-UNIT"
        assert ts.tmpl_for(at=date(2026, 2, 1), session=s) is None  # 시행일(2026-02-02) 전
        assert ts.tmpl_for("DBT-HRSG-UNIT", date(2026, 2, 2), session=s) is not None


def test_save_new_and_sec_rules(db):  # 06 5.7 규칙 ③, 6.4: 순번 정규화·유일·표지 고정
    with db() as s:
        t = make_tmpl(s, "DBT-T-A", [sec(s, "1", "표지", "필수", "시스템생성"), sec(s, "2", "보고서")])
        assert [x.sec_no for x in ts.secs_of(t.tmpl_seq, s)] == ["01", "02"]
        assert (t.rev_no, ts.status_name(t, s)) == (0, "작성")
        assert ts.secs_of(t.tmpl_seq, s)[1].print_order == 20
        with pytest.raises(Invalid) as e:
            ts.tmpl_save(None, head(), [sec(s, "02", "a"), sec(s, "2", "b")], tmpl_cd="DBT-T-B", session=s)
        assert ("secs", 1, "sec_no") in _fields(e.value)
        with pytest.raises(Invalid) as e:  # 표지가 시스템생성이 아님
            ts.tmpl_save(None, head(), [sec(s, "01", "표지", "필수", "사람")], tmpl_cd="DBT-T-B", session=s)
        assert ("secs", 0, "src_kind") in _fields(e.value)
        with pytest.raises(Invalid) as e:  # 표지를 선택으로
            ts.tmpl_save(None, head(), [sec(s, "01", "표지", "선택", "시스템생성")], tmpl_cd="DBT-T-B", session=s)
        assert ("secs", 0, "req_kind") in _fields(e.value)
        with pytest.raises(Invalid) as e:
            ts.tmpl_save(None, head(), [sec(s, "01", "표지", "필수", "시스템생성", na="이음없음")], tmpl_cd="DBT-T-B", session=s)
        assert ("secs", 0, "na_rule") in _fields(e.value)


def test_sec_field_errors(db):  # 6.4·7.10: 이름·코드·na_rule·공정없음의 조건·순번 형식
    with db() as s:
        bad = [{"_state": "A", "sec_no": "AB", "sec_name": "", "req_kind": "1510001", "src_kind": None, "na_rule": "엉뚱"},
               sec(s, "05", "공정", "선택", "05도장검사", na="공정없음"), sec(s, "06", "x", print_order=-1)]
        with pytest.raises(Invalid) as e:
            ts.tmpl_save(None, head(), bad, tmpl_cd="DBT-T-C", session=s)
        f = _fields(e.value)
        assert {("secs", 0, "sec_no"), ("secs", 0, "sec_name"), ("secs", 0, "req_kind"), ("secs", 0, "src_kind"), ("secs", 0, "na_rule"),
                ("secs", 1, "src_filter"), ("secs", 2, "print_order")} <= f
        ok = make_tmpl(s, "DBT-T-C2", [sec(s, "05", "도장", "선택", "05도장검사", flt="P90", na="공정없음")])
        assert ts.secs_of(ok.tmpl_seq, s)[0].src_filter == "P90"


def test_head_rules(db):  # 5.7 머리: 이름·시행일 필수, 코드 필수·길이·중복
    with db() as s:
        with pytest.raises(Invalid) as e:
            ts.tmpl_save(None, {"tmpl_name": " "}, [], tmpl_cd="DBT-T-D", session=s)
        assert {("head", None, "tmpl_name"), ("head", None, "effective_date")} <= _fields(e.value)
        with pytest.raises(Invalid):
            ts.tmpl_save(None, head(), [], tmpl_cd="", session=s)
        with pytest.raises(Invalid):
            ts.tmpl_save(None, head(), [], tmpl_cd="DBT-" + "X" * 20, session=s)
        make_tmpl(s, "DBT-T-D")
        with pytest.raises(Conflict):
            make_tmpl(s, "DBT-T-D")
        with pytest.raises(Conflict):
            make_tmpl(s, "DBT-HRSG-UNIT")


def test_edit_only_in_progress_and_row_ops(db):  # 5.7 행삭제(작성만), 유효 개정 수정 금지(409)
    with db() as s:
        t = make_tmpl(s, "DBT-T-E")
        ts.tmpl_save(t.tmpl_seq, {"tmpl_name": "바뀜"}, [{"_state": "U", "sec_no": "02", "sec_name": "새 이름"}, {"_state": "D", "sec_no": "03"},
                                                         sec(s, "04", "추가")], session=s)
        assert t.tmpl_name == "바뀜"
        assert [(x.sec_no, x.sec_name) for x in ts.secs_of(t.tmpl_seq, s)] == [("01", "표지·목차"), ("02", "새 이름"), ("04", "추가")]
        with pytest.raises(Invalid) as e:  # 없는 행
            ts.tmpl_save(t.tmpl_seq, {}, [{"_state": "D", "sec_no": "09"}], session=s)
        assert ("secs", 0, "sec_no") in _fields(e.value)
        v = make_valid_tmpl(s, "DBT-T-E2")
        with pytest.raises(Conflict):
            ts.tmpl_save(v.tmpl_seq, {"tmpl_name": "x"}, [], session=s)
        seed = s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == "DBT-HRSG-UNIT")).one()
        with pytest.raises(Conflict):
            ts.tmpl_save(seed.tmpl_seq, {"tmpl_name": "x"}, [{"_state": "D", "sec_no": "22"}], session=s)
        assert len(ts.secs_of(seed.tmpl_seq, s)) == 22
        with pytest.raises(NotFound):
            ts.tmpl_save(999999, {}, [], session=s)


def test_approve_flow(db):  # 5.7 규칙 ①②: 승인 = 유효, 작성한 사람 아님, 기능 권한
    with db() as s:
        t = make_tmpl(s, "DBT-T-F")
        t.created_by = 7
        with pytest.raises(Forbidden):
            ts.tmpl_approve(t.tmpl_seq, by=7, session=s)
        ts.tmpl_approve(t.tmpl_seq, by=8, session=s)
        assert ts.status_name(t, s) == "유효" and t.approved_by == 8 and t.approved_at is not None
        with pytest.raises(Conflict):  # 유효를 또 승인
            ts.tmpl_approve(t.tmpl_seq, by=8, session=s)
        empty = make_tmpl(s, "DBT-T-F2", [])
        with pytest.raises(Invalid) as e:  # 표지 없음
            ts.tmpl_approve(empty.tmpl_seq, by=8, session=s)
        assert ("secs", None, "sec_no") in _fields(e.value)


def test_revise_and_supersede(db):  # 5.7 규칙 ①: 개정 → 새 Rev 작성, 승인하면 앞 Rev 폐지 (개정 전이)
    with db() as s:
        v = make_valid_tmpl(s, "DBT-T-G")
        with pytest.raises(Invalid):
            ts.tmpl_revise(v.tmpl_seq, " ", session=s)
        n = ts.tmpl_revise(v.tmpl_seq, "목차 추가", session=s)
        assert (n.rev_no, ts.status_name(n, s), n.rev_reason, n.tmpl_cd) == (1, "작성", "목차 추가", "DBT-T-G")
        assert len(ts.secs_of(n.tmpl_seq, s)) == 3 and ts.status_name(v, s) == "유효"  # 복사, 앞 Rev는 그대로 유효
        assert ts.tmpl_for("DBT-T-G", session=s)["rev_no"] == 0
        with pytest.raises(Conflict):  # 진행 중 개정이 있다
            ts.tmpl_revise(v.tmpl_seq, "또", session=s)
        with pytest.raises(Conflict):  # 작성은 개정하지 못한다
            ts.tmpl_revise(n.tmpl_seq, "x", session=s)
        ts.tmpl_save(n.tmpl_seq, {}, [sec(s, "04", "추가", "선택")], session=s)
        n.created_by = 1
        ts.tmpl_approve(n.tmpl_seq, by=2, session=s)
        assert (ts.status_name(v, s), ts.status_name(n, s)) == ("폐지", "유효")
        assert ts.tmpl_for("DBT-T-G", session=s)["rev_no"] == 1 and len(ts.tmpl_for("DBT-T-G", session=s)["secs"]) == 4
        assert ts.tmpl_get(v.tmpl_seq, session=s)["rev_status_name"] == "폐지"  # 옛 Rev도 읽힌다
        n2 = ts.tmpl_revise(n.tmpl_seq, "또 개정", session=s)
        assert n2.rev_no == 2
        n2.rev_reason = None  # Rev.1부터 개정 사유 필수
        with pytest.raises(Invalid) as e:
            ts.tmpl_approve(n2.tmpl_seq, by=2, session=s)
        assert ("head", None, "rev_reason") in _fields(e.value)


def test_retire(db):  # 5.7 폐지: 템플릿 코드의 모든 개정 폐지, 유효 없으면 409, 기본 템플릿은 폐지 못 함
    with db() as s:
        v = make_valid_tmpl(s, "DBT-T-H")
        n = ts.tmpl_revise(v.tmpl_seq, "사유", session=s)
        assert ts.tmpl_retire(v.tmpl_seq, session=s) == 2
        assert ts.tmpl_for("DBT-T-H", session=s) is None and ts.status_name(n, s) == "폐지"
        with pytest.raises(Conflict):
            ts.tmpl_retire(v.tmpl_seq, session=s)
        dflt = s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == "DBT-HRSG-UNIT")).one()
        with pytest.raises(Conflict):
            ts.tmpl_retire(dflt.tmpl_seq, session=s)
        with pytest.raises(NotFound):
            ts.tmpl_retire(999999, session=s)


def test_copy(db):  # 5.7 [복사]: 다른 코드로, 적용 규칙은 가져오지 않는다
    with db() as s:
        v = make_valid_tmpl(s, "DBT-T-I", prefix="TSTI-")
        c = ts.tmpl_copy(v.tmpl_seq, "DBT-T-I2", "복사본", session=s)
        assert (c.tmpl_cd, c.rev_no, c.tmpl_name, c.apply_pjt_prefix, ts.status_name(c, s)) == ("DBT-T-I2", 0, "복사본", None, "작성")
        assert len(ts.secs_of(c.tmpl_seq, s)) == 3
        with pytest.raises(Conflict):
            ts.tmpl_copy(v.tmpl_seq, "DBT-T-I2", session=s)
        with pytest.raises(Invalid):
            ts.tmpl_copy(v.tmpl_seq, "", session=s)


def test_prefix_overlap_blocked(db):  # 5.7 규칙 ④: 적용 규칙이 둘 이상의 유효 템플릿에 걸리면 저장을 막는다
    with db() as s:
        make_valid_tmpl(s, "DBT-T-J", prefix="TSTJ-")
        with pytest.raises(Invalid) as e:
            make_tmpl(s, "DBT-T-J2", prefix="TSTJ-A, XYZ-")
        assert ("head", None, "apply_pjt_prefix") in _fields(e.value)
        with pytest.raises(Invalid):
            make_tmpl(s, "DBT-T-J3", prefix="HRS-")  # 시연 템플릿과도
        ok = make_tmpl(s, "DBT-T-J4", prefix="TSTK-")
        assert ok.apply_pjt_prefix == "TSTK-"
        make_valid_tmpl(s, "DBT-T-J5", prefix="TSTL-")  # 같은 코드의 개정끼리는 겹쳐도 된다
        j = s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == "DBT-T-J5")).one()
        n = ts.tmpl_revise(j.tmpl_seq, "r", session=s)
        assert n.apply_pjt_prefix == "TSTL-"
        n.created_by = 1
        ts.tmpl_approve(n.tmpl_seq, by=2, session=s)
        # 작성 중이던 템플릿이 그 사이 다른 템플릿이 유효가 되어 겹치면 승인에서 막는다
        a = make_tmpl(s, "DBT-T-J6", prefix="TSTM-")
        make_valid_tmpl(s, "DBT-T-J7", prefix="TSTM-X")
        a.created_by = 1
        with pytest.raises(Invalid):
            ts.tmpl_approve(a.tmpl_seq, by=2, session=s)


def test_books_block_edit_and_delete(db):  # 5.7 규칙 ⑤·7.8: 그 개정을 쓰는 데이터북이 있으면 고치지도 지우지도 못한다
    with db() as s:
        t = make_tmpl(s, "DBT-T-K")
        assert ts.books_using(t.tmpl_seq, s) == 0
        _book(s, "TST-K-01", tmpl_seq=t.tmpl_seq)
        assert ts.books_using(t.tmpl_seq, s) == 1
        with pytest.raises(Conflict):
            ts.tmpl_save(t.tmpl_seq, {"tmpl_name": "x"}, [], session=s)
        with pytest.raises(Conflict):
            ts.tmpl_delete(t.tmpl_seq, session=s)
        u = make_tmpl(s, "DBT-T-K2")
        ts.tmpl_delete(u.tmpl_seq, session=s)
        assert s.get(DbTmpl, u.tmpl_seq) is None and not s.scalars(select(DbTmplSec).where(DbTmplSec.tmpl_seq == u.tmpl_seq)).first()
        v = make_valid_tmpl(s, "DBT-T-K3")
        with pytest.raises(Conflict):
            ts.tmpl_delete(v.tmpl_seq, session=s)


def test_existing_books_keep_old_rev(db):  # 5.7 규칙 ⑤: 개정·폐지해도 이미 만든 데이터북은 그대로
    with db() as s:
        v = make_valid_tmpl(s, "DBT-T-L")
        b = _book(s, "TST-L-01", tmpl_seq=v.tmpl_seq)
        n = ts.tmpl_revise(v.tmpl_seq, "r", session=s)
        n.created_by = 1
        ts.tmpl_approve(n.tmpl_seq, by=2, session=s)
        ts.tmpl_retire(n.tmpl_seq, session=s)
        assert b.tmpl_seq == v.tmpl_seq and ts.tmpl_get(b.tmpl_seq, session=s)["secs"]


def test_change_log(db):  # 6.0: db_tmpl·db_tmpl_sec은 01 데이터 변경 기록에 남는다(공용 변경 기록이 flush에서 남긴다)
    with db() as s:
        t = make_tmpl(s, "DBT-T-M")
        ts.tmpl_save(t.tmpl_seq, {"tmpl_name": "바뀜"}, [], session=s)
        s.flush()
        rows = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "db_tmpl", SyDataChangeLog.row_key.contains(str(t.tmpl_seq)))))
        assert rows, "db_tmpl 변경 기록이 없다"
