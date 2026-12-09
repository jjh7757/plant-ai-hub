"""03 7.9 결재함 계산과 대시보드, 2.1·5.1·5.2절 함마다, 7.13절 D(2027-01-18)의 사람별 결재함 건수·03-01 화면 재현."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from plant_common import clock
from plant_common.errors import Invalid, NotFound

from gw.modules.al.models import AlAbsence
from gw.modules.ap import hooks
from gw.modules.ap.boxes import BOXES, ap_box_counts, ap_box_list, ap_box_page, ap_counts, ap_home
from gw.modules.ap.view import doc_open
from tests.al.helpers import absence

from .view_helpers import *  # noqa: F401,F403

# 7.13절 "사람별 결재함" (결재할 문서, 진행>상신, 진행>승인, 완료>상신, 완료>승인, 완료>반려). 나머지 함(임시저장·회수·수신·참조/열람)은 모두 0
TABLE = {
    KIM: (0, 1, 0, 1, 1, 1), JO: (1, 0, 0, 0, 0, 0), LIM: (1, 0, 0, 0, 1, 0), BAE: (1, 0, 0, 0, 2, 0), LEE: (0, 0, 0, 1, 0, 1),
    JUNG: (0, 0, 1, 0, 1, 0), NOH: (0, 0, 0, 0, 1, 1), HWANG: (0, 1, 0, 0, 0, 0), KANG: (0, 0, 0, 0, 1, 0)}
COLS = ("결재할문서", "진행상신", "진행승인", "완료상신", "완료승인", "완료반려")
ZERO_BOXES = ("임시저장", "회수", "진행참조열람", "완료수신", "완료참조열람")


@pytest.fixture()
def demo(db, ex):
    return build_demo(db, ex)


def test_713_box_counts_per_person_on_d(db, demo):  # 7.13 사람별 결재함 — D = 2027-01-18의 건수 재현(9명 × 11개 함)
    with clock.freeze(D_DAY), db() as s:
        for emp, row in TABLE.items():
            c = ap_box_counts(uid(s, emp), session=s)["counts"]
            assert set(c) == set(BOXES) and len(BOXES) == 11, emp
            assert tuple(c[b] for b in COLS) == row, emp
            assert all(c[b] == 0 for b in ZERO_BOXES), emp
        # 정민아는 문서 D를 승인했고(진행>승인) 지금 차례가 아니다. 강태호는 B-2를 어느 함에서도 보지 못한다
        assert ap_box_counts(uid(s, KANG), session=s)["counts"]["완료승인"] == 1


def test_79_dashboard_counts_equal_box_counts(db, demo):  # 7.9·01 7.8: `ap_counts`는 함 건수와 같은 값(김도윤 결재대기 0·진행중 1, 조현우 결재대기 1)
    with clock.freeze(D_DAY), db() as s:
        k = ap_counts(uid(s, KIM), session=s)
        assert k == {"pending": 0, "progress_submitted": 1, "done_submitted": 1, "received_unread": 0}
        assert ap_counts(uid(s, JO), session=s)["pending"] == 1
        for emp in TABLE:
            c, b = ap_counts(uid(s, emp), session=s), ap_box_counts(uid(s, emp), session=s)["counts"]
            assert (c["pending"], c["progress_submitted"], c["done_submitted"], c["received_unread"]) == (
                b["결재할문서"], b["진행상신"], b["완료상신"], b["완료수신"])
        # 사원이 아닌 계정(설치 계정)은 모두 0
        assert ap_counts(gwadmin_seq(s), session=s) == {"pending": 0, "progress_submitted": 0, "done_submitted": 0, "received_unread": 0}
        assert ap_box_list(gwadmin_seq(s), "결재할문서", 5, session=s) == []


def test_713_pending_rows_delegate_and_hold(db, demo):  # 7.13: 조현우 결재할 문서 1건(줄 끝 `대결(임수빈)`), 임수빈 자기 칸, 배성훈 `결재보류`
    with clock.freeze(D_DAY), db() as s:
        jo = ap_box_list(uid(s, JO), "결재할문서", 5, session=s)
        assert len(jo) == 1
        r = jo[0]
        assert (r["doc_id"], r["via_delegate"], r["orig_label"], r["approver_label"], r["status_badge"], r["doc_no"]) == (
            demo["C"], True, "임수빈", "임수빈 (대결 조현우)", "결재대기", "미부여")
        assert r["drafter_label"] == "황지민 사원 / 재무팀" and r["form_name"] == "회계전표(연동)" and r["sec_grade"] == "사내"
        lim = ap_box_list(uid(s, LIM), "결재할문서", 5, session=s)[0]
        assert (lim["doc_id"], lim["via_delegate"], lim["orig_label"]) == (demo["C"], False, None)
        bae = ap_box_list(uid(s, BAE), "결재할문서", 5, session=s)[0]
        assert (bae["doc_id"], bae["status_badge"], bae["approver_label"], bae["at"]) == (
            demo["D"], "결재보류", "배성훈 상무", datetime(2027, 1, 14, 17, 5))  # 도착 일시 = 앞 칸이 끝난 때
        assert set(r) >= {"doc_id", "status_badge", "title", "form_name", "doc_no", "approver_label", "drafter_label", "dept_name", "at",
                          "via_delegate", "orig_label", "sec_grade", "erp_mark"}  # 9.2절 열세 칸


def test_713_kim_03_01_and_03_02(db, demo):  # 7.13 03-01 결재 진행 현황 — 김도윤, D / 03-02 진행>상신 목록
    with clock.freeze(D_DAY), db() as s:
        h = ap_home(uid(s, KIM), session=s)
        assert [(c["name"], c["count"]) for c in h["cards"]] == [("결재할 문서", 0), ("진행 (상신)", 1), ("완료 (상신)", 1), ("수신", 0)]
        assert [c["box"] for c in h["cards"]] == ["결재할문서", "진행상신", "완료상신", "완료수신"]
        assert h["pending"] == []
        all_rows = h["progress"]["전체"]
        assert len(all_rows) == 1 and h["progress"]["상신"][0]["doc_id"] == demo["D"] and h["progress"]["승인"] == []
        r = all_rows[0]
        assert (r["status_badge"], r["title"], r["form_name"], r["doc_no"], r["drafter_label"]) == (
            "결재보류", "2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영", "기안서", "미부여", "김도윤 대리 / PM팀")
        assert r["at"] == datetime(2027, 1, 14, 13, 30)
        assert {q["form_name"] for q in h["quick_forms"]} >= {"기안서", "품의서"}  # 오른쪽 위 양식 버튼
        page = ap_box_page(uid(s, KIM), "진행상신", session=s)
        assert page["title"] == "상신 (1개의 글)" and page["sizes"] == [15, 30, 50] and page["size"] == 15
        assert page["items"][0]["approver_label"] == "배성훈 상무"


def test_home_progress_all_merges_without_duplicates_and_absence_badge(db, demo):  # 5.1: `전체`는 세 함의 합(같은 문서는 한 줄), 부재 중이면 배지 글
    with clock.freeze(D_DAY), db() as s:
        h = ap_home(uid(s, LIM), session=s)
        assert h["absence"]["text"] == "부재 중 01-15 ~ 01-19 · 대결 조현우" and h["cards"][0]["count"] == 1
        assert [x["doc_id"] for x in h["pending"]] == [demo["C"]]
        j = ap_home(uid(s, JUNG), session=s)
        assert [x["doc_id"] for x in j["progress"]["전체"]] == [demo["D"]] and j["absence"] is None


def test_52_done_boxes_rows(db, demo):  # 5.2 결재자 열: 완료 = 최종 결재자, 반려 = 반려한 사람, 일시 열 = 완료·반려 일시, 일시 최근 먼저
    with clock.freeze(D_DAY), db() as s:
        rows = ap_box_list(uid(s, BAE), "완료승인", 15, session=s)
        assert [(r["doc_id"], r["approver_label"], r["status_badge"]) for r in rows] == [
            (demo["B2"], "배성훈 상무", "완료"), (demo["A"], "강태호 대표이사", "완료")]
        assert rows[0]["doc_no"].startswith("PPR-2026-") and rows[0]["at"] == datetime(2026, 11, 19, 10, 2)
        r1 = ap_box_list(uid(s, NOH), "완료반려", 15, session=s)[0]
        assert (r1["doc_id"], r1["approver_label"], r1["status_badge"], r1["doc_no"]) == (demo["B1"], "노은정 차장", "반려", None)
        assert [r["doc_id"] for r in ap_box_list(uid(s, KIM), "완료반려", 15, session=s)] == [demo["B1"]]  # 협조한 사람도
        assert [r["doc_id"] for r in ap_box_list(uid(s, LEE), "완료반려", 15, session=s)] == [demo["B1"]]  # 기안자도
        assert ap_box_list(uid(s, BAE), "완료반려", 15, session=s) == []  # 종료 칸의 사람은 아니다


def test_52_erp_mark(db, demo):  # 5.2 ERP 표시: 04 `ex_result_of`의 마지막 회신의 `list_mark`, 완료인데 회신이 없으면 `회신 대기`, 일반·진행 문서는 없음
    with clock.freeze(D_DAY), db() as s:
        a = ap_box_list(uid(s, KIM), "완료상신", 15, session=s)[0]
        assert (a["doc_id"], a["erp_mark"]) == (demo["A"], "회신 대기")  # 04 훅이 등록되지 않은 상태
        hooks.register_ex_hook("ex_result_of", lambda q: [{"kind": "확정성공", "list_mark": "확정성공"}] if q == demo["seq"]["A"] else [])
        assert ap_box_list(uid(s, KIM), "완료상신", 15, session=s)[0]["erp_mark"] == "확정성공"
        assert ap_box_list(uid(s, KIM), "진행상신", 15, session=s)[0]["erp_mark"] is None  # 일반 문서
        assert ap_box_list(uid(s, HWANG), "진행상신", 15, session=s)[0]["erp_mark"] is None  # 진행 중인 연동 문서


def test_52_filters_period_search_paging(db, demo):  # 5.2 거르기: 기간(전체기간·1주·1개월·3개월·직접 입력), 검색(두 글자 이상), n개씩 보기, 양식
    with clock.freeze(D_DAY), db() as s:
        k = uid(s, KIM)
        assert len(ap_box_list(k, "완료상신", 15, period="전체기간", session=s)) == 1
        assert ap_box_list(k, "완료상신", 15, period="3개월", session=s) == []  # A는 2026-03-12에 끝났다
        assert len(ap_box_list(k, "진행상신", 15, period="1주", session=s)) == 1  # D 2027-01-14
        assert len(ap_box_list(k, "완료상신", 15, period="2026-03-01~2026-03-31", session=s)) == 1
        assert ap_box_list(k, "완료상신", 15, period={"from": date(2026, 4, 1), "to": date(2026, 12, 31)}, session=s) == []
        for q, n in (("예산", 1), ("PBG-2026", 1), (demo["A"], 1), ("실행예산", 1), ("김도윤", 1), ("zzzz", 0)):  # 제목·문서번호·ID·양식
            assert len(ap_box_list(k, "완료상신", 15, q=q, session=s)) == n, q
        with pytest.raises(Invalid, match="두 글자"):
            ap_box_list(k, "완료상신", 15, q="예", session=s)
        with pytest.raises(Invalid):
            ap_box_list(k, "없는함", 15, session=s)
        p2 = ap_box_page(uid(s, BAE), "완료승인", page=2, size=1, session=s)
        assert (p2["total"], p2["pages"], [r["doc_id"] for r in p2["items"]]) == (2, 2, [demo["A"]])
        assert len(ap_box_page(uid(s, BAE), "완료승인", page=1, size=1, session=s)["items"]) == 1
        fa = doc_of(s, demo["A"]).form_seq  # 양식 거르기(03-02 선택)
        assert [r["doc_id"] for r in ap_box_page(uid(s, BAE), "완료승인", form_seq=fa, session=s)["items"]] == [demo["A"]]


def test_52_control_grade_title_masked_without_clearance(db, demo):  # 5.1 ④: 통제기술 문서의 제목은 보는 사람에게 자격이 없으면 `***`
    with clock.freeze(D_DAY), db() as s:
        set_grade(s, demo["D"], "통제기술")
        assert ap_box_list(uid(s, KIM), "진행상신", 5, session=s)[0]["title"] == "***"
        assert ap_box_list(uid(s, KIM), "진행상신", 5, session=s)[0]["sec_grade"] == "통제기술"  # 양식·등급은 보인다
        assert ap_box_list(uid(s, BAE), "결재할문서", 5, session=s)[0]["title"].startswith("2호기 Catch-Up")  # 자격이 있다
        assert ap_home(uid(s, KIM), session=s)["progress"]["전체"][0]["title"] == "***"


def test_52_pending_order_oldest_first_and_after_absence_end(db, demo):  # 5.2 결재할 문서: 도착 오래된 것 먼저 / 7.4·7.9: 부재가 끝나거나 취소되면 바로 맞는다(저장하지 않고 계산)
    with clock.freeze(T(2027, 1, 16, 10, 0)), db() as s:
        seq, did = general_doc(s, KIM, title="두 번째")
    with clock.freeze(T(2027, 1, 16, 11, 0)), db() as s:
        act(s, did, "승인", JUNG)
    with clock.freeze(D_DAY), db() as s:
        assert [r["doc_id"] for r in ap_box_list(uid(s, BAE), "결재할문서", 5, session=s)] == [demo["D"], did]
        assert ap_counts(uid(s, JO), session=s)["pending"] == 1
    with clock.freeze(T(2027, 1, 20, 9, 0)), db() as s:  # 부재 끝 → 대결자 쪽에서 빠지고 원 결재자 것은 그대로
        assert ap_counts(uid(s, JO), session=s)["pending"] == 0
        assert ap_counts(uid(s, LIM), session=s)["pending"] == 1
    with clock.freeze(D_DAY), db() as s:  # 부재를 취소하면 바로
        s.query(AlAbsence).update({"status": __import__("gw.core", fromlist=["code"]).code("2510", "취소", session=s)})
        assert ap_counts(uid(s, JO), session=s)["pending"] == 0


def test_52_progress_approve_excludes_current_turn_and_delegate_processed(db, ex):  # 5.2 진행>승인: 내가 처리한 칸(승인·협조, 대결 포함)이 있고 지금 내 결재할 문서가 아닌 것
    with clock.freeze(T(2026, 11, 16, 9, 40)), db() as s:
        r = erp_draft(ex, s, 2, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의", pjt=PJT, pm=KIM, dept="D500")
        did = submit(s, r["doc_seq"], LEE)["doc_id"]
        act(s, did, "협조", KIM)
        assert ap_counts(uid(s, KIM), session=s)["pending"] == 0
        assert [x["doc_id"] for x in ap_box_list(uid(s, KIM), "진행승인", 5, session=s)] == [did]
        assert [x["doc_id"] for x in ap_box_list(uid(s, NOH), "결재할문서", 5, session=s)] == [did]
        assert ap_box_list(uid(s, NOH), "진행승인", 5, session=s) == []


def test_52_delegate_processed_shows_in_both_done_boxes(db, ex):  # 5.2 완료>승인: 대결로 처리한 칸 — 대결자와 원 결재자 둘 다(7.6절과 같은 쪽)
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="전표", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        act(s, did, "승인", JO)
        assert [x["doc_id"] for x in ap_box_list(uid(s, JO), "완료승인", 5, session=s)] == [did]
        assert [x["doc_id"] for x in ap_box_list(uid(s, LIM), "완료승인", 5, session=s)] == [did]
        assert ap_counts(uid(s, JO), session=s)["pending"] == 0 and ap_counts(uid(s, LIM), session=s)["pending"] == 0


def test_52_draft_recall_ref_and_receive_boxes(db, ex):  # 5.2 임시저장(배지 `임시저장`·`만료`, 키는 doc_seq)·회수·진행/완료 참조·열람·완료>수신(미확인 먼저, 건수는 미확인)
    with clock.freeze(D_DAY), db() as s:
        a = gen_draft(s, KIM, title="일반 초안")
        r = erp_draft(ex, s, 9, KIM, "ERP_PJT_BGT", amount="3280000000", title="연동 초안", pjt=PJT, pm=KIM)
        r2 = erp_draft(ex, s, 10, KIM, "ERP_PJT_BGT", amount="3280000000", title="만료 초안", pjt=PJT, pm=KIM)
        ex.states[10] = "만료"
        rows = ap_box_list(uid(s, KIM), "임시저장", 15, session=s)
        by = {x["title"]: x for x in rows}
        assert by["일반 초안"]["doc_id"] == a["doc_seq"] and by["일반 초안"]["is_draft"] and by["일반 초안"]["status_badge"] == "임시저장"
        assert by["연동 초안"]["status_badge"] == "임시저장" and by["만료 초안"]["status_badge"] == "만료"
        assert ap_box_counts(uid(s, KIM), session=s)["counts"]["임시저장"] == 3
        ex.states[10] = "취소"
        assert {x["title"]: x["status_badge"] for x in ap_box_list(uid(s, KIM), "임시저장", 15, session=s)}["만료 초안"] == "만료"
        # 회수
        seq, did = general_doc(s, LEE, title="회수할 문서", viewers=[{"emp_no": HWANG}])
        assert [x["doc_id"] for x in ap_box_list(uid(s, HWANG), "진행참조열람", 5, session=s)] == [did]
        act(s, did, "회수", LEE, "사유")
        assert [x["doc_id"] for x in ap_box_list(uid(s, LEE), "회수", 5, session=s)] == [did]
        assert ap_box_list(uid(s, HWANG), "진행참조열람", 5, session=s) == [] and ap_box_list(uid(s, HWANG), "완료참조열람", 5, session=s) == []
        # 완료 > 수신, 완료 > 참조/열람
        seq2, did2 = general_doc(s, KIM, title="수신 문서", receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        act(s, did2, "승인", JUNG)
        act(s, did2, "승인", BAE)
        seq3, did3 = general_doc(s, KIM, title="수신 문서 2", receivers=[{"kind": "사원", "emp_no": NOH}])
        act(s, did3, "승인", JUNG)
        act(s, did3, "승인", BAE)
        n = uid(s, NOH)
        assert ap_box_counts(n, session=s)["counts"]["완료수신"] == 2 and ap_counts(n, session=s)["received_unread"] == 2
        assert [x["doc_id"] for x in ap_box_list(uid(s, HWANG), "완료참조열람", 5, session=s)] == [did2]
        doc_open(did3, n, "box", session=s)  # 열면 `확인`
        assert ap_counts(n, session=s)["received_unread"] == 1 and ap_box_counts(n, session=s)["counts"]["완료수신"] == 1  # 건수는 미확인
        rows = ap_box_list(n, "완료수신", 5, session=s)
        assert [x["doc_id"] for x in rows] == [did2, did3] and [x["unread"] for x in rows] == [True, False]  # 미확인 먼저


def test_52_rejected_done_reference_box(db, ex):  # 5.2 완료>참조/열람: 완료·반려 문서의 열람자
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, viewers=[{"emp_no": HWANG}])
        act(s, did, "반려", JUNG, "사유")
        assert [x["doc_id"] for x in ap_box_list(uid(s, HWANG), "완료참조열람", 5, session=s)] == [did]
        assert [x["doc_id"] for x in ap_box_list(uid(s, KIM), "완료반려", 5, session=s)] == [did]
        assert [x["doc_id"] for x in ap_box_list(uid(s, JUNG), "완료반려", 5, session=s)] == [did]


def test_52_other_users_folders_not_visible(db, demo):  # 5.10 ④: 남의 묶음으로 거를 수 없다(있는지도 알리지 않는다)
    from gw.modules.ap.folders import folder_save
    with clock.freeze(D_DAY), db() as s:
        f = folder_save(uid(s, KIM), {"name": "내 묶음", "show_progress_yn": True}, session=s)
        with pytest.raises(NotFound):
            ap_box_list(uid(s, LEE), "진행상신", 5, folder_seq=f["folder_seq"], session=s)
        with pytest.raises(Invalid):  # 진행·완료 상신 밖의 함에는 쓸 수 없다
            ap_box_list(uid(s, KIM), "결재할문서", 5, folder_seq=f["folder_seq"], session=s)
