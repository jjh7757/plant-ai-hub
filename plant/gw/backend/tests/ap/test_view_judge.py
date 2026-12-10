"""03 7.6 열람 판정 `ap_can_view` — 표의 줄마다, 8.3·8.4절의 열람 관련 줄. (거부 기록·문서 보기 모델은 `test_view_open.py`)"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid

from gw.modules.ap import hooks
from gw.modules.ap.drafts import draft_save
from gw.modules.ap.models import ApLine
from tests.al.helpers import absence

from .view_helpers import *  # noqa: F401,F403


def verdict(s, doc, who, at=None):
    r = can(s, doc, who, at)
    return r["ok"], r["relation"], r["reason"]


NOREL = (False, "없음", "관계 없음")


def finish(s, did, *, by=(JUNG, BAE)):
    for emp in by:
        act(s, did, "승인", emp)


def test_76_rows_1_to_8_running_doc(db):  # 7.6 1~8번(진행 중): 기안자·차례인 결재자·차례 전 결재자·열람자·수신 전·무관
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        assert verdict(s, did, KIM) == (True, "기안자", None)  # 3번
        assert verdict(s, did, JUNG) == (True, "결재", None)  # 4번 ① 차례인 결재자
        assert verdict(s, did, BAE) == (True, "결재", None)  # 4번 ① 차례 전 `대기` 칸도 진행 중에는 본다
        assert verdict(s, did, HWANG) == (True, "열람", None)  # 6번
        assert verdict(s, did, NOH) == (False, "없음", "수신 전")  # 7-1번
        assert verdict(s, did, LEE) == NOREL  # 8번
        assert verdict(s, "GW20990101-999999", KIM) == (False, "없음", "없는 문서")  # 1번


def test_76_dept_receiver_before_and_after_done(db):  # 7.6 7·7-1번: 부서 수신 구성원은 완료 전 `수신 전`, 완료 뒤 `수신`(완료 때 펼친 명단)
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "부서", "dept_cd": "D120"}])
        assert verdict(s, did, JO) == (False, "없음", "수신 전")  # 재무팀 파트장
        finish(s, did)
        assert verdict(s, did, JO) == (True, "수신", None)
        assert verdict(s, did, LEE) == NOREL  # 구매팀


def test_76_row7_person_receiver_after_done(db):  # 7.6 7번: 사람 수신자는 완료 뒤에만
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}])
        assert verdict(s, did, NOH)[2] == "수신 전"
        finish(s, did)
        assert verdict(s, did, NOH) == (True, "수신", None)


def test_76_ended_completed_rows(db):  # 7.6 4번 ②: 끝난 문서(완료)는 기안자·처리한 결재자·열람자·수신자가 본다, 무관한 사람은 못 본다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        finish(s, did)
        assert verdict(s, did, KIM) == (True, "기안자", None)
        assert verdict(s, did, JUNG) == (True, "결재", None)
        assert verdict(s, did, BAE) == (True, "결재", None)
        assert verdict(s, did, HWANG) == (True, "열람", None)
        assert verdict(s, did, NOH) == (True, "수신", None)
        assert verdict(s, did, LEE) == NOREL


def test_76_ended_rejected_untouched_line_denied(db):  # 7.6 4번 ②·8번: 반려로 차례가 오지 않은 `종료` 칸은 `끝난 문서의 미처리 칸`
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        act(s, did, "반려", JUNG, "사유")
        assert verdict(s, did, JUNG) == (True, "결재", None)  # 반려한 사람(처리됨)
        assert verdict(s, did, BAE) == (False, "없음", "끝난 문서의 미처리 칸")  # `종료` 칸
        assert verdict(s, did, KIM) == (True, "기안자", None)
        assert verdict(s, did, HWANG) == (True, "열람", None)  # 열람자는 상태와 상관없이(6번)
        assert verdict(s, did, NOH) == (False, "없음", "수신 전")  # 수신은 완료 문서만(7·7-1번)
        assert verdict(s, did, LEE) == NOREL


def test_76_ended_recalled_all_lines_terminated(db):  # 7.6: 회수 — 차례였던 칸도 처리 전이면 `종료`라 못 본다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, viewers=[{"emp_no": HWANG}])
        act(s, did, "회수", KIM, "사유")
        assert verdict(s, did, JUNG) == (False, "없음", "끝난 문서의 미처리 칸")
        assert verdict(s, did, BAE) == (False, "없음", "끝난 문서의 미처리 칸")
        assert verdict(s, did, KIM)[0] and verdict(s, did, HWANG)[0]


def test_76_ended_held_then_recalled_line_counts_as_processed(db):  # 7.6 4번 ②: 처리 일시가 있는 칸(보류 뒤 끝난 칸 포함)은 본다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        act(s, did, "승인", JUNG)
        act(s, did, "보류", BAE, "보류")
        line = s.scalars(select(ApLine).where(ApLine.doc_seq == seq, ApLine.line_no == 2)).one()
        # 보류한 칸이 처리 일시를 가진 채 `종료`가 된 문서(ERP 거절로 닫힌 경우 등)
        from gw.modules.ap.util import C
        line.status = C("3503", "종료", s)
        doc_of(s, did).status = C("3501", "회수", s)
        s.flush()
        assert verdict(s, did, BAE) == (True, "결재", None)


def test_76_skipped_line_sees_but_terminated_line_does_not(db):  # 7.6 4번 ②: `전결생략` 칸의 사람은 본다, `종료`는 못 본다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        finish(s, did)
        line = s.scalars(select(ApLine).where(ApLine.doc_seq == seq, ApLine.line_no == 2)).one()
        line.acted_at, line.status = None, code("3503", "전결생략", session=s)
        s.flush()
        assert verdict(s, did, BAE) == (True, "결재", None)
        line.status = code("3503", "종료", session=s)
        s.flush()
        assert verdict(s, did, BAE) == (False, "없음", "끝난 문서의 미처리 칸")


def _doc_c(ex, s):
    absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
    r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="회계전표_일반전표_20270115-0012", grade="사내")
    return r["doc_seq"], submit(s, r["doc_seq"], HWANG)["doc_id"]


def test_76_row5_delegate_pending_and_after_absence(db, ex):  # 7.6 5번: 진행 중 차례인 칸의 대결자는 `대결`, 부재가 끝나 처리하지 않았으면 더 못 본다
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        seq, did = _doc_c(ex, s)
        assert verdict(s, did, JO) == (True, "대결", None)
        assert verdict(s, did, LIM) == (True, "결재", None)  # 원 결재자
        assert verdict(s, did, KANG) == NOREL
        assert can(s, did, JO)["acted_as_delegate"] is False
    with clock.freeze(T(2027, 1, 21, 9, 0)), db() as s:  # 부재 끝
        assert verdict(s, did, JO) == NOREL
        assert verdict(s, did, LIM) == (True, "결재", None)


def test_76_row5_delegate_processed_and_original_both_see(db, ex):  # 7.6 5번·4번: 대결로 처리됐으면 대결자와 원 결재자 둘 다 본다(끝난 문서)
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        seq, did = _doc_c(ex, s)
        act(s, did, "승인", JO, "대결 승인")
    with clock.freeze(T(2027, 1, 25, 9, 0)), db() as s:  # 부재가 끝난 뒤에도
        assert verdict(s, did, JO) == (True, "대결", None)
        assert verdict(s, did, LIM) == (True, "결재", None)
        assert can(s, did, JO)["acted_as_delegate"] is True


def test_76_row2_3_draft_rows(db):  # 7.6 2·3번: 임시저장 문서는 기안자만, 문서 키는 `doc_seq`(숫자 문자열)
    with clock.freeze(D_DAY), db() as s:
        r = gen_draft(s, KIM, title="초안")
        seq = r["doc_seq"]
        assert verdict(s, str(seq), KIM) == (True, "기안자", None)
        assert verdict(s, str(seq), LEE) == (False, "없음", "임시저장 문서")
        assert verdict(s, str(seq), JUNG) == (False, "없음", "임시저장 문서")  # 결재선에 든 사람도
        assert verdict(s, str(seq), gwadmin_seq(s)) == (False, "없음", "임시저장 문서")
        # 상신된 문서는 내부 키(숫자)로 열 수 없다(4.8절)
        sub = submit(s, seq, KIM)
        assert verdict(s, str(seq), KIM) == (False, "없음", "없는 문서")
        assert verdict(s, sub["doc_id"], KIM)[0]


def test_76_row9_control_grade_needs_clearance_even_for_drafter(db):  # 7.6 9번: 통제기술은 관계가 있어도 `grade_cleared`가 거짓이면 거부(기안자 포함)
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        set_grade(s, did, "통제기술")
        assert verdict(s, did, KIM) == (False, "기안자", "등급 자격 없음")
        assert verdict(s, did, JUNG) == (False, "결재", "등급 자격 없음")
        r = can(s, did, BAE)  # 배성훈은 자격이 있다
        assert r["ok"] and r["relation"] == "결재" and r["watermark_yn"] is True and r["can_print"] is False
        assert verdict(s, did, KANG) == NOREL  # 자격만으로는 열 수 없다. 관계가 먼저


def test_76_row10_watermark_by_grade(db):  # 7.6 10번: `watermark_yn` = 등급 ≥ 대외비(`ap.screen_watermark_grade`)
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        assert can(s, did, KIM)["watermark_yn"] is False  # 사내
        set_grade(s, did, "대외비")
        assert can(s, did, KIM)["watermark_yn"] is True
        set_grade(s, did, "공개")
        assert can(s, did, KIM)["watermark_yn"] is False


def test_83_table_flags_by_relation(db):  # 8.3: 열람이력 창은 기안자·결재·협조·처리한 대결자만, 인쇄는 보기 + 통제기술 아님
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        assert (can(s, did, KIM)["can_history"], can(s, did, JUNG)["can_history"]) == (True, True)
        assert can(s, did, HWANG)["can_history"] is False  # 열람자
        r = can(s, did, HWANG)
        assert r["can_print"] and r["can_comment"] and r["can_opinion"] and r["can_body"] and r["can_attach"]
        finish(s, did)
        assert can(s, did, NOH)["can_history"] is False  # 수신자
        assert can(s, did, NOH)["can_print"] is True
        assert can(s, did, LEE)["can_print"] is False and can(s, did, LEE)["can_comment"] is False


def test_84_no_group_or_super_bypass(db):  # 8.4 관리 권한으로 문서 열기 / 7.6: 권한그룹·`is_super`로 건너뛰는 길이 없다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        for who in (LIM, SEO, YUN, gwadmin_seq(s)):  # 결재관리자·시스템관리자·보안감사·설치 계정
            assert verdict(s, did, who) == NOREL
        finish(s, did)
        for who in (LIM, SEO, YUN, gwadmin_seq(s)):
            assert verdict(s, did, who) == NOREL


def test_84_cross_doc_ids_and_internal_keys(db):  # 8.4 문서 ID를 넘겨짚어 열기: 있는 문서와 없는 문서는 판정이 '거부'로 같고, 내부 키는 임시저장만
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        assert can(s, did, LEE)["ok"] is False and can(s, "GW20990101-999999", LEE)["ok"] is False
        assert can(s, str(seq), LEE)["ok"] is False  # 상신된 문서를 내부 키로 열 수 없다


def test_84_reference_does_not_widen_access_and_hook_registered(db, ex):  # 8.4 참조로 권한 넓히기 + `register_view_check` 등록으로 참조문서 거르기
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        cseq, cid = _doc_c(ex, s)
        assert hooks.view_ok(cseq, HWANG) is True and hooks.view_ok(cseq, KIM) is False
        r = gen_draft(s, KIM, title="참조 시도")
        with pytest.raises(Invalid, match="볼 수 없는 문서"):
            draft_save(uid(s, KIM), {"refs": [cseq]}, r["doc_seq"], session=s)
        # 볼 수 있는 문서는 참조할 수 있다
        ok = gen_draft(s, HWANG, title="내 문서 참조")
        draft_save(uid(s, HWANG), {"refs": [cseq]}, ok["doc_seq"], session=s)


def test_76_user_or_emp_no_both_accepted(db):  # `who`에 user_seq(int)와 사번(str) 둘 다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        assert can(s, did, KIM)["ok"] and can(s, did, uid(s, KIM))["ok"]
        assert can(s, seq, KIM)["ok"]  # `int` 문서 키는 내부 `doc_seq`(다른 처리가 부르는 길)
