"""03 7.1 작성·임시저장·복사·연동 작성, 7.2 상신 트랜잭션(번호마다)."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.ap.drafts import doc_create_from_draft, draft_copy, draft_delete, draft_get, draft_save
from gw.modules.ap.models import ApDoc, ApDocBody, ApDocRel, ApFolder, ApFolderDoc, ApLine, ApRecv
from gw.modules.ap.submit import ap_submit
from gw.modules.nt.models import NtItem

from .helpers import *

T = datetime(2027, 1, 14, 13, 30)


def form(s, cd="GEN_DRAFT"):
    from gw.modules.fm.services import form_get
    return form_get(cd, session=s)["form_seq"]


def test_71_new_save_and_resave(db, ex):  # 7.1 임시저장: 결재 문서 ID 없음, 결재선·수신·열람·참조를 그대로 두고 저장마다 row_ver 증가
    with clock.freeze(T), db() as s:
        r = gen_draft(s, KIM, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG}, {"order": 2, "line_kind": "결재", "emp_no": ""}],
                                      "receivers": [{"kind": "부서", "dept_cd": "D120"}], "viewers": [{"emp_no": HWANG}]})
        d = s.get(ApDoc, r["doc_seq"])
        assert d.doc_id is None and d.status and d.row_ver == 1
        assert [(l.line_no, l.emp_no) for l in lines(s, d.doc_seq)] == [(1, JUNG), (2, "")]  # 빈 칸은 ""로 보관
        assert len(s.scalars(select(ApRecv)).all()) == 2
        r2 = draft_save(uid(s, KIM), {"title": "바꿈"}, r["doc_seq"], r["row_ver"], session=s)
        assert r2["row_ver"] == 2
        with pytest.raises(Conflict):
            draft_save(uid(s, KIM), {"title": "낡음"}, r["doc_seq"], 1, session=s)
        g = draft_get(r["doc_seq"], uid(s, KIM), session=s)
        assert g["title"] == "바꿈" and g["lines"]["approvals"][1]["emp_no"] is None and g["usable"]
        with pytest.raises(NotFound):
            draft_get(r["doc_seq"], uid(s, LEE), session=s)  # 남의 임시저장은 있는지도 모른다


def test_71_only_drafter_and_form_rules(db, ex):  # 7.1 화면 열기·양식: 기안 못 하는 사람, 연동 양식은 거절
    with clock.freeze(T), db() as s:
        seq = gen_draft(s, KIM)["doc_seq"]
        with pytest.raises(Forbidden):
            draft_save(uid(s, LEE), {"title": "x"}, seq, session=s)
        with pytest.raises(Invalid, match="ERP"):
            draft_save(uid(s, KIM), {"form_seq": form(s, "ERP_SLIP"), "body": {"parts": []}}, session=s)


def test_71_delete_only_draft(db, ex):  # 7.1 삭제: 임시저장 문서만, 기안자 본인만
    with clock.freeze(T):
        with db() as s:
            seq = gen_draft(s, KIM)["doc_seq"]
            with pytest.raises(Forbidden):
                draft_delete(seq, uid(s, LEE), session=s)
            did = submit(s, gen_draft(s, KIM)["doc_seq"], KIM)["doc_id"]
            with pytest.raises(Conflict):
                draft_delete(doc_of(s, did).doc_seq, uid(s, KIM), session=s)
            draft_delete(seq, uid(s, KIM), session=s)
            assert s.get(ApDoc, seq) is None and not s.scalars(select(ApLine).where(ApLine.doc_seq == seq)).all()


def test_71_copy_to_write(db, ex):  # 7.1 복사하여 작성: 끝난 문서만, (복사) 제목, 결재선은 새로 추천, 복사원본 관계. 진행 중·남의 문서·연동은 막음
    with clock.freeze(T):
        with db() as s:
            did = submit(s, gen_draft(s, KIM, title="원본")["doc_seq"], KIM)["doc_id"]
            with pytest.raises(Conflict):
                draft_copy(did, uid(s, KIM), session=s)
            with pytest.raises(NotFound):
                draft_copy(did, uid(s, LEE), session=s)
            act(s, did, "반려", JUNG, "x")
            r = draft_copy(did, uid(s, KIM), session=s)
            n = s.get(ApDoc, r["doc_seq"])
            assert n.title == "(복사) 원본" and n.copy_from_doc_seq == doc_of(s, did).doc_seq and n.doc_id is None
            assert [l.emp_no for l in lines(s, n.doc_seq)] == [JUNG, BAE]
            assert s.scalars(select(ApDocRel).where(ApDocRel.from_doc_seq == n.doc_seq)).one().to_doc_seq == n.copy_from_doc_seq
        with db() as s:
            r = erp_draft(ex, s, 9, KIM, "ERP_PJT_BGT", amount="3280000000", title="E", pjt=PJT, pm=KIM)
            ed = submit(s, r["doc_seq"], KIM)["doc_id"]
            act(s, ed, "반려", JUNG, "x")
            with pytest.raises(Invalid, match="연동"):
                draft_copy(ed, uid(s, KIM), session=s)


def test_71_erp_create_idempotent_and_guards(db, ex):  # 7.1 연동: 같은 draft_seq는 있는 문서, 다른 사람은 403, 연동 임시저장은 본문 못 바꿈, 만료·취소는 막음
    with clock.freeze(T):
        with db() as s:
            r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="E", pjt=PJT, pm=KIM)
            again = doc_create_from_draft(1, uid(s, KIM), session=s)
            assert again["doc_seq"] == r["doc_seq"] and again["created"] is False
            with pytest.raises(Forbidden):
                doc_create_from_draft(1, uid(s, LEE), session=s)
            d = s.get(ApDoc, r["doc_seq"])
            assert d.origin_kind and d.draft_seq == 1 and str(d.amount) == "3280000000.00000" or d.amount == 3280000000
            with pytest.raises(Invalid, match="바꿀 수 없"):
                draft_save(uid(s, KIM), {"title": "다른 제목"}, d.doc_seq, session=s)
            with pytest.raises(Invalid):
                draft_save(uid(s, KIM), {"body": free_body()}, d.doc_seq, session=s)
            ex.states[1] = "만료"
            with pytest.raises(Invalid, match="유효 시각"):
                draft_save(uid(s, KIM), {"lines": {"approvals": []}}, d.doc_seq, session=s)
            ex.drafts[2] = dict(ex.drafts[1], draft_seq=2, status="취소")
            with pytest.raises(Conflict):
                doc_create_from_draft(2, uid(s, KIM), session=s)


def test_71_no_ex_hook_registered_is_error(db):  # 7.1: 연동 작성은 04가 없으면 오류(등록이 없을 때)
    with db() as s:
        with pytest.raises(Invalid, match="등록되어 있지 않아"):
            doc_create_from_draft(1, uid(s, KIM), session=s)


# ---------------------------------------------------------------- 7.2 상신 번호마다

def mk(s, emp=KIM, **kw):
    return gen_draft(s, emp, **kw)


def test_72_1_state_and_row_ver(db, ex):  # 7.2 1: 상태가 임시저장이 아님·판이 다름
    with clock.freeze(T), db() as s:
        r = mk(s)
        with pytest.raises(Conflict):
            ap_submit(r["doc_seq"], uid(s, KIM), "x", r["row_ver"] + 5, session=s)
        with pytest.raises(Forbidden):
            ap_submit(r["doc_seq"], uid(s, LEE), "x", r["row_ver"], session=s)
        submit(s, r["doc_seq"], KIM)
        with pytest.raises(Conflict):
            ap_submit(r["doc_seq"], uid(s, KIM), "x", s.get(ApDoc, r["doc_seq"]).row_ver, session=s)


def test_72_2_drafter_cannot_draft(db, ex):  # 7.2 2: 기안할 수 없음(퇴직·휴직 등)
    from gw.modules.og.models import OgEmp
    from plant_common.codes import code
    with clock.freeze(T), db() as s:
        r = mk(s)
        s.scalars(select(OgEmp).where(OgEmp.emp_no == KIM)).one().work_status = code("2003", "퇴직", session=s)
        s.flush()
        with pytest.raises(Invalid, match="기안할 수 없"):
            ap_submit(r["doc_seq"], uid(s, KIM), "x", r["row_ver"], session=s)


def test_72_3_form_not_usable(db, ex):  # 7.2 3: 일반 양식이 사용 안 함이 됨 / 연동은 작성 건 만료·취소 등
    from gw.modules.fm.models import FmForm
    with clock.freeze(T):
        with db() as s:
            r = mk(s)
            s.scalars(select(FmForm).where(FmForm.form_cd == "GEN_DRAFT")).one().use_yn = False
            s.flush()
            with pytest.raises(Invalid, match="더 쓸 수 없"):
                ap_submit(r["doc_seq"], uid(s, KIM), "x", r["row_ver"], session=s)
        with db() as s:
            r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="E", pjt=PJT, pm=KIM)
            for st, msg in (("만료", "유효 시각"), ("취소", "취소"), ("첨부 받는 중", "첨부")):
                ex.states[1] = st
                with pytest.raises(Invalid, match=msg):
                    submit(s, r["doc_seq"], KIM)


def test_72_4_body_and_erp_hash(db, ex):  # 7.2 4: 본문 오류 / ERP 본문이 작성 건과 다름
    with clock.freeze(T):
        with db() as s:
            r = gen_draft(s, KIM)
            b = s.get(ApDocBody, r["doc_seq"])
            b.body_json = '{"tpl_cd":"TPL_DRAFT","tpl_rev":1,"parts":[]}'
            s.flush()
            with pytest.raises(Invalid, match="본문"):
                submit(s, r["doc_seq"], KIM)
        with db() as s:
            r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="E", pjt=PJT, pm=KIM)
            ex.drafts[1]["body_hash"] = "0" * 64
            with pytest.raises(Invalid, match="ERP 본문"):
                submit(s, r["doc_seq"], KIM)


def test_72_5_grade_lower_than_default(db, ex):  # 7.2 5: 일반은 고른 등급 ≥ 양식 기본 등급
    with clock.freeze(T), db() as s:
        r = mk(s)
        s.get(ApDoc, r["doc_seq"]).sec_grade = code_of(s, "공개")
        s.flush()
        with pytest.raises(Invalid, match="기본 등급"):
            submit(s, r["doc_seq"], KIM)


def code_of(s, name):
    from plant_common.codes import code
    return code("1508", name, session=s)


def test_72_6_line_validate_blocks(db, ex):  # 7.2 6: 결재선 막음(기안자 본인·고정 칸·결재자 고르기)과 이유 목록, 아무것도 저장하지 않는다
    with clock.freeze(T):
        for approvals, msg in (([{"order": 1, "line_kind": "결재", "emp_no": KIM}, {"order": 2, "line_kind": "결재", "emp_no": JUNG}, {"order": 3, "line_kind": "결재", "emp_no": BAE}], "기안자"),
                               ([{"order": 1, "line_kind": "결재", "emp_no": BAE}], "고정 칸"),
                               ([{"order": 1, "line_kind": "결재", "emp_no": JUNG}, {"order": 2, "line_kind": "결재", "emp_no": ""}, {"order": 3, "line_kind": "결재", "emp_no": BAE}], "고르십시오")):
            with db() as s:
                r = mk(s, lines={"approvals": approvals})
            with pytest.raises(Invalid, match=msg) as ei:
                with db() as s:
                    submit(s, r["doc_seq"], KIM)
            assert ei.value.extra["items"]
            with db() as s:
                d = s.get(ApDoc, r["doc_seq"])
                assert d.doc_id is None and d.status == code_of_status(s, "임시저장")


def code_of_status(s, name):
    from plant_common.codes import code
    return code("3501", name, session=s)


def test_72_6_drafter_in_line_and_control_grade(db, ex):  # 7.2 6: 통제기술 문서에 자격 없는 사람을 넣으면 막는다
    with clock.freeze(T), db() as s:
        r = mk(s, emp=BAE, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG}]})
        draft_save(uid(s, BAE), {"sec_grade": "통제기술"}, r["doc_seq"], session=s)
        with pytest.raises(Invalid, match="자격"):
            submit(s, r["doc_seq"], BAE)


def test_72_7_to_13_result(db, ex):  # 7.2 7~13: 문서 ID, 칸 사본·플래그, 규정 판·행, 상신 이력, 자동 담기, 알림, ex_emit 순서
    with clock.freeze(T):
        with db() as s:
            s.add(ApFolder(owner_user_seq=uid(s, KIM), folder_name="F", show_progress_yn=True, show_done_yn=True,
                           auto_form_seqs=str(form(s)), sort_order=1))
            s.flush()
            r = mk(s, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG}, {"order": 2, "line_kind": "결재", "emp_no": BAE}],
                             "viewers": [{"emp_no": HWANG}]})
            res = submit(s, r["doc_seq"], KIM, "의견")
            d = doc_of(s, res["doc_id"])
            assert res["doc_id"] == "GW20270114-000001"  # 7
            ls = lines(s, d.doc_seq)  # 8
            assert [(l.line_no, l.name_snap, l.grade_name_snap, l.duty_name_snap) for l in ls[1:]] == [
                (1, "정민아", "부장", "팀장"), (2, "배성훈", "상무", "본부장")]
            assert ls[0].comment == "의견" and ls[2].final_auth_yn and ls[1].fixed_yn and not ls[1].added_yn
            assert (d.reg_rev, d.reg_row_no, d.line_diff_cnt) == (1, 6, 0) and d.rule_seq
            assert s.get(ApDocBody, d.doc_seq).body_hash and d.submitted_at == T  # 9
            assert s.scalars(select(ApFolderDoc)).one().doc_seq == d.doc_seq  # 11
            titles = [i.card_json[:30] for i in s.scalars(select(NtItem))]
            assert any("결재요청" in t for t in titles) and any("열람" in t for t in titles)  # 12
            assert ex.emitted[0][1:4] == ("상신", KIM, "의견") and ex.emitted[0][4]["drafter_emp_no"] == KIM  # 13
            assert logs(s, d.doc_seq)[0][0] == "상신"  # 10


def test_72_diff_is_recorded(db, ex):  # 7.2 8: 추천과 다른 곳 수와 diff 요약(자유 양식에 칸을 더함)
    with clock.freeze(T), db() as s:
        r = mk(s, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG}, {"order": 2, "line_kind": "결재", "emp_no": NOH},
                                        {"order": 3, "line_kind": "결재", "emp_no": BAE}]})
        d = doc_of(s, submit(s, r["doc_seq"], KIM)["doc_id"])
        assert d.line_diff_cnt == 1 and NOH in d.line_diff_json
        assert [l.added_yn for l in lines(s, d.doc_seq)[1:]] == [False, True, False]


def test_72_13_ex_emit_failure_rolls_back_submit(db, ex):  # 7.2 13: ex_emit 오류면 전체를 되돌린다(번호도 문서 상태도)
    with clock.freeze(T):
        with db() as s:
            r = mk(s)
        ex.fail_on = "상신"
        with pytest.raises(RuntimeError):
            with db() as s:
                submit(s, r["doc_seq"], KIM)
        with db() as s:
            d = s.get(ApDoc, r["doc_seq"])
            assert d.doc_id is None and d.row_ver == 1 and not s.scalars(select(NtItem)).all()
            assert [l.line_no for l in lines(s, d.doc_seq)] == [1, 2]


def test_71_attach_group_ownership_on_save(db, ex):  # 7.1 첨부: 본문의 attach_group_seq는 그 문서의 묶음(또는 이 기안자가 새 문서를 위해 방금 올린 묶음)만 받는다
    from plant_common import context as ctxmod

    from gw import core
    from gw.modules.ap.draft_files import draft_file_put

    with clock.freeze(T), db() as s:
        with ctxmod.use(user_seq=uid(s, KIM)):
            mine = core.attach_put(None, [{"file_name": "a.txt", "data": b"1"}], "사내", "자사", "03", "ap_doc", None, session=s)[0]
        with ctxmod.use(user_seq=uid(s, LEE)):
            others = core.attach_put(None, [{"file_name": "b.txt", "data": b"2"}], "사내", "자사", "03", "ap_doc", None, session=s)[0]
        erp_copy = core.attach_put(None, [{"file_name": "c.txt", "data": b"3"}], "사내", "자사", "04", "ex_draft", 5, session=s)[0]
        # ① 새 문서: 남의 묶음·ERP 사본·없는 묶음·만든 사람을 알 수 없는 묶음은 Forbidden, 방금 올린 내 묶음만 받는다
        def new_with(gseq):
            return draft_save(uid(s, KIM), {"form_seq": form(s), "title": "첨부 시험", "body": free_body(), "attach_group_seq": gseq}, session=s)

        for bad in (others, erp_copy, 999999, True, "1"):
            with pytest.raises(Forbidden):
                new_with(bad)
        seq = new_with(mine)["doc_seq"]
        assert s.get(ApDoc, seq).attach_group_seq == mine
        # ② 이미 문서에 붙은 묶음은 다른 문서에 붙일 수 없다(남의 문서든 내 다른 문서든)
        with pytest.raises(Forbidden):
            draft_save(uid(s, KIM), {"attach_group_seq": mine}, gen_draft(s, KIM)["doc_seq"], session=s)
        # ③ 남의 묶음·ERP 사본을 저장으로 끼워 넣을 수 없다(기존 문서의 묶음은 그대로)
        other_doc = gen_draft(s, KIM)["doc_seq"]
        with pytest.raises(Forbidden):
            draft_save(uid(s, KIM), {"attach_group_seq": others}, other_doc, session=s)
        with pytest.raises(Forbidden):
            draft_save(uid(s, KIM), {"attach_group_seq": erp_copy}, other_doc, session=s)
        assert s.get(ApDoc, other_doc).attach_group_seq is None
        # ④ 그 문서가 화면에서 올려 만든 묶음(src_seq가 그 문서)은 본문이 다시 말해도 받는다
        up = draft_file_put(other_doc, uid(s, KIM), [{"file_name": "d.txt", "data": b"4"}], session=s)["attach_group_seq"]
        assert draft_save(uid(s, KIM), {"attach_group_seq": up, "title": "같은 묶음"}, other_doc, session=s)["doc_seq"] == other_doc
