"""시연 seed(`ap/seed/s950_demo_docs.py`)가 만든 D(2026-12-18)의 모습: 개요 10.3절, 01 7.17절, 02 7.13절, 03 7.13절, 04 7.13절.

이 폴더 전용 DB(시연 결재 문서까지)를 읽는다. 시각은 `D_DAY`(2026-12-18 09:00)로 고정해 읽는다.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name

from gw.modules.ap.boxes import BOXES, ap_box_counts, ap_box_list, ap_counts, ap_home
from gw.modules.ap.erp import ap_on_erp_result  # noqa: F401
from gw.modules.ap.models import ApActionLog, ApDoc, ApFolder, ApFolderDoc, ApLine, ApPrintLog, ApViewLog
from gw.modules.ap.relations import ap_doc_map
from gw.modules.ap.view import doc_open
from gw.modules.ex.models import ExDraft, ExEvent, ExLink, ExOpenLog, ExReply
from gw.modules.ex.status import ex_rounds_of, ex_source_of
from gw.modules.ifm.models import IfLog, IfOutbox
from gw.modules.nt.models import NtItem, NtMail
from gw.modules.sy.models import SyAttachFile, SyAttachViewLog, SyExtKeySeq
from tests.ap.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, uid
from tests.conftest import ADMIN_PASSWORD  # noqa: F401
from tests.ifhelp import signed_get

from .conftest import D_DAY

A, B1, B2, C, D = ("GW20260209-000001", "GW20261016-000005", "GW20261018-000007", "GW20261217-000003", "GW20261216-000002")
T = datetime


def doc(s, doc_id: str) -> ApDoc:
    return s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()


def nm(code_value, s) -> str | None:
    return code_name(code_value, session=s) if code_value else None


# ---------------------------------------------------------------- 문서 다섯 (03 7.13절 표)


def test_five_docs_table(demo_db):  # 03 7.13 문서 다섯(+ ERP 완료 문서 21건은 `test_erp_done_docs.py`): ID·양식·제목·등급·금액·상태/배지·문서번호·전결 규정 판·행·보존 기한, 추천 결재선을 고치지 않았다
    want = {
        A: ("실행예산 품의서(연동)", "연동", "실행예산_PM팀_202602090001", "대외비", 3280000000, "완료", None, "PBG-2026-0004", (1, 4), date(2036, 2, 12)),
        B1: ("프로젝트 구매품의서(연동)", "연동", "구매품의_구매팀_PUApproReq202610160002", "대외비", 168300000, "반려", None, None, (1, 2),
             date(2036, 10, 17)),
        B2: ("프로젝트 구매품의서(연동)", "연동", "구매품의_구매팀_PUApproReq202610160002", "대외비", 168300000, "완료", None, "PPR-2026-0031", (1, 2),
             date(2036, 10, 19)),
        C: ("회계전표(연동)", "연동", "회계전표_일반전표_20261215-0012", "사내", 4620000, "진행", "결재대기", None, (1, 5), None),
        D: ("기안서", "일반", "2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영", "사내", None, "진행", "결재보류", None, (1, 6), None),
    }
    with clock.freeze(D_DAY), demo_db() as s:
        for did, (form, kind, title, grade, amount, st, badge, no, reg, retain) in want.items():
            d = doc(s, did)
            got = (d.form_name, nm(d.origin_kind, s), d.title, nm(d.sec_grade, s), None if d.amount is None else int(d.amount),
                   nm(d.status, s), nm(d.badge, s), d.doc_no, d.line_diff_cnt)
            assert got == (form, kind, title, grade, amount, st, badge, no, 0), did
            assert (d.reg_rev, d.reg_row_no) == reg, did  # 전결 규정 1판의 행(02 7.13절)
            assert d.retain_until == retain, did
        # 시연 문서: 다섯(A·B-1·B-2·C·D) + ERP가 결재를 거쳐 확정했다고 가진 나머지 완료 문서 21건(연동 실패 사례 셋은 시험용 seed에 따로 있다)
        assert s.scalar(select(func.count()).select_from(ApDoc)) == 26


def test_numbering_continues_from_the_sample_numbers(demo_db):  # 개요 10.3·01 7.17: 일련 000005·000007은 채번 줄기의 직전 값에서 이어졌고, 다음 번호가 이어진다
    with demo_db() as s:
        stems = {r.stem: r.last_serial for r in s.scalars(select(SyExtKeySeq))}
        assert stems["GW20261016-"] == 5 and stems["GW20261018-"] == 7 and stems["GW20261216-"] == 2 and stems["GW20261217-"] == 3
        assert stems["GW20260209-"] == 1 and stems["PBG-2026-"] == 4
        # ERP 완료 문서 21건이 채운 번호: 문서번호 줄기 끝은 그 줄기에서 나온 가장 큰 일련이다(다음 번호가 이어진다)
        assert stems["PPR-2026-"] == 32 and stems["SLP-2026-"] == 440  # 12월 문서는 11월 번호에 이어진다(시나리오를 한 달 앞당겨 해가 바뀌지 않는다)


def test_line_cells(demo_db):  # 03 7.13 결재선 칸: A 다섯, B-1 배성훈 `종료`, B-2 대표 칸 없음, C `임수빈 (대결 조현우)`, D 보류
    with clock.freeze(D_DAY), demo_db() as s:
        def cells(did):
            d = doc(s, did)
            return [(l.line_no, l.emp_no, nm(l.status, s), l.acted_at) for l in s.scalars(
                select(ApLine).where(ApLine.doc_seq == d.doc_seq).order_by(ApLine.line_no))]

        assert cells(A) == [(0, HWANG_ := "150012", "상신", T(2026, 2, 9, 10, 0, 5)), (1, JUNG, "승인", T(2026, 2, 10, 9, 30)),
                            (2, LIM, "협조", T(2026, 2, 10, 16, 20)), (3, BAE, "승인", T(2026, 2, 11, 11, 0)),
                            (4, KANG, "승인", T(2026, 2, 12, 14, 0))]
        assert HWANG_ == KIM
        assert cells(B1) == [(0, LEE, "상신", T(2026, 10, 16, 9, 40, 12)), (1, KIM, "협조", T(2026, 10, 16, 14, 10, 5)),
                             (2, NOH, "반려", T(2026, 10, 17, 10, 20, 30)), (3, BAE, "종료", None)]
        assert cells(B2) == [(0, LEE, "상신", T(2026, 10, 18, 9, 20, 11)), (1, KIM, "협조", T(2026, 10, 18, 11, 5, 40)),
                             (2, NOH, "승인", T(2026, 10, 18, 15, 40, 2)), (3, BAE, "전결", T(2026, 10, 19, 10, 2, 15))]  # 대표 칸 없음
        assert cells(D) == [(0, KIM, "상신", T(2026, 12, 16, 13, 30)), (1, JUNG, "승인", T(2026, 12, 16, 17, 5)),
                            (2, BAE, "보류", T(2026, 12, 17, 16, 40))]
        assert D and doc(s, D).hold_since == T(2026, 12, 17, 16, 40)
        c = doc(s, C)
        lines = list(s.scalars(select(ApLine).where(ApLine.doc_seq == c.doc_seq).order_by(ApLine.line_no)))
        assert [(l.line_no, l.emp_no, nm(l.status, s)) for l in lines] == [(0, HWANG, "상신"), (1, LIM, "결재대기")]
        assert lines[0].acted_at == T(2026, 12, 17, 14, 20, 8)
        # 의견·보류 의견(개요 10.3절 글자 그대로)
        comments = {(r.doc_seq, r.line_no): r.comment for r in s.scalars(select(ApActionLog)) if r.comment}
        assert comments[(doc(s, B1).doc_seq, 2)] == "견적 비교표가 첨부되지 않음"
        assert comments[(doc(s, D).doc_seq, 2)] == "야간 안전관리 계획을 붙여 주십시오"
        assert comments[(doc(s, A).doc_seq, 2)] == "동의. 예산과목별 금액을 확인하였습니다."


def test_action_log_and_final_reg_rows(demo_db):  # 03 7.13 B-2 처리 이력: 상신·협조·승인·전결(판 1·행 2)·완료·ERP회신. 문서 A는 승인 4번과 완료(전결 없는 구간)
    with clock.freeze(D_DAY), demo_db() as s:
        def log(did):
            d = doc(s, did)
            return [(nm(r.action, s), r.line_no, r.reg_rev, r.reg_row_no, r.acted_at) for r in s.scalars(
                select(ApActionLog).where(ApActionLog.doc_seq == d.doc_seq).order_by(ApActionLog.act_seq))]

        b2 = log(B2)
        assert [x[0] for x in b2] == ["상신", "협조", "승인", "전결", "완료", "ERP회신"]
        assert [(x[2], x[3]) for x in b2 if x[0] == "전결"] == [(1, 2)]  # 전결 규정 1판 행 2
        assert b2[3][4] == T(2026, 10, 19, 10, 2, 15) and b2[5][4] == T(2026, 10, 19, 10, 2, 41)
        assert [x[0] for x in log(A)] == ["상신", "승인", "협조", "승인", "승인", "완료", "ERP회신"]
        assert [x[0] for x in log(B1)] == ["상신", "협조", "반려"]
        assert [x[0] for x in log(D)] == ["상신", "승인", "보류"] and [x[0] for x in log(C)] == ["상신"]


# ---------------------------------------------------------------- 사람별 결재함·대시보드 (03 7.13절, 01 7.17절)

TABLE = {
    # 문서 다섯만 있을 때는 김도윤 완료승인 1·배성훈 2 등이었다. ERP 완료 문서 21건(구매품의 9·회계전표 12)이 완료 칸을 채운다:
    # 김도윤 협조 13(구매품의 9·B-2·프로젝트 전표 3), 임수빈 승인 13(A 협조 + 전표 12), 노은정 10, 배성훈 7, 강태호 2, 이하늘 완료상신 10, 조현우·황지민 완료상신 6
    KIM: (0, 1, 0, 1, 13, 1), JO: (1, 0, 0, 6, 0, 0), LIM: (1, 0, 0, 0, 13, 0), BAE: (1, 0, 0, 0, 7, 0), LEE: (0, 0, 0, 10, 0, 1),
    JUNG: (0, 0, 1, 0, 1, 0), NOH: (0, 0, 0, 0, 10, 1), HWANG: (0, 1, 0, 6, 0, 0), KANG: (0, 0, 0, 0, 2, 0)}
COLS = ("결재할문서", "진행상신", "진행승인", "완료상신", "완료승인", "완료반려")
ZERO = ("임시저장", "회수", "진행참조열람", "완료수신", "완료참조열람")


def test_box_counts_per_person(demo_db):  # 03 7.13 사람별 결재함: 9명 × 11개 함
    with clock.freeze(D_DAY), demo_db() as s:
        for emp, row in TABLE.items():
            c = ap_box_counts(uid(s, emp), session=s)["counts"]
            assert set(c) == set(BOXES), emp
            assert tuple(c[b] for b in COLS) == row, emp
            assert all(c[b] == 0 for b in ZERO), emp


def test_dashboard_counts_and_rows(demo_db):  # 01 7.17 대시보드: 김도윤 결재대기 0·진행중 1, 조현우 결재대기 1(줄 끝 `대결(임수빈)`), 배성훈 `결재보류`
    with clock.freeze(D_DAY), demo_db() as s:
        k = ap_counts(uid(s, KIM), session=s)
        assert (k["pending"], k["progress_submitted"], k["done_submitted"]) == (0, 1, 1)
        assert ap_counts(uid(s, JO), session=s)["pending"] == 1
        h = ap_home(uid(s, KIM), session=s)
        assert h["pending"] == [] and [(x["status_badge"], x["doc_id"], x["form_name"]) for x in h["progress"]["전체"]] == [
            ("결재보류", D, "기안서")]
        r = ap_box_list(uid(s, JO), "결재할문서", 5, session=s)[0]
        assert (r["doc_id"], r["via_delegate"], r["orig_label"], r["approver_label"], r["status_badge"], r["doc_no"]) == (
            C, True, "임수빈", "임수빈 (대결 조현우)", "결재대기", "미부여")
        assert r["title"] == "회계전표_일반전표_20261215-0012" and r["form_name"] == "회계전표(연동)"
        assert r["drafter_label"] == "황지민 사원 / 재무팀" and r["at"] == T(2026, 12, 17, 14, 20, 8)
        b = ap_box_list(uid(s, BAE), "결재할문서", 5, session=s)[0]
        assert (b["doc_id"], b["status_badge"]) == (D, "결재보류")


def test_dashboard_over_http_for_jo(demo_login, demo_db):  # 01-03을 실제 로그인으로: 조현우의 전자결재 위젯에 문서 C
    with clock.freeze(D_DAY):
        c = demo_login(JO)
        r = c.get("/api/v1/gw/dashboard")
        assert r.status_code == 200
        b = r.json()
        assert b["counts"] == {"pending": 1, "progress": 0}
        (item,) = b["widget"]["tabs"][0]["items"]  # 줄 끝 `대결(임수빈)`은 화면이 `via_delegate`로 그린다
        assert (item["doc_id"], item["title"], item["status_badge"], item["via_delegate"]) == (C, "회계전표_일반전표_20261215-0012", "결재대기", True)
        assert b["widget"]["tabs"][1]["items"] == []


def test_personal_folder(demo_db):  # 03 7.13 개인문서함: 김도윤의 묶음 `HRS-260202-001`, 담긴 문서 A(양식 자동)·D(직접)
    with clock.freeze(D_DAY), demo_db() as s:
        f = s.scalars(select(ApFolder).where(ApFolder.owner_user_seq == uid(s, KIM))).one()
        assert f.folder_name == "HRS-260202-001" and f.show_progress_yn and f.show_done_yn
        rows = {doc_id: nm(fd.added_kind, s) for fd, doc_id in s.execute(
            select(ApFolderDoc, ApDoc.doc_id).join(ApDoc, ApDoc.doc_seq == ApFolderDoc.doc_seq).where(ApFolderDoc.folder_seq == f.folder_seq))}
        assert rows == {A: "양식 자동", D: "직접"}


# ---------------------------------------------------------------- 04: 작성 건·이벤트·회신 (04 7.13절)


def test_drafts_and_open_log(demo_db):  # 04 7.13 연동 작성 넷: 번호·받은 일시·유효 시각·처음 연 일시·상신 일시·상태·결재 문서 ID, 주소 열기 기록
    want = [("EX20260209-0001", "PjtBudget", "202602090001", 1, KIM, T(2026, 2, 9, 9, 52, 10), T(2026, 2, 9, 10, 22, 10), T(2026, 2, 9, 10, 0, 5), A),
            ("EX20261016-0001", "ApprovalReqPMS", "PUApproReq202610160002", 1, LEE, T(2026, 10, 16, 9, 31, 8), T(2026, 10, 16, 10, 1, 8),
             T(2026, 10, 16, 9, 40, 12), B1),
            ("EX20261018-0001", "ApprovalReqPMS", "PUApproReq202610160002", 2, LEE, T(2026, 10, 18, 9, 12, 4), T(2026, 10, 18, 9, 42, 4),
             T(2026, 10, 18, 9, 20, 11), B2),
            ("EX20261217-0001", "Slip", "20261215-0012", 1, HWANG, T(2026, 12, 17, 14, 12, 30), T(2026, 12, 17, 14, 42, 30),
             T(2026, 12, 17, 14, 20, 8), C)]
    with demo_db() as s:
        rows = [d for d in s.scalars(select(ExDraft).order_by(ExDraft.draft_seq))
                if s.get(ApDoc, d.doc_seq).doc_id in (A, B1, B2, C)]  # ERP 완료 문서 21건의 작성 건은 `test_erp_done_docs.py`
        got = [(d.draft_no, d.doc_kind_cd, d.erp_doc_no, d.appr_round, d.drafter_emp_no, d.received_at, d.expires_at, d.submitted_at,
                s.get(ApDoc, d.doc_seq).doc_id) for d in rows]
        assert got == want
        assert all(nm(d.status, s) == "상신됨" and d.token_hash is None for d in rows)  # 토큰은 쓰인 뒤 지워졌다
        assert [d.token_used_at for d in rows] == [T(2026, 2, 9, 9, 52, 31), T(2026, 10, 16, 9, 31, 20), T(2026, 10, 18, 9, 13, 1),
                                                   T(2026, 12, 17, 14, 12, 44)]
        opens = [(o.opened_at, nm(o.result, s), o.emp_no) for o in s.scalars(select(ExOpenLog).where(
            ExOpenLog.req_draft_no == "EX20261018-0001").order_by(ExOpenLog.open_seq))]
        assert opens == [(T(2026, 10, 18, 9, 12, 6), "로그인필요", None), (T(2026, 10, 18, 9, 13, 1), "성공", LEE)]
        # 대외비 문서의 본문은 ERP 견본 그대로(합계 행·명세 둘)
        b2 = [d for d in rows if d.draft_no == "EX20261018-0001"][0]
        assert b2.amount == 168300000 and b2.attach_count == 1 and b2.pjt_pm_emp_no == KIM and b2.pjt_no == "HRS-260202-001"


def test_events_links_and_replies(demo_db):  # 04 7.13: B-2 순번 상신 1·협조 2·승인 3·전결 4·완료 5(모두 성공), A 여섯, B-1 셋, C 하나. 회신은 A·B-2에 하나씩
    with demo_db() as s:
        def events(did):
            l = s.scalars(select(ExLink).where(ExLink.doc_id == did)).one()
            return l, [(e.event_serl, nm(e.event_kind, s), e.actor_emp_no, e.line_no, nm(e.send_state, s), e.event_at, e.acked_at) for e in
                       s.scalars(select(ExEvent).where(ExEvent.link_seq == l.link_seq).order_by(ExEvent.event_serl))]

        l, ev = events(B2)
        assert [(x[0], x[1], x[4]) for x in ev] == [(1, "상신", "성공"), (2, "협조", "성공"), (3, "승인", "성공"), (4, "전결", "성공"), (5, "완료", "성공")]
        assert [(x[2], x[3]) for x in ev][:4] == [(LEE, 0), (KIM, 1), (NOH, 2), (BAE, 3)]  # 처리자·칸(완료는 칸 없음)
        assert [x[5] for x in ev][:4] == [T(2026, 10, 18, 9, 20, 11), T(2026, 10, 18, 11, 5, 40), T(2026, 10, 18, 15, 40, 2), T(2026, 10, 19, 10, 2, 15)]
        assert [x[6] for x in ev][:3] == [T(2026, 10, 18, 9, 20, 12), T(2026, 10, 18, 11, 5, 41), T(2026, 10, 18, 15, 40, 3)]
        assert (nm(l.link_state, s), l.doc_no, l.last_event_serl, l.last_ack_serl, l.done_acked_yn, nm(l.notify_state, s)) == (
            "완료", "PPR-2026-0031", 5, 5, True, "성공")
        assert (l.reply_cnt, nm(l.last_reply_kind, s), l.confirmer_name, l.confirmed_at) == (1, "확정성공", "배성훈", date(2026, 10, 19))
        # A
        la, eva = events(A)
        assert [(x[0], x[1], x[4]) for x in eva] == [(1, "상신", "성공"), (2, "승인", "성공"), (3, "협조", "성공"), (4, "승인", "성공"),
                                                      (5, "승인", "성공"), (6, "완료", "성공")]
        assert (nm(la.link_state, s), la.doc_no, la.confirmer_name, la.confirmed_at, nm(la.last_reply_kind, s)) == (
            "완료", "PBG-2026-0004", "강태호", date(2026, 2, 12), "확정성공")
        assert la.last_reply_at == T(2026, 2, 12, 14, 1)
        # B-1 반려: 회신 없음
        lb, evb = events(B1)
        assert [(x[0], x[1], x[4]) for x in evb] == [(1, "상신", "성공"), (2, "협조", "성공"), (3, "반려", "성공")]
        assert (nm(lb.link_state, s), lb.reply_cnt, lb.last_reply_kind, lb.doc_no) == ("반려", 0, None, None)
        # C 진행
        lc, evc = events(C)
        assert [(x[0], x[1], x[4], x[5]) for x in evc] == [(1, "상신", "성공", T(2026, 12, 17, 14, 20, 8))]
        assert (nm(lc.link_state, s), lc.reply_cnt) == ("진행", 0)
        assert s.scalar(select(func.count()).select_from(ExReply)) == 23  # A·B-2 + ERP 완료 문서 21건(회신은 문서마다 하나)
        r = s.scalars(select(ExReply).join(ExLink, ExLink.link_seq == ExReply.link_seq).where(ExLink.doc_id == B2)).one()
        assert (r.reply_serl, nm(r.reply_kind, s), r.confirm_name, r.confirmed_at, r.confirmer_name, r.applied_yn, r.received_at) == (
            1, "확정성공", "구매품의확정", date(2026, 10, 19), "배성훈", True, T(2026, 10, 19, 10, 2, 41))
        # 서로 다른 문서의 대표 연동 정보(ERP 문서·회차)
        assert [(l.doc_kind_cd, l.appr_round) for l in (la, lb, l, lc)] == [("PjtBudget", 1), ("ApprovalReqPMS", 1), ("ApprovalReqPMS", 2), ("Slip", 1)]


def test_result_box_and_notify_state(demo_db):  # 04 9.3: B-2 `ex_result_of` 한 줄(확정성공), 통지 상태 정상·완료 확인, 진행 문서 C도 정상
    from gw.modules.ex.events import ex_notify_state
    from gw.modules.ex.results import ex_result_of

    with clock.freeze(D_DAY), demo_db() as s:
        b2 = doc(s, B2)
        res = ex_result_of(b2.doc_seq, session=s)
        assert len(res) == 1 and res[0]["kind"] == "확정성공"
        # 회신 본문은 ERP가 실제로 보낸 것이다(`confirmed_at`이 일시 `2026-10-19T10:02:41`, `result`에 확정명·확정자·ERP 상태 키가 없어 최상위 값으로 채운다).
        # 04-02 `확정일` 칸은 일시 글을 날짜로 줄여 보인다(`shown_value`).
        assert [(x["label"], x["value"]) for x in res[0]["display"]] == [("확정명", "구매품의확정"), ("확정일", "2026-10-19"), ("확정자", "배성훈"),
                                                                       ("ERP 문서 상태", "결재완료")]
        for did in (A, B1, B2, C):
            st = ex_notify_state(doc(s, did).doc_seq, session=s)
            assert st["state"] == "정상" and st["pending_count"] == 0 and st["failed_count"] == 0, did
        assert ex_notify_state(doc(s, D).doc_seq, session=s) is None  # 일반 문서는 04에 아무것도 남기지 않는다
        assert ex_source_of(doc(s, D).doc_seq, session=s) is None


def test_rounds_link_b1_and_b2(demo_db, demo_login):  # 개요 10.3: B-1·B-2는 같은 ERP 원천의 회차 1·2. 문서연동맵에서도 이어진다(이하늘이 열면 둘 다, 배성훈은 B-1 잠금)
    with clock.freeze(D_DAY), demo_db() as s:
        rounds = ex_rounds_of(doc(s, B2).doc_seq, session=s)
        assert [(r["appr_round"], r["doc_id"], r["status"]) for r in rounds] == [(1, B1, "반려"), (2, B2, "완료")]
        m = ap_doc_map(B2, uid(s, LEE), session=s)
        flat = str(m)
        assert B1 in flat and B2 in flat and "PUApproReq202610160002" in flat
        m2 = ap_doc_map(B2, uid(s, BAE), session=s)  # 배성훈은 B-1을 볼 수 없다: 잠금 상자
        assert B2 in str(m2)


def test_if_gw_05_status_for_both_rounds(demo_login, demo_app):  # 04 7.13 IF-GW-05 응답: B의 회차 1·2(ERP 팝업의 [이전 회차])
    with clock.freeze(D_DAY):
        c = demo_login(JO)  # 로그인하지 않은 클라이언트면 충분하지만 `client`가 이 폴더에 없어 새로 만든다
        from fastapi.testclient import TestClient

        anon = TestClient(demo_app)
        r = signed_get(anon, "/gw/approval-status", {"doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202610160002", "req_emp_no": LEE},
                       request_id=str(uuid.uuid4()))
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["header"]["appr_doc_id"] == B2 and b["header"]["doc_status"] == "완료" and b["header"]["appr_doc_no"] == "PPR-2026-0031"
        assert [(x["appr_round"], x["appr_doc_id"], x["doc_status"], x["last_reply_kind"]) for x in b["rounds"]] == [
            (1, B1, "반려", None), (2, B2, "완료", "확정성공")]
        assert [x["status"] for x in b["lines"]] == ["상신", "협조", "승인", "전결"] and len(b["lines"]) == 4  # 대표 칸 없음
        r1 = signed_get(anon, "/gw/approval-status", {"doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202610160002", "req_emp_no": LEE,
                                                       "appr_round": 1}, request_id=str(uuid.uuid4()))
        assert r1.status_code == 200 and r1.json()["header"]["appr_doc_id"] == B1 and r1.json()["header"]["doc_status"] == "반려"
        assert c is not None


# ---------------------------------------------------------------- 알림·메일·대기열 (01 7.17절)


def test_cards_and_mails(demo_db):  # 01 7.17 알림함 카드: 이하늘·김도윤 `반려`(2026-10-17 10:20), 조현우 `결재요청`(2026-12-17 14:20), 김도윤 `보류`(2026-12-17 16:40)
    with demo_db() as s:
        def cards(emp, title):
            return [(i.created_at, i.card_json) for i in s.scalars(select(NtItem).where(NtItem.recipient_user_seq == uid(s, emp)).order_by(NtItem.item_seq))
                    if f'"title":"{title}"' in i.card_json]

        for emp in (LEE, KIM):
            (at, card), = cards(emp, "(전자결재) 반려")
            assert at == T(2026, 10, 17, 10, 20, 30)
            # 견본(01 7.17절): 반려자 `노은정 차장 (구매팀)`, 반려일 `2026-10-17 10:20`
            assert "견적 비교표가 첨부되지 않음" in card and "노은정 차장 (구매팀)" in card and "2026-10-17 10:20" in card
        jo, = cards(JO, "(전자결재) 결재요청")
        assert jo[0] == T(2026, 12, 17, 14, 20, 8) and "임수빈 부장 (부재 2026-12-15 ~ 12-19)" in jo[1]
        assert "황지민 사원 (재무팀)" in jo[1] and "2026-12-17 14:20" in jo[1]  # 기안자·기안일 견본
        hold, = cards(KIM, "(전자결재) 보류")
        assert hold[0] == T(2026, 12, 17, 16, 40) and "야간 안전관리 계획을 붙여 주십시오" in hold[1] and "배성훈 상무 (사업관리본부)" in hold[1]             and "2026-12-17 16:40" in hold[1]


def test_nothing_left_to_send(demo_db):  # 시연 첫 실행에 옛 이벤트가 ERP로 가지 않고 옛 메일이 나가지 않는다
    from gw.modules.ifm.outbound import dispatch_due

    with clock.freeze(D_DAY), demo_db() as s:
        pending = [nm(st, s) for st in s.scalars(select(IfOutbox.state).where(IfOutbox.state != code_of(s, "1514", "성공")))]
        assert pending == []
        assert s.scalar(select(func.count()).select_from(IfOutbox)) == 96 and all(  # 문서 다섯 15건 + ERP 완료 문서 21건 81건
            r.done_at is not None for r in s.scalars(select(IfOutbox)))
        assert {nm(m.status, s) for m in s.scalars(select(NtMail))} == {"기록만"}
        assert {nm(i.mail_status, s) for i in s.scalars(select(NtItem))} == {"기록만"}  # 대기(보낼 메일) 없음
        assert all(m.sent_at is None for m in s.scalars(select(NtMail)))  # `nt.smtp_enabled` 해제: 실제로 보내지 않았다
    stats = dispatch_due()
    assert stats.picked == 0


def code_of(s, major, name):
    from plant_common.codes import code

    return code(major, name, session=s)


def test_log_attach_and_views(demo_db):  # 01 7.17 연동 기록(B-2: IF-GW-02 받음·첨부·IF-GW-03 다섯·IF-GW-04 받음), 첨부 견본, 03 7.13 열람·인쇄 기록
    with clock.freeze(D_DAY), demo_db() as s:
        logs = [(l.started_at, nm(l.direction, s), nm(l.call_kind, s), l.if_no, l.http_status, nm(l.gw_result, s)) for l in s.scalars(
            select(IfLog).where(IfLog.if_key.like("%PUApproReq202610160002|2%") | (IfLog.if_key == B2) | IfLog.if_key.like("GET /if/v1/erp/files/%견적비교표_대성정밀.pdf"))
            .order_by(IfLog.started_at, IfLog.log_seq))]
        assert [(x[0], x[1], x[2], x[3]) for x in logs] == [
            (T(2026, 10, 18, 9, 12, 4), "받음", "동기", "IF-GW-02"), (T(2026, 10, 18, 9, 12, 31), "보냄", "동기", "IF-GW-02"),
            (T(2026, 10, 18, 9, 20, 11), "보냄", "대기열", "IF-GW-03"), (T(2026, 10, 18, 11, 5, 40), "보냄", "대기열", "IF-GW-03"),
            (T(2026, 10, 18, 15, 40, 2), "보냄", "대기열", "IF-GW-03"), (T(2026, 10, 19, 10, 2, 15), "보냄", "대기열", "IF-GW-03"),
            (T(2026, 10, 19, 10, 2, 16), "보냄", "대기열", "IF-GW-03"), (T(2026, 10, 19, 10, 2, 41), "받음", "대기열", "IF-GW-04")]
        assert all(x[4] == 200 and x[5] == "성공" for x in logs)
        # 첨부: 04의 작성 건 묶음, ERP사본, 대외비, 가져오기 완료. 크기·해시·파일 키는 ERP가 실제로 보낸 참조(erp_drafts.json B-2 본문) 그대로
        from gw.modules.ap.seed.s950_demo_docs import _erp_draft, _quote_pdf

        draft = _erp_draft("ApprovalReqPMS")
        ref, = draft["attachments"]
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.file_name == "견적비교표_대성정밀.pdf")).one()
        assert (nm(f.src_kind, s), nm(f.sec_grade, s), f.fetch_status, f.file_size, f.erp_size) == ("ERP사본", "대외비", "완료", ref["size"], ref["size"])
        assert f.erp_file_ref == ref["url"].rsplit("/", 1)[-1] and f.erp_hash == ref["hash"]
        # 내용은 글자가 있는 견적비교표: 받은 본문으로 다시 만든 바이트가 ERP가 알려 준 크기·해시와 같다
        again = _quote_pdf(draft["body"])
        assert len(again) == ref["size"] and hashlib.sha256(again).hexdigest() == ref["hash"] and b"/UniKS-UCS2-H" in again
        assert f.storage_key and len(f.file_hash) == 64 and f.file_hash == f.erp_hash.lower()
        # 대외비라 노은정·배성훈은 화면 보기만
        v = [(nm(x.result, s), x.user_seq, x.viewed_at) for x in s.scalars(select(SyAttachViewLog).where(SyAttachViewLog.attach_group_seq == f.attach_group_seq))]
        assert sorted(v, key=lambda x: x[2]) == [("화면보기", uid(s, NOH), T(2026, 10, 18, 15, 33)), ("화면보기", uid(s, BAE), T(2026, 10, 19, 9, 57))]
        # 열람 이력(B-2)
        views = [(x.viewed_at, x.viewer_emp_no, nm(x.path, s), nm(x.result, s), nm(x.deny_reason, s)) for x in s.scalars(
            select(ApViewLog).where(ApViewLog.req_key == B2).order_by(ApViewLog.viewed_at))]
        assert views == [(T(2026, 10, 18, 9, 20, 40), LEE, "결재함", "보기", None), (T(2026, 10, 18, 10, 58), KIM, "알림", "보기", None),
                         (T(2026, 10, 18, 15, 31), NOH, "결재함", "보기", None), (T(2026, 10, 19, 9, 55), BAE, "알림", "보기", None),
                         (T(2026, 10, 19, 10, 5), LEE, "알림", "보기", None), (T(2026, 12, 18, 10, 5), "110008", "주소직접", "거부", "관계 없음")]
        p, = s.scalars(select(ApPrintLog))
        assert (p.printed_at, p.emp_no, nm(p.result, s), p.watermark_yn) == (T(2026, 10, 19, 10, 30), LEE, "출력", True)


def test_absence_set_on_01_08_and_started(demo_db):  # 02 7.13 부재: 임수빈이 2026-12-08에 본인 화면에서 설정, 12-15 05:10 `AL.DAILY`가 `진행`
    from gw.modules.al.models import AlAbsence

    with demo_db() as s:
        a, = s.scalars(select(AlAbsence))
        assert (a.emp_no, a.from_date, a.to_date, a.delegate_emp_no, nm(a.set_kind, s), nm(a.status, s)) == (
            LIM, date(2026, 12, 15), date(2026, 12, 19), JO, "본인", "진행")
        assert a.created_at == T(2026, 12, 8, 10, 0)


def test_business_day_story_around_d(demo_db):  # 01 7.17·03 7.13: D(금 12-18)에 C는 결재대기 1영업일이라 리마인더 전, D의 보류도 1영업일이라 오래된 보류 전
    """C 상신·D 보류가 목 12-17이라 D 08:00 `NT.REMIND`는 C를 다시 알리지 않는다(배성훈의 D 결재요청은 보류 칸이라 닫히기만 한다).
    토·일에는 예약 작업이 돌지 않고, 첫 리마인더는 월 12-21("1회째 · 결재대기 2영업일"), D의 `AP-HOLD-AGED`는 3영업일째인 화 12-22다."""
    import json

    from gw.modules.ap.daily import hold_aged_rows
    from gw.modules.nt.models import NtRule
    from gw.modules.nt.services import run_remind

    def at8(d: date):
        return clock.freeze(T(d.year, d.month, d.day, 8, 0))

    with demo_db() as s:
        req = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "AP-REQUEST")).one()
        c_items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == req, NtItem.dedup_key.like(f"DOC:{C}:%"),
                                                      NtItem.remind_round == 0)))
        assert {(i.recipient_user_seq, i.next_remind_on) for i in c_items} == {(uid(s, LIM), date(2026, 12, 21)),
                                                                                (uid(s, JO), date(2026, 12, 21))}
        with at8(date(2026, 12, 18)):
            assert run_remind(s, date(2026, 12, 18)) == {"checked": 1, "reminded": 0, "closed": 1, "limited": 0, "errors": []}
            assert hold_aged_rows(s, date(2026, 12, 18)) == []
        with at8(date(2026, 12, 21)):
            assert run_remind(s, date(2026, 12, 21))["reminded"] == 2
            assert hold_aged_rows(s, date(2026, 12, 21)) == []
        again = s.scalars(select(NtItem).where(NtItem.rule_seq == req, NtItem.dedup_key.like(f"DOC:{C}:%"),
                                               NtItem.remind_round == 1, NtItem.recipient_user_seq == uid(s, JO))).one()
        assert {"label": "다시 알림", "value": "1회째 · 결재대기 2영업일"} in json.loads(again.card_json)["lines"]
        rows = hold_aged_rows(s, date(2026, 12, 22))
        assert [(r[3], r[2]["hold_days"]) for r in rows] == [(f"DOC:{D}:HOLD1", 3)]


def test_clock_is_released_and_other_data_untouched(demo_db):  # 시각 고정이 풀려 있다. 시연 seed가 사람·조직을 늘리지 않았다
    from plant_common import clock as c

    assert c.now().year >= 2026 and c.now() != T(2026, 12, 17, 14, 20, 8)
    assert getattr(c, "_frozen", None) is None
    with demo_db() as s:
        from gw.modules.og.models import OgEmp

        # 사원 23 = 내부 20(인사 담당 백다은 포함) + 외부직원 셋(송지호·구태오·정민규, ERP 실제 동기화와 같다). 작성 건 25 = 다섯 문서의 넷 + ERP 완료 문서 21건
        assert s.scalar(select(func.count()).select_from(OgEmp)) == 23 and s.scalar(select(func.count()).select_from(ExDraft)) == 25


def test_reset_is_one_run_all_clean(tmp_path):  # `reset`은 `run_all` 한 번에 오류 없이 끝난다(seed를 두 번 돌리지 않는다). `--no-demo-docs`는 시연 문서가 없다
    from plant_common.db import Database

    from gw.config import Settings
    from gw.db import Base
    from gw.main import create_app
    from gw.seed import run_all

    for demo, want in ((True, 26), (False, 0)):
        db = Database("sqlite://")
        create_app(Settings(database_url="sqlite://", secret_key="k", enc_key="e", admin_password="Gw!Admin2026", secure_cookie=False,
                            attach_dir=str(tmp_path / f"a{demo}"), mail_log=""), db)
        Base.metadata.create_all(db.engine)
        with db.session() as s:
            done = run_all(s, demo_docs=demo)
            assert (any(n.endswith("s950_demo_docs") for n in done)) is demo
        with db.session() as s:
            assert s.scalar(select(func.count()).select_from(ApDoc)) == want
        assert getattr(clock, "_frozen", None) is None
        db.dispose()
