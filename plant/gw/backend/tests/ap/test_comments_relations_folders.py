"""03 결재 댓글(7.3·7.10 AP-COMMENT), 참조문서 고르기 03-09(5.9), 문서연동맵 03-07(5.7), 개인문서함 03-10(5.10) — 8.4절 "참조·연동맵으로 권한 넓히기"."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.ap import hooks
from gw.modules.ap.boxes import ap_box_counts, ap_box_list, ap_box_page
from gw.modules.ap.comments import ap_comment_add, ap_comment_delete, ap_comment_list
from gw.modules.ap.drafts import draft_copy, draft_save
from gw.modules.ap.folders import (
    folder_add_docs, folder_apply_auto, folder_delete, folder_docs, folder_get, folder_list, folder_remove_docs, folder_rename,
    folder_save,
)
from gw.modules.ap.models import ApComment, ApDoc, ApDocRel, ApFolderDoc
from gw.modules.ap.relations import LOCK_TEXT, REF_LOCK_TEXT, ap_doc_map, ap_ref_candidates
from gw.modules.ap.view import doc_open
from gw.modules.nt.models import NtItem

from .view_helpers import *  # noqa: F401,F403


def items_of(s, emp, needle):
    return [i for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, emp) and needle in i.card_json]


# ---------------------------------------------------------------- 결재 댓글


def test_comment_write_list_notify_and_delete(db):  # 7.3 결재 댓글·7.10 AP-COMMENT: 볼 수 있는 사람이 단다, 기안자에게 알림(본인 댓글은 제외), 본인만 지운다(삭제 표시)
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, title="댓글 문서", viewers=[{"emp_no": HWANG}])
        c1 = ap_comment_add(did, uid(s, JUNG), "확인했습니다", session=s)
        assert len(items_of(s, KIM, "(전자결재) 결재 댓글")) == 1
        c2 = ap_comment_add(did, uid(s, KIM), "<b>감사</b> & 답글", session=s)  # 기안자 본인의 댓글은 알리지 않는다
        assert len(items_of(s, KIM, "(전자결재) 결재 댓글")) == 1
        ap_comment_add(did, uid(s, HWANG), "열람자도 쓴다", session=s)  # 열람자
        rows = ap_comment_list(did, uid(s, BAE), session=s)
        assert [(r["writer_label"], r["body"]) for r in rows] == [
            ("정민아 부장 / PM팀", "확인했습니다"), ("김도윤 대리 / PM팀", "<b>감사</b> & 답글"), ("황지민 사원 / 재무팀", "열람자도 쓴다")]  # 글만, 문자 그대로
        assert [r["mine"] for r in rows] == [False, False, False]
        with pytest.raises(Forbidden):
            ap_comment_delete(did, c1["cmt_seq"], uid(s, KIM), session=s)  # 남의 댓글
        with pytest.raises(NotFound):
            ap_comment_delete(did, 99999, uid(s, KIM), session=s)
        ap_comment_delete(did, c1["cmt_seq"], uid(s, JUNG), session=s)
        rows = ap_comment_list(did, uid(s, KIM), session=s)
        assert rows[0]["deleted_yn"] is True and rows[0]["body"] is None and rows[0]["deleted_text"] == "삭제된 댓글입니다"
        assert s.get(ApComment, c1["cmt_seq"]).body == "확인했습니다"  # 행은 남는다
        assert [r["mine"] for r in rows] == [False, True, False]
        m = doc_open(did, uid(s, KIM), "box", session=s)
        assert [r["deleted_yn"] for r in m["comments"]] == [True, False, False]  # 문서 보기에도 같은 목록


def test_comment_access_follows_view_rules(db):  # 댓글도 열람 판정을 거친다: 관계 없는 사람·임시저장 문서·수신 전은 404, 임시저장은 달 수 없다, 길이·빈 글 검사
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}])
        for who in (LEE, LIM, SEO, YUN, NOH, gwadmin_seq(s)):  # 수신자는 완료 전에는 못 본다
            with pytest.raises(NotFound):
                ap_comment_add(did, who if isinstance(who, int) else uid(s, who), "x", session=s)
            with pytest.raises(NotFound):
                ap_comment_list(did, who if isinstance(who, int) else uid(s, who), session=s)
        with pytest.raises(Invalid, match="1000자"):
            ap_comment_add(did, uid(s, JUNG), "가" * 1001, session=s)
        with pytest.raises(Invalid):
            ap_comment_add(did, uid(s, JUNG), "  ", session=s)
        ap_comment_add(did, uid(s, JUNG), "가" * 1000, session=s)
        act(s, did, "승인", JUNG)
        act(s, did, "승인", BAE)
        ap_comment_add(did, uid(s, NOH), "수신 확인했습니다", session=s)  # 완료 뒤 수신자도
        d = gen_draft(s, KIM, title="초안")
        with pytest.raises(Invalid, match="임시저장"):
            ap_comment_add(str(d["doc_seq"]), uid(s, KIM), "x", session=s)
        with pytest.raises(NotFound):
            ap_comment_list(str(d["doc_seq"]), uid(s, LEE), session=s)


def test_comment_on_rejected_and_recalled_docs_and_attachment(db):  # 진행·완료·반려·회수 모두 댓글 가능, 첨부는 문서 등급·출처로 `attach_put`
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        act(s, did, "반려", JUNG, "사유")
        c = ap_comment_add(did, uid(s, KIM), "보완해 다시 올리겠습니다", files=[{"file_name": "안전관리계획.pdf", "data": b"%PDF-1.4 x"}], session=s)
        row = s.get(ApComment, c["cmt_seq"])
        assert row.attach_group_seq is not None
        rows = ap_comment_list(did, uid(s, JUNG), session=s)
        assert [a["file_name"] for a in rows[0]["attachments"]] == ["안전관리계획.pdf"]
        seq2, did2 = general_doc(s, LEE, title="회수 문서")
        act(s, did2, "회수", LEE, "사유")
        ap_comment_add(did2, uid(s, LEE), "회수했습니다", session=s)


# ---------------------------------------------------------------- 참조문서 고르기 03-09


def _with_ref(s, drafter, target_seq, *, viewers=None, title="참조 문서"):
    r = gen_draft(s, drafter, title=title)
    from gw.modules.ap.drafts import lines_dict
    ln = lines_dict(s, r["doc_seq"])
    ln["viewers"] = viewers or []
    draft_save(uid(s, drafter), {"refs": [target_seq], "lines": ln}, r["doc_seq"], session=s)
    return r["doc_seq"], submit(s, r["doc_seq"], drafter)["doc_id"]


@pytest.fixture()
def demo(db, ex):
    return build_demo(db, ex)


def test_59_ref_candidates_only_viewable_docs_and_filters(db, demo):  # 5.9: 지금 볼 수 있는 문서만, 임시저장은 못 고른다, 함·양식·기간·검색(제목·문서번호·ID)
    with clock.freeze(D_DAY), db() as s:
        k = uid(s, KIM)
        r = ap_ref_candidates(k, session=s)  # 기본 `완료 > 상신`
        assert r["box"] == "완료상신" and [x["doc_id"] for x in r["items"]] == [demo["A"]]
        assert [x["doc_id"] for x in ap_ref_candidates(uid(s, BAE), "완료승인", session=s)["items"]] == [demo["B2"], demo["A"]]
        assert [x["doc_id"] for x in ap_ref_candidates(uid(s, BAE), "완료승인", q="PPR-2026", session=s)["items"]] == [demo["B2"]]
        assert [x["doc_id"] for x in ap_ref_candidates(uid(s, BAE), "완료승인", q=demo["A"], session=s)["items"]] == [demo["A"]]
        assert ap_ref_candidates(uid(s, BAE), "완료승인", period="1개월", session=s)["items"] == []
        assert ap_ref_candidates(k, "진행상신", session=s)["total"] == 1
        with pytest.raises(Invalid):
            ap_ref_candidates(k, "임시저장", session=s)
        with pytest.raises(Invalid):
            ap_ref_candidates(k, q="예", session=s)
        gen_draft(s, KIM, title="초안")  # 임시저장 문서는 어느 함으로도 나오지 않는다
        assert all(x["status"] != "임시저장" for b in ("진행상신", "완료상신", "회수") for x in ap_ref_candidates(k, b, session=s)["items"])
        set_grade(s, demo["A"], "통제기술")  # 관계가 있어도 자격이 없으면 후보에서 빠진다
        assert ap_ref_candidates(k, session=s)["items"] == []
        assert [x["doc_id"] for x in ap_ref_candidates(uid(s, BAE), "완료승인", session=s)["items"]] == [demo["B2"], demo["A"]]


def test_59_reference_does_not_grant_access_and_shows_lock(db, demo):  # 5.9 ②·8.4: 참조로 이어도 보는 사람에게 열람 권한이 생기지 않는다 — "참조문서 (열람 권한 없음)"과 양식 이름표만
    with clock.freeze(D_DAY), db() as s:
        xseq, xid = _with_ref(s, KIM, demo["seq"]["A"], viewers=[{"emp_no": HWANG}])
        assert s.scalars(select(ApDocRel).where(ApDocRel.from_doc_seq == xseq)).one().to_doc_seq == demo["seq"]["A"]
        k = doc_open(xid, uid(s, KIM), "box", session=s)
        assert k["refs"] == [{"viewable": True, "doc_id": demo["A"], "form_name": "실행예산 품의서(연동)", "title": "실행예산_PM팀_202603090001",
                              "status": "완료", "doc_no": k["refs"][0]["doc_no"]}]
        h = doc_open(xid, uid(s, HWANG), "box", session=s)  # 새 문서의 열람자는 A를 볼 수 없다
        assert h["ok"] and h["refs"] == [{"viewable": False, "label": REF_LOCK_TEXT, "form_name": "실행예산 품의서(연동)"}]
        assert doc_open(demo["A"], uid(s, HWANG), "ref", session=s)["ok"] is False  # 참조 경로로도 A는 열리지 않는다
        b = doc_open(xid, uid(s, BAE), "box", session=s)  # 배성훈은 A를 처리했으므로 본다
        assert b["refs"][0]["viewable"] is True


def test_72_submit_drops_refs_that_became_invisible(db, demo):  # 7.1·7.2 + `register_view_check`: 볼 수 없는 문서는 참조할 수 없다
    with clock.freeze(D_DAY), db() as s:
        r = gen_draft(s, LEE, title="남의 문서 참조")
        with pytest.raises(Invalid, match="볼 수 없는 문서"):
            draft_save(uid(s, LEE), {"refs": [demo["seq"]["A"]]}, r["doc_seq"], session=s)


def test_53_draft_get_ref_docs_show_title_only_when_viewable(db, demo):  # 5.3·5.9 ②: 작성 화면의 `ref_docs`는 볼 수 있는 문서만 제목·문서 ID를 싣고, 못 보는 문서는 잠금 문구와 양식 이름표만
    from gw.modules.ap.drafts import draft_get

    with clock.freeze(D_DAY), db() as s:
        a = demo["seq"]["A"]
        k = gen_draft(s, KIM, title="참조 보이는 문서")
        draft_save(uid(s, KIM), {"refs": [a]}, k["doc_seq"], session=s)  # 김도윤은 A를 볼 수 있다
        d = draft_get(k["doc_seq"], uid(s, KIM), session=s)
        assert d["refs"] == [a]  # 있던 필드는 그대로
        assert d["ref_docs"] == [{"doc_seq": a, "viewable": True, "doc_id": demo["A"], "doc_no": d["ref_docs"][0]["doc_no"],
                                  "form_name": "실행예산 품의서(연동)", "title": "실행예산_PM팀_202603090001", "status": "완료",
                                  "drafter_label": s.get(ApDoc, a).drafter_label, "label": "실행예산_PM팀_202603090001"}]
        assert d["ref_docs"][0]["drafter_label"]
        # 이하늘은 A를 볼 수 없다. 저장 때는 막히므로(위 test_72) 관계 행을 직접 넣어, 보던 문서를 못 보게 된 경우를 만든다
        r = gen_draft(s, LEE, title="못 보는 문서 참조")
        s.add(ApDocRel(from_doc_seq=r["doc_seq"], to_doc_seq=a, rel_kind=code("3509", "참조문서", session=s)))
        s.flush()
        e = draft_get(r["doc_seq"], uid(s, LEE), session=s)
        assert e["refs"] == [a]
        assert e["ref_docs"] == [{"doc_seq": a, "viewable": False, "doc_id": None, "doc_no": None, "form_name": "실행예산 품의서(연동)",
                                  "title": None, "status": None, "drafter_label": None, "label": REF_LOCK_TEXT}]
        assert "실행예산_PM팀" not in str(e["ref_docs"]) and demo["A"] not in str(e["ref_docs"])  # 제목·문서 ID가 새지 않는다


# ---------------------------------------------------------------- 문서연동맵 03-07


def _erp_hooks(demo):
    s_ = demo["seq"]
    rounds = [{"appr_round": 1, "doc_seq": s_["B1"], "doc_id": demo["B1"], "status": "반려"},
              {"appr_round": 2, "doc_seq": s_["B2"], "doc_id": demo["B2"], "status": "완료"}]
    hooks.register_ex_hook("ex_rounds_of", lambda q: rounds if q in (s_["B1"], s_["B2"]) else [])
    hooks.register_ex_hook("ex_source_of", lambda q: {"doc_kind_name": "(PMS)구매품의", "erp_doc_no": "PUApproReq202611160002",
                                                      "appr_round": 2} if q == s_["B2"] else None)
    hooks.register_ex_hook("ex_result_of", lambda q: [{"kind": "확정성공", "slip_no": "구매품의확정",
                                                       "replied_at": "2026-11-19 10:02"}] if q == s_["B2"] else [])


def test_57_map_erp_rounds_for_drafter(db, demo):  # 5.7·7.13 03-07: 이하늘이 B-2의 맵을 열면 B-1(회차 1 → 2)과 ERP 상자
    _erp_hooks(demo)
    with clock.freeze(D_DAY), db() as s:
        m = ap_doc_map(demo["B2"], uid(s, LEE), session=s)
        keys = {n["key"]: n for n in m["nodes"]}
        assert set(keys) == {demo["B1"], demo["B2"]} and keys[demo["B2"]]["is_self"] and keys[demo["B2"]]["level"] == 0
        assert keys[demo["B1"]]["status"] == "반려" and keys[demo["B1"]]["doc_no_label"] == "미부여" and keys[demo["B1"]]["level"] == 1
        assert m["edges"] == [{"from": demo["B1"], "to": demo["B2"], "kind": "ERP 회차", "label": "회차 1 → 2"}]
        erp = keys[demo["B2"]]["erp"]
        assert (erp["doc_kind_name"], erp["erp_doc_no"], erp["result"], erp["slip_no"]) == ("(PMS)구매품의", "PUApproReq202611160002", "확정성공", "구매품의확정")
        assert keys[demo["B2"]]["doc_no"].startswith("PPR-2026-") and keys[demo["B2"]]["done_at"] is not None
        assert [(i["relation"], i["level"], i["doc_id"]) for i in m["items"]] == [("ERP 회차", 1, demo["B1"])]
        assert "발주" not in str(m)  # 그룹웨어는 ERP의 다음 문서를 모른다(5.7 ③)


def test_57_map_locks_unviewable_documents(db, demo):  # 5.7 ② 7.13: 배성훈이 B-2의 맵을 열면 B-1은 잠금 상자(관계만) — 종료 칸이라 볼 수 없다. ID·제목·양식은 새지 않는다
    _erp_hooks(demo)
    with clock.freeze(D_DAY), db() as s:
        m = ap_doc_map(demo["B2"], uid(s, BAE), session=s)
        locked = [n for n in m["nodes"] if n["locked"]]
        assert len(locked) == 1 and locked[0] == {"key": "locked-1", "locked": True, "level": 1, "label": LOCK_TEXT}
        assert m["edges"] == [{"from": "locked-1", "to": demo["B2"], "kind": "ERP 회차", "label": "회차 1 → 2"}]
        assert demo["B1"] not in str(m) and "구매품의_구매팀" not in str([n for n in m["nodes"] if n["locked"]])
        assert m["items"] == [{"relation": "ERP 회차", "level": 1, "locked": True, "label": LOCK_TEXT}]
        for who in (HWANG, YUN, SEO, LIM, KANG):  # 문서를 볼 수 없는 사람은 맵을 열 수 없다(B-2부터 볼 수 없다)
            with pytest.raises(NotFound):
                ap_doc_map(demo["B2"], uid(s, who), session=s)
        for who in (KIM, NOH):  # 두 문서를 모두 처리한 사람은 둘 다 본다
            assert not any(n["locked"] for n in ap_doc_map(demo["B2"], uid(s, who), session=s)["nodes"])


def test_57_map_reference_edges_depth_and_no_leak_through_lock(db, demo):  # 5.7: 참조문서 관계(참조한 쪽 → 참조된 쪽), 잠금 상자 너머는 따라가지 않는다, 남의 임시저장은 내지 않는다
    with clock.freeze(D_DAY), db() as s:
        xseq, xid = _with_ref(s, KIM, demo["seq"]["A"], viewers=[{"emp_no": HWANG}])
        k = ap_doc_map(xid, uid(s, KIM), session=s)
        assert [(e["from"], e["to"], e["kind"]) for e in k["edges"]] == [(xid, demo["A"], "참조문서")]
        a = ap_doc_map(demo["A"], uid(s, KIM), session=s)  # 반대쪽에서도 보인다
        assert {n["key"] for n in a["nodes"]} == {demo["A"], xid}
        h = ap_doc_map(xid, uid(s, HWANG), session=s)  # 열람자는 A를 볼 수 없다
        assert [n["locked"] for n in h["nodes"]] == [False, True] and demo["A"] not in str(h)
        assert h["edges"][0]["kind"] == "참조문서" and h["edges"][0]["to"] == "locked-1"
        assert len(ap_doc_map(demo["A"], uid(s, KIM), 0, session=s)["nodes"]) == 1  # 단계 0이면 이 문서뿐
        # 반려된 일반 문서의 복사본(임시저장): 기안자는 점선(원본 → 사본)을 보고 다른 사람은 그 문서가 있는지도 모른다
        seq, did = general_doc(s, KIM, title="복사할 문서")
        act(s, did, "반려", JUNG, "사유")
        c = draft_copy(did, uid(s, KIM), session=s)
        m = ap_doc_map(did, uid(s, KIM), session=s)
        assert [(e["kind"], e["from"]) for e in m["edges"]] == [("복사원본", did)] and len(m["nodes"]) == 2
        j = ap_doc_map(did, uid(s, JUNG), session=s)
        assert len(j["nodes"]) == 1 and j["edges"] == []  # 남의 임시저장은 잠금 상자로도 내지 않는다


# ---------------------------------------------------------------- 개인문서함 03-10


def test_510_folder_crud_rules(db):  # 5.10: 묶음 이름 50자·내 묶음 안에서 유일, 최대 20개, 이름 바꾸기, 지우기(담긴 문서는 그대로)
    with clock.freeze(D_DAY), db() as s:
        k = uid(s, KIM)
        f = folder_save(k, {"name": "회의록+지출결의", "show_progress_yn": True}, session=s)
        assert (f["name"], f["show_progress_yn"], f["show_done_yn"], f["doc_count"]) == ("회의록+지출결의", True, False, 0)
        with pytest.raises(Conflict, match="같은 이름"):
            folder_save(k, {"name": "회의록+지출결의"}, session=s)
        folder_save(uid(s, LEE), {"name": "회의록+지출결의"}, session=s)  # 다른 사람의 묶음과는 겹쳐도 된다
        with pytest.raises(Invalid):
            folder_save(k, {"name": "  "}, session=s)
        with pytest.raises(Invalid, match="50자"):
            folder_save(k, {"name": "가" * 51}, session=s)
        r = folder_rename(k, f["folder_seq"], "새 이름", session=s)
        assert r["name"] == "새 이름" and folder_get(k, f["folder_seq"], session=s)["name"] == "새 이름"
        second = folder_save(k, {"name": "둘째"}, session=s)
        with pytest.raises(Conflict, match="같은 이름"):
            folder_rename(k, second["folder_seq"], "새 이름", session=s)
        for i in range(18):
            folder_save(k, {"name": f"묶음{i}"}, session=s)
        assert len(folder_list(k, session=s)) == 20
        with pytest.raises(Conflict, match="20개"):
            folder_save(k, {"name": "스물한째"}, session=s)
        seq, did = general_doc(s, KIM)
        folder_add_docs(k, f["folder_seq"], [did], session=s)
        d = folder_delete(k, f["folder_seq"], session=s)
        assert d["released"] == 1 and s.get(ApDoc, seq) is not None  # 담긴 문서는 지워지지 않는다
        assert len(folder_list(k, session=s)) == 19


def test_510_only_own_submitted_docs_and_only_owner_sees(db):  # 5.10 ①④: 내가 기안한 문서만(임시저장 뺌), 묶음은 본인만 — 결재관리자·보안감사·설치 계정도 남의 묶음을 못 본다
    with clock.freeze(D_DAY), db() as s:
        k = uid(s, KIM)
        f = folder_save(k, {"name": "내 묶음"}, session=s)["folder_seq"]
        seq, did = general_doc(s, KIM)
        other_seq, other = general_doc(s, LEE, title="남의 문서")
        draft = gen_draft(s, KIM, title="초안")
        assert folder_add_docs(k, f, [did, did], session=s) == {"added": 1, "skipped": 1}
        with pytest.raises(NotFound):
            folder_add_docs(k, f, [other], session=s)  # 남의 문서는 있는지도 알리지 않는다
        with pytest.raises(NotFound):
            folder_add_docs(k, f, ["GW20990101-999999"], session=s)
        with pytest.raises(NotFound):
            folder_add_docs(k, f, [str(draft["doc_seq"])], session=s)  # 임시저장 문서는 결재 문서 ID가 없어 담을 수 없다
        for who in (LIM, YUN, SEO, LEE, gwadmin_seq(s)):
            u = who if isinstance(who, int) else uid(s, who)
            assert all(x["folder_seq"] != f for x in folder_list(u, session=s))
            with pytest.raises(NotFound):
                folder_get(u, f, session=s)
            with pytest.raises(NotFound):
                folder_docs(u, f, session=s)
            with pytest.raises(NotFound):
                folder_delete(u, f, session=s)
            with pytest.raises(NotFound):
                folder_add_docs(u, f, [did], session=s)
        assert folder_remove_docs(k, f, [did], session=s) == {"removed": 1}
        assert folder_remove_docs(k, f, [did], session=s) == {"removed": 0}


def test_510_713_sample_folder_counts_in_left_menu(db, demo):  # 7.13 개인문서함 견본: `HRS-260302-001`(☑진행 > 상신, ☑완료 > 상신, 자동 담기 `실행예산 품의서(연동)`) — A(양식 자동)·D(직접) → 메뉴에 (1)씩
    with clock.freeze(D_DAY), db() as s:
        k = uid(s, KIM)
        a_form = doc_of(s, demo["A"]).form_seq
        f = folder_save(k, {"name": "HRS-260302-001", "show_progress_yn": True, "show_done_yn": True, "auto_form_seqs": [a_form]}, session=s)
        assert f["auto_form_seqs"] == [a_form]
        assert folder_apply_auto(k, f["folder_seq"], session=s) == {"added": 1}  # "이미 상신한 문서에도 적용"
        assert folder_apply_auto(k, f["folder_seq"], session=s) == {"added": 0}
        folder_add_docs(k, f["folder_seq"], [demo["D"]], session=s)
        docs = folder_docs(k, f["folder_seq"], session=s)
        assert [(x["doc_id"], x["added_kind"], x["status"], x["badge"]) for x in docs] == [
            (demo["D"], "직접", "진행", "결재보류"), (demo["A"], "양식 자동", "완료", "완료")]
        menu = ap_box_counts(k, session=s)["folders"]
        assert menu == [{"folder_seq": f["folder_seq"], "name": "HRS-260302-001", "box": "진행상신", "count": 1},
                        {"folder_seq": f["folder_seq"], "name": "HRS-260302-001", "box": "완료상신", "count": 1}]
        assert [x["doc_id"] for x in ap_box_list(k, "진행상신", 5, folder_seq=f["folder_seq"], session=s)] == [demo["D"]]
        assert [x["doc_id"] for x in ap_box_list(k, "완료상신", 5, folder_seq=f["folder_seq"], session=s)] == [demo["A"]]
        assert ap_box_page(k, "완료상신", folder_seq=f["folder_seq"], session=s)["title"] == "상신 > HRS-260302-001 (1개의 글)"
        # 묶음은 열람 권한과 관계없다(⑤): 자격이 없는 통제기술 문서는 제목이 가려진다
        set_grade(s, demo["D"], "통제기술")
        assert [x["title"] for x in folder_docs(k, f["folder_seq"], session=s) if x["doc_id"] == demo["D"]] == ["***"]
        folder_save(k, {"folder_seq": f["folder_seq"], "show_done_yn": False}, session=s)
        assert [x["box"] for x in ap_box_counts(k, session=s)["folders"]] == ["진행상신"]
        with pytest.raises(Invalid):
            folder_save(k, {"name": "잘못된 양식", "auto_form_seqs": [99999]}, session=s)


def test_510_folder_changes_are_audited(db):  # 03 3.3·5.10 ④: 묶음 바꿈은 `@audited('ap_folder')`로 데이터 변경 기록에 남는다
    from gw.modules.sy.models import SyDataChangeLog
    with clock.freeze(D_DAY):
        with db() as s:
            from plant_common import context as ctxmod
            with ctxmod.use(user_seq=uid(s, KIM), actor_kind="user"):
                folder_save(uid(s, KIM), {"name": "감사 시험"}, session=s)
        with db() as s:
            assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "ap_folder")).first() is not None
