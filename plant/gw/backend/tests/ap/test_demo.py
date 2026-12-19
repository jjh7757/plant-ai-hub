"""개요 10.3절·03 7.13절 시연 문서 A·B-1·B-2·C·D를 처리 함수로 재현한다(연동 문서는 가짜 `ex_*`)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.ap.erp import ap_on_erp_result
from gw.modules.ap.models import ApRecvMember
from gw.modules.nt.models import NtItem
from tests.al.helpers import absence

from .helpers import *

T = datetime


def test_doc_a_budget_flow(db, ex):  # 7.13 문서 A: 김도윤 상신 → 정민아 승인 → 임수빈 협조 → 배성훈 승인 → 강태호 승인 → 완료
    with clock.freeze(T(2026, 2, 9, 10, 0)):
        with db() as s:
            r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="실행예산_PM팀_202602090001", pjt=PJT, pm=KIM)
            assert r["created"] and r["compose_url"] == f"/approval/compose/{r['doc_seq']}"
            seq = r["doc_seq"]
            res = submit(s, seq, KIM)
            assert res["doc_id"] == "GW20260209-000001" and res["badge"] == "결재대기"
            assert doc_of(s, res["doc_id"]).line_diff_cnt == 0
    did = "GW20260209-000001"
    with clock.freeze(T(2026, 2, 10, 9, 30)):
        with db() as s:
            assert act(s, did, "승인", JUNG, "해당 기안을 승인합니다.")["badge"] == "협조진행중"  # 4.4: 차례가 협조 칸이면 협조진행중
    with clock.freeze(T(2026, 2, 10, 16, 20)):
        with db() as s:
            assert act(s, did, "협조 확인", LIM, "동의.")["badge"] == "결재진행"
    with clock.freeze(T(2026, 2, 11, 11, 0)):
        with db() as s:
            # 배성훈은 전결 단추가 없다: 실행예산은 전결 없는 구간
            import pytest
            from plant_common.errors import Invalid
            with pytest.raises(Invalid, match="전결 없는 구간"):
                act(s, did, "전결", BAE)
        with db() as s:
            assert act(s, did, "승인", BAE)["status"] == "진행"
    with clock.freeze(T(2026, 2, 12, 14, 0)):
        with db() as s:
            r = act(s, did, "승인", KANG, "승인합니다.")
            assert r["status"] == "완료" and r["doc_no"].startswith("PBG-2026-")
        with db() as s:
            d = doc_of(s, did)
            assert (d.final_approver_emp_no, d.final_actor_emp_no, d.retain_until, d.current_line_no) == (KANG, KANG, date(2036, 2, 12), None)
            assert [x[0] for x in logs(s, d.doc_seq)] == ["상신", "승인", "협조", "승인", "승인", "완료"]
            assert events(ex) == ["상신", "승인", "협조", "승인", "승인", "완료"]
            assert ex.emitted[-1][4]["doc_no"] == d.doc_no and ex.emitted[-2][4]["line_no"] == 4
            ap_on_erp_result(d.doc_seq, {"reply_serl": 1, "kind": "확정성공", "slip_no": "예산확정", "replied_at": "2026-02-12 14:01"}, session=s)
            assert logs(s, d.doc_seq)[-1][0] == "ERP회신"


def test_doc_b1_reject_and_b2_final(db, ex):  # 7.13 문서 B-1 반려(배성훈 칸 종료, 번호 없음), B-2 전결(대표 칸 없음, 규정 1판 행 2)
    with clock.freeze(T(2026, 10, 16, 9, 40)):
        with db() as s:
            r = erp_draft(ex, s, 1, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의_구매팀_PU1", pjt=PJT, pm=KIM, dept="D500")
            res = submit(s, r["doc_seq"], LEE)
            b1, seq1 = res["doc_id"], r["doc_seq"]
            assert res["badge"] == "협조진행중"
    with clock.freeze(T(2026, 10, 16, 14, 10)), db() as s:
        act(s, b1, "협조", KIM, "동의")
    with clock.freeze(T(2026, 10, 17, 10, 20)), db() as s:
        out = act(s, b1, "반려", NOH, "견적 비교표가 첨부되지 않음")
        assert out["status"] == "반려" and out["doc_no"] is None
    with db() as s:
        assert line_states(s, seq1) == [(0, "상신"), (1, "협조"), (2, "반려"), (3, "종료")]
        assert doc_of(s, b1).doc_no is None and doc_of(s, b1).retain_until == date(2036, 10, 17)
        assert events(ex)[-1] == "반려"
        assert {i.recipient_user_seq for i in s.scalars(select(NtItem)) if i.card_json.startswith('{"title":"(전자결재) 반려"')} == {
            uid(s, LEE), uid(s, KIM)}
        # 01 7.17절 견본: 머리 줄 `[반려] 이하늘 - …`, 반려자 `노은정 차장 (구매팀)`, 반려일 `2026-10-17 10:20`
        card = next(i.card_json for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, LEE) and '"(전자결재) 반려"' in i.card_json)
        assert "[반려] 이하늘 - 구매품의_구매팀_PU1" in card and "노은정 차장 (구매팀)" in card and "2026-10-17 10:20" in card
    # B-2
    with clock.freeze(T(2026, 10, 18, 9, 20)):
        with db() as s:
            r = erp_draft(ex, s, 2, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의_구매팀_PU1", pjt=PJT, pm=KIM, dept="D500")
            res = submit(s, r["doc_seq"], LEE)
            b2, seq2 = res["doc_id"], r["doc_seq"]
            assert res["diff"] == []
    with clock.freeze(T(2026, 10, 18, 11, 5)), db() as s:
        act(s, b2, "협조", KIM)
    with clock.freeze(T(2026, 10, 18, 15, 40)), db() as s:
        act(s, b2, "승인", NOH)
    with clock.freeze(T(2026, 10, 19, 10, 2)), db() as s:
        out = act(s, b2, "전결", BAE, "전결합니다.")
        assert out["status"] == "완료" and out["doc_no"].startswith("PPR-2026-")
    with db() as s:
        assert [x[0] for x in line_states(s, seq2)] == [0, 1, 2, 3]  # 대표 칸은 추천에서 잘렸다
        lg = logs(s, seq2)
        assert [x[0] for x in lg][-2:] == ["전결", "완료"]
        assert lg[-2][3:] == (1, 2)  # 전결 규정 1판 행 2
        assert events(ex)[-2:] == ["전결", "완료"] and doc_of(s, b2).retain_until == date(2036, 10, 19)
        assert db is not None


def test_doc_c_delegation(db, ex):  # 7.13 문서 C: 임수빈 부재 → 조현우 차례·대결 처리
    with clock.freeze(T(2026, 12, 8, 10, 0)), db() as s:
        a = absence(s, LIM, date(2026, 12, 15), date(2026, 12, 19), JO)
        aseq = a.absence_seq
    with clock.freeze(T(2026, 12, 15, 14, 20)):
        with db() as s:
            r = erp_draft(ex, s, 1, HWANG, "ERP_SLIP", amount="4620000", title="회계전표_일반전표_20261215-0012", grade="사내")
            did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        with db() as s:
            users = {i.recipient_user_seq for i in s.scalars(select(NtItem)) if i.card_json.startswith('{"title":"(전자결재) 결재요청"')}
            assert users == {uid(s, LIM), uid(s, JO)}  # 임수빈과 대결자 조현우 두 사람
        with db() as s:
            assert status(s, did) == ("진행", "결재대기")
            out = act(s, did, "승인", JO, "대결 승인")
            assert out["acting_yn"] is True and out["status"] == "완료"
    with db() as s:
        d = doc_of(s, did)
        ln = lines(s, d.doc_seq)[1]
        assert (ln.emp_no, ln.actor_emp_no, ln.acting_yn, ln.absence_seq) == (LIM, JO, True, aseq)
        assert (d.final_approver_emp_no, d.final_actor_emp_no) == (LIM, JO)
        c = ex.emitted[-1][4]
        assert c["final_approver_emp_no"] == LIM and c["final_actor_emp_no"] == JO
        assert ex.emitted[-2][4]["acting_yn"] and ex.emitted[-2][4]["orig_emp_no"] == LIM


def test_doc_d_hold_then_reprocess(db, ex):  # 7.13 문서 D: 정민아 승인 → 배성훈 보류(배지 결재보류) → 보류한 칸의 재처리
    with clock.freeze(T(2026, 12, 14, 13, 30)):
        with db() as s:
            seq = gen_draft(s, KIM, title="2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영")["doc_seq"]
            did = submit(s, seq, KIM)["doc_id"]
            assert doc_of(s, did).doc_no is None
    with clock.freeze(T(2026, 12, 14, 17, 5)), db() as s:
        act(s, did, "승인", JUNG)
    with clock.freeze(T(2026, 12, 15, 16, 40)):
        with db() as s:
            assert act(s, did, "보류", BAE, "야간 안전관리 계획을 붙여 주십시오")["badge"] == "결재보류"
        with db() as s:
            assert doc_of(s, did).hold_since == T(2026, 12, 15, 16, 40)
            assert events(ex)[-1] == "보류" if ex.emitted else True
    with clock.freeze(T(2026, 12, 18, 9, 0)), db() as s:
        out = act(s, did, "승인", BAE)  # 보류 칸의 재처리: 마지막 칸이라 완료
        assert out["status"] == "완료" and doc_of(s, did).hold_since is None
