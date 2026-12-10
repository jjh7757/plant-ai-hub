"""06 7.7절 추적조사(`tr_case`·`tr_case_item`)와 4.5절 상태, 7.19절 `TR-CASE-OPEN`·`TR-INDEX-DIFF` 추출."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session
from plant_common.errors import Conflict, Invalid, NotFound

from mes.modules.book.models import DbBook
from mes.modules.nt.services import EXTRACTORS
from mes.modules.tr import index_services as ix
from mes.modules.tr import survey_services as sv
from mes.modules.tr.jobs import alerts
from mes.modules.tr.models import TrCase, TrCaseItem, TrDiff

from ..rp.helpers import req
from .helpers import NOW, add_ncr, build_index, make_input, scene, worker_seq


def mk(s, sc, **kw):
    v = dict(plant_seq=sc.plant, trigger="자재결함통보", recv_date="2027-01-12", notice_text="용해번호 T-HEAT 인장시험 값 재시험 통보", start_kind="용해번호",
             start_key=sc.heat, owner_worker_seq=worker_seq(s))
    v.update(kw)
    return sv.case_create(v, session=s)


def status(s, c):
    return code_name(c.status, session=s)


def items(s, c):
    return {(code_name(i.node_kind, session=s), i.node_key): i for i in sv.items_of(c.case_seq, session=s)}


def test_create_number_and_validation(db):  # 06 7.7 만들기: 번호 `TC-YYYY-4`(next_no TR_CASE, 접수일), 계기·접수일·통보 내용·시작·담당자★
    with db() as s:
        sc = scene(s, "A")
        c1, c2 = mk(s, sc), mk(s, sc, recv_date=date(2027, 1, 13))
        assert c1.case_no == "TC-2027-0001" and c2.case_no == "TC-2027-0002" and status(s, c1) == "조사중" and c1.saved_at is None
        assert code_name(c1.trigger, session=s) == "자재결함통보" and code_name(c1.start_kind, session=s) == "용해번호"
        with pytest.raises(Invalid):
            mk(s, sc, notice_text="")
        with pytest.raises(Invalid):
            mk(s, sc, start_kind="계측기")  # 계측기는 05-15가 맡는다
        with pytest.raises(Invalid):
            mk(s, sc, owner_worker_seq=None)
        with pytest.raises(Invalid):
            mk(s, sc, from_date="2027-02-01", to_date="2027-01-01")
        with pytest.raises(NotFound):
            sv.case_get(999999, session=s)


def test_save_scope_freezes_snapshot(db):  # 06 7.7 영향 범위 저장: 이음·피스·식별표·생산 Lot·호기 행, 조치 미정, 색인 기준 시각, 상태 조사중
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        c = mk(s, sc)
        r = sv.save_scope(c.case_seq, session=s)
        assert r["added"] == 7 and r["as_of"] == NOW and r["units"] == [sc.unit_no]
        got = items(s, c)
        assert {k[0] for k in got} == {"이음", "피스", "식별표", "호기"} and len(got) == 7  # 작업지시·간선·용해번호·Lot·생산계획·프로젝트는 저장하지 않는다
        j = got[("이음", sc.joints[0].joint_no)]
        assert code_name(j.action, session=s) == "미정" and j.state_text == "검사대기" and j.unit_no == sc.unit_no and j.pjt_no == sc.pjt_no and not j.added_by_recalc
        assert c.saved_at == NOW and c.index_as_of == NOW and status(s, c) == "조사중"
        assert [i.line_no for i in sv.items_of(c.case_seq, session=s)] == list(range(1, 8))
        with pytest.raises(Conflict):
            sv.save_scope(c.case_seq, session=s)  # 다시 저장하지 않는다 — 다시 계산을 쓴다
        # 색인이 바뀌어도 대상 목록은 바뀌지 않는다
        sc.joints[0].is_void = True
        clock.set_frozen(NOW + timedelta(minutes=5))
        ix.sync_once(s)
        assert len(sv.items_of(c.case_seq, session=s)) == 7


def test_save_scope_records_book_and_flags_issued_book(db):  # 06 7.7 데이터북: 발행된 데이터북이 걸린 호기는 changed_after_issue + 조사번호, 행에 book_of_unit
    with db() as s:
        sc = scene(s, "A")
        s.add(DbBook(book_no=f"DB-{sc.unit_no}", plant_seq=sc.plant, pjt_no=sc.pjt_no, unit_no=sc.unit_no, pjt_name="p", cust_name="c", unit_name="u", tmpl_seq=0,
                     status=code("6510", "발행", session=s), cur_rev=0, base_date=date(2027, 1, 1), sec_grade=code("1511", "사내", session=s),
                     data_origin=code("1512", "자사", session=s), created_kind="수동", block_cnt=0, warn_cnt=0, changed_after_issue=False))
        s.flush()
        build_index(s)
        c = mk(s, sc)
        r = sv.save_scope(c.case_seq, session=s)
        assert r["books_flagged"] == 1
        b = s.scalars(select(DbBook).where(DbBook.unit_no == sc.unit_no)).one()
        assert b.changed_after_issue and f"추적조사 {c.case_no}" in b.change_note
        j = items(s, c)[("이음", sc.joints[0].joint_no)]
        assert (j.book_no, j.book_rev, code_name(j.book_status, session=s)) == (f"DB-{sc.unit_no}", 0, "발행")
        sv.recalc(c.case_seq, session=s)
        assert b.change_note.count(c.case_no) == 1  # 같은 조사번호를 되풀이해 적지 않는다


def test_grade_is_highest_unit_grade(db):  # 06 7.7 등급: 조사의 등급은 대상 호기 등급 중 가장 높은 것
    with db() as s:
        sc = scene(s, "A")
        sc.plan.sec_grade = code("1511", "대외비", session=s)
        s.flush()
        build_index(s)
        c = mk(s, sc)
        sv.save_scope(c.case_seq, session=s)
        assert code_name(c.sec_grade, session=s) == "대외비"


def test_recalc_adds_only_new_rows(db):  # 06 7.7 다시 계산: 없던 행만 더한다(added_by_recalc), 있던 행은 지우지 않는다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        c = mk(s, sc)
        sv.save_scope(c.case_seq, session=s)
        sv.set_actions(c.case_seq, list(range(1, 8)), "영향없음", "결함 아님", None, worker_seq=1, session=s)
        assert status(s, c) == "조치중"
        make_input(s, sc.wo, piece=sc.pieces[2])  # 조사 뒤 색인에 들어온 늦은 투입(남아 있던 잔재를 썼다)
        sc.pieces[2].status = code("3514", "투입", session=s)
        clock.set_frozen(NOW + timedelta(minutes=5))
        ix.sync_once(s)
        again = sv.recalc(c.case_seq, session=s)
        assert again["added"] == 0  # 잔재 피스는 이미 닿은 행이다(투입만 달라졌다)
        # 새 이음이 생기면 더한다
        from mes.modules.wd.models import WdJoint
        from ..wd.helpers import make_joint

        nj = make_joint(s, sc.wps.rev, sc.wps.combos[0], "T-TRA-CW-099", wo=sc.wo, status="검사대기", base_a_kind=code("3515", "피스", session=s),
                        base_a_seq=sc.pieces[1].piece_seq, base_a_no=sc.pieces[1].piece_no)
        clock.set_frozen(NOW + timedelta(minutes=10))
        ix.sync_once(s)
        r = sv.recalc(c.case_seq, session=s)
        assert r["added"] == 1 and len(sv.items_of(c.case_seq, session=s)) == 8
        new = sv.items_of(c.case_seq, session=s)[-1]
        assert new.node_key == nj.joint_no and new.added_by_recalc and code_name(new.action, session=s) == "미정" and new.line_no == 8
        assert status(s, c) == "조사중"  # 미정 행이 늘어 조치중이 조사중으로 돌아간다
        assert all(not i.added_by_recalc for i in sv.items_of(c.case_seq, session=s)[:7])


def test_recalc_requires_saved_scope(db):
    with db() as s:
        sc = scene(s, "A")
        c = mk(s, sc)
        with pytest.raises(Conflict):
            sv.recalc(c.case_seq, session=s)


def test_action_rules_and_status(db):  # 06 7.7 조치·4.5 상태: 미정이 아니면 판단 근거★, 부적합발행·재검사는 실제 번호, 모두 정해지면 조치중
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        build_index(s)
        c = mk(s, sc)
        sv.save_scope(c.case_seq, session=s)
        n = len(sv.items_of(c.case_seq, session=s))
        with pytest.raises(Invalid, match="판단 근거"):
            sv.set_action(c.case_seq, 1, "영향없음", "", None, worker_seq=1, session=s)
        with pytest.raises(Invalid, match="부적합번호"):
            sv.set_action(c.case_seq, 1, "부적합발행", "용접 결함", None, worker_seq=1, session=s)
        with pytest.raises(Invalid, match="없습니다"):
            sv.set_action(c.case_seq, 1, "부적합발행", "용접 결함", "NCR-없음", worker_seq=1, session=s)
        with pytest.raises(Invalid, match="검사요청번호"):
            sv.set_action(c.case_seq, 1, "재검사", "다시 확인", None, worker_seq=1, session=s)
        with pytest.raises(NotFound):
            sv.set_action(c.case_seq, 99, "영향없음", "x", None, worker_seq=1, session=s)
        ncr = add_ncr(s, sc, "T-NCR-TR-5")
        rq = req(s, sc.plan, sc.wo, "T-QR-TR-1")
        it = sv.set_action(c.case_seq, 1, "부적합발행", "융합불량 의심", "T-NCR-TR-5", worker_seq=7, session=s)
        assert code_name(it.action, session=s) == "부적합발행" and it.follow_no == "T-NCR-TR-5" and it.acted_by == 7 and it.acted_at == NOW
        it = sv.set_action(c.case_seq, 2, "재검사", "RT 재검사", "T-QR-TR-1", worker_seq=7, session=s)
        assert it.follow_no == "T-QR-TR-1" and status(s, c) == "조사중"
        it = sv.set_action(c.case_seq, 3, "영향없음", "해당 아님", "무시되는 번호", worker_seq=7, session=s)
        assert it.follow_no is None  # 후속 번호는 부적합발행·재검사만
        sv.set_actions(c.case_seq, list(range(4, n + 1)), "격리", "03에서 보류함", None, worker_seq=7, session=s)
        assert status(s, c) == "조치중"
        sv.set_action(c.case_seq, 4, "미정", None, None, worker_seq=7, session=s)  # 미정으로 되돌리면 조사중
        assert status(s, c) == "조사중" and sv.items_of(c.case_seq, session=s)[3].acted_by is None
        with pytest.raises(Invalid):
            sv.set_actions(c.case_seq, [], "영향없음", "x", None, worker_seq=7, session=s)
        assert ncr.ncr_no and rq.req_no


def test_close_and_reopen(db):  # 06 4.5·7.7 상태: 종결은 결론★, 미정 행이 없을 때. 종결 뒤 다시 열 수 있다(재개, 사유★)
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        build_index(s)
        c = mk(s, sc)
        with pytest.raises(Conflict, match="먼저 저장"):
            sv.close(c.case_seq, "결론", user_seq=1, session=s)
        sv.save_scope(c.case_seq, session=s)
        with pytest.raises(Conflict, match="미정"):
            sv.close(c.case_seq, "결론", user_seq=1, session=s)
        n = len(sv.items_of(c.case_seq, session=s))
        sv.set_actions(c.case_seq, list(range(1, n + 1)), "영향없음", "결함은 용접", None, worker_seq=1, session=s)
        with pytest.raises(Invalid, match="결론"):
            sv.close(c.case_seq, "  ", user_seq=1, session=s)
        sv.close(c.case_seq, "자재 영향 없음", user_seq=9, session=s)
        assert status(s, c) == "종결" and c.closed_by == 9 and c.closed_at == NOW and c.conclusion == "자재 영향 없음"
        with pytest.raises(Conflict):
            sv.close(c.case_seq, "또", user_seq=9, session=s)
        with pytest.raises(Conflict):
            sv.set_action(c.case_seq, 1, "미정", None, None, worker_seq=1, session=s)  # 종결 뒤에는 고치지 못한다
        with pytest.raises(Conflict):
            sv.case_update(c.case_seq, {"notice_text": "고침"}, session=s)
        with pytest.raises(Invalid, match="사유"):
            sv.reopen(c.case_seq, "", session=s)
        sv.reopen(c.case_seq, "발주처 추가 통보", session=s)
        assert status(s, c) == "조치중" and c.reopen_reason == "발주처 추가 통보" and c.closed_by is None
        with pytest.raises(Conflict):
            sv.reopen(c.case_seq, "또", session=s)


def test_update_header_and_start_lock(db):  # 06 4.5: 영향 범위를 저장한 뒤에는 시작·기간을 바꾸지 못한다(대상 목록이 그 시작의 결과)
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        c = mk(s, sc)
        sv.case_update(c.case_seq, {"start_key": "T-HEAT-X", "notice_text": "고친 내용", "from_date": "2027-01-01"}, session=s)
        assert c.start_key == "T-HEAT-X" and c.notice_text == "고친 내용" and c.from_date == date(2027, 1, 1)
        sv.case_update(c.case_seq, {"start_key": sc.heat, "from_date": None}, session=s)
        sv.save_scope(c.case_seq, session=s)
        sv.case_update(c.case_seq, {"start_key": sc.heat, "notice_text": "저장 뒤에도 고침"}, session=s)  # 같은 값이면 된다
        assert c.notice_text == "저장 뒤에도 고침"
        with pytest.raises(Conflict):
            sv.case_update(c.case_seq, {"start_key": "T-HEAT-Z"}, session=s)
        with pytest.raises(Invalid):
            sv.case_update(c.case_seq, {"notice_text": ""}, session=s)


def test_welder_case_uses_period(db):  # 06 7.6: 용접사 자격 취소 조사 — 시작 용접사 + 기록 기간으로 그가 용접한 이음과 호기
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        c = mk(s, sc, trigger="용접사자격취소", start_kind="용접사", start_key=sc.welder.stamp_no, from_date="2027-01-05", to_date="2027-01-06")
        r = sv.save_scope(c.case_seq, session=s)
        got = items(s, c)
        assert {k[0] for k in got} == {"이음", "호기", "피스", "식별표"} or {k[0] for k in got} >= {"이음", "호기"}
        assert set(k[1] for k in got if k[0] == "이음") == {j.joint_no for j in sc.joints} and r["units"] == [sc.unit_no]
        c2 = mk(s, sc, start_kind="용접사", start_key=sc.welder.stamp_no, from_date="2027-02-01")
        assert sv.save_scope(c2.case_seq, session=s)["added"] == 0  # 기간 밖


def test_alert_extractor_case_open(db):  # 06 7.19 TR-CASE-OPEN: 조사중이고 저장 뒤 3일이 지난 조사, 미정 행이 남은 것. 7일 이상이면 높음
    assert EXTRACTORS["TR-CASE-OPEN"] is alerts.tr_ext_case_open and EXTRACTORS["TR-INDEX-DIFF"] is alerts.tr_ext_diff
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        build_index(s)
        c = mk(s, sc)
        sv.save_scope(c.case_seq, session=s)
        c.saved_at = datetime(2027, 1, 16, 9, 0)
        s.flush()
        with bind_session(s):
            assert alerts.tr_ext_case_open(date(2027, 1, 18)) == []  # 2일
            rows = alerts.tr_ext_case_open(date(2027, 1, 19))
            assert len(rows) == 1
            recipients, target, params, dedup, importance, merge = rows[0]
            assert dedup == c.case_no and importance is None and target["ref_table"] == "tr_case" and target["ref_seq"] == c.case_seq
            assert params["case_no"] == c.case_no and params["trigger"] == "자재결함통보" and params["days"] == 3 and params["n"] == len(sv.items_of(c.case_seq, session=s))
            assert alerts.tr_ext_case_open(date(2027, 1, 23))[0][4] == "높음"
            sv.set_actions(c.case_seq, list(range(1, len(sv.items_of(c.case_seq, session=s)) + 1)), "영향없음", "x", None, worker_seq=1, session=s)
            assert alerts.tr_ext_case_open(date(2027, 1, 23)) == []  # 조치가 모두 정해졌다


def test_alert_extractor_index_diff(db):  # 06 7.19 TR-INDEX-DIFF: 열린 차이 ≥ tr.diff_alert_min 이면 하루 한 건
    with db() as s:
        sc = scene(s, "A")
        with bind_session(s):
            assert alerts.tr_ext_diff(date(2027, 1, 19)) == []
        run = ix._new_run(s, "매일점검", "전체", None)
        s.add(TrDiff(run_seq=run.run_seq, diff_kind=code("6505", "값다름", session=s), src_table="wd_joint", src_seq=1, unit_no=sc.unit_no, detail="x",
                     status=code("6506", "열림", session=s), found_at=NOW))
        s.flush()
        with bind_session(s):
            rows = alerts.tr_ext_diff(date(2027, 1, 19))
            assert len(rows) == 1 and rows[0][2] == {"n": 1, "units": sc.unit_no} and rows[0][3] == "2027-01-19"
