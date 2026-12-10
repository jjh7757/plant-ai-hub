"""03 4.5 처리의 전이표(줄마다)와 7.3 막는 조건·반례."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid

from gw.modules.ap.actions import ap_act, ap_recall
from gw.modules.ap.models import ApDoc
from gw.modules.ap.notify import notify_request  # noqa: F401
from gw.modules.nt.models import NtItem

from .helpers import *

T = datetime(2027, 1, 14, 13, 30)


@pytest.fixture()
def d3(db, ex):
    """기안서 김도윤 → 정민아(팀장) → 배성훈(본부장). 상신까지 끝낸 문서 `(doc_id, doc_seq)`."""
    with clock.freeze(T):
        with db() as s:
            seq = gen_draft(s, KIM)["doc_seq"]
            return submit(s, seq, KIM)["doc_id"], seq


def cards(s, title):
    return [(i.recipient_user_seq, i.closed_at is not None) for i in s.scalars(select(NtItem)) if title in i.card_json[:60]]


def test_45_submit_row(db, ex, d3):  # 4.5 상신: 첫 칸 결재대기·나머지 대기, 진행/결재대기, AP-REQUEST, ex_emit 상신
    did, seq = d3
    with db() as s:
        assert line_states(s, seq) == [(0, "상신"), (1, "결재대기"), (2, "대기")]
        d = doc_of(s, did)
        assert d.current_line_no == 1 and status(s, did) == ("진행", "결재대기") and d.doc_no is None
        assert cards(s, "결재요청") == [(uid(s, JUNG), False)]
        assert events(ex) == ["상신"] and logs(s, seq)[0][0] == "상신"


def test_45_approve_middle_row(db, ex, d3):  # 4.5 승인(중간): 칸 승인, 다음 칸 결재대기, 진행/결재진행, 요청 닫기, 다음 칸에 요청
    did, seq = d3
    with clock.freeze(T), db() as s:
        act(s, did, "승인", JUNG)
    with db() as s:
        assert line_states(s, seq) == [(0, "상신"), (1, "승인"), (2, "결재대기")]
        assert status(s, did) == ("진행", "결재진행") and doc_of(s, did).current_line_no == 2
        assert sorted(cards(s, "결재요청"), key=lambda x: x[0]) and (uid(s, JUNG), True) in cards(s, "결재요청")
        assert (uid(s, BAE), False) in cards(s, "결재요청") and events(ex)[-1] == "승인"


def test_45_approve_last_row(db, ex, d3):  # 4.5 승인(마지막): 문서 완료, 문서번호, 승인·완료 두 이벤트, AP-DONE
    did, seq = d3
    with clock.freeze(T), db() as s:
        act(s, did, "승인", JUNG)
    with clock.freeze(T), db() as s:
        act(s, did, "승인", BAE)
    with db() as s:
        d = doc_of(s, did)
        assert status(s, did) == ("완료", None) and d.doc_no.startswith("GDR-2027-") and d.badge is None
        assert events(ex)[-2:] == ["승인", "완료"] and cards(s, "결재완료")


def test_45_final_row(db, ex, d3):  # 4.5 전결: 정민아는 팀장이라 기안서(본부장 전결)에서는 직책 부족 → 배성훈 전결이 뒤 칸 없이 완료
    did, seq = d3
    with clock.freeze(T), db() as s:
        with pytest.raises(Invalid, match="직책 부족"):
            act(s, did, "전결", JUNG)
    with clock.freeze(T), db() as s:
        act(s, did, "승인", JUNG)
        act(s, did, "전결", BAE, "전결합니다.")
        assert logs(s, seq)[-2][0] == "전결" and status(s, did)[0] == "완료"


def test_45_final_skips_later_lines(db, ex):  # 4.5 전결: 뒤 결재·협조 칸이 모두 전결생략(전결 단계 뒤에 대표를 더한 문서)
    with clock.freeze(T):
        with db() as s:
            r = gen_draft(s, KIM, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG},
                                                        {"order": 2, "line_kind": "결재", "emp_no": BAE},
                                                        {"order": 3, "line_kind": "결재", "emp_no": KANG}]})
            did = submit(s, r["doc_seq"], KIM)["doc_id"]
            seq = r["doc_seq"]
        with db() as s:
            act(s, did, "승인", JUNG)
        with db() as s:
            act(s, did, "전결", BAE)
        with db() as s:
            assert line_states(s, seq) == [(0, "상신"), (1, "승인"), (2, "전결"), (3, "전결생략")]
            assert doc_of(s, did).final_approver_emp_no == BAE


def test_45_reject_row(db, ex, d3):  # 4.5 반려: 칸 반려, 뒤 칸 종료, 문서 반려, 요청 닫기, AP-REJECT, ex_emit 반려, 의견 필수
    did, seq = d3
    with clock.freeze(T), db() as s:
        with pytest.raises(Invalid, match="사유"):
            act(s, did, "반려", JUNG, "  ")
    with clock.freeze(T), db() as s:
        act(s, did, "반려", JUNG, "보완 필요")
    with db() as s:
        assert line_states(s, seq) == [(0, "상신"), (1, "반려"), (2, "종료")]
        assert status(s, did) == ("반려", None) and events(ex)[-1] == "반려" and cards(s, "(전자결재) 반려")
        assert (uid(s, JUNG), True) in cards(s, "결재요청")


def test_45_hold_row_and_no_double_hold(db, ex, d3):  # 4.5 보류: 칸 보류, 차례 그대로, 결재보류, 요청은 닫지 않음, AP-HOLD, 다시 보류 못 함
    did, seq = d3
    with clock.freeze(T), db() as s:
        with pytest.raises(Invalid):
            act(s, did, "보류", JUNG)  # 의견 필수
    with clock.freeze(T), db() as s:
        act(s, did, "보류", JUNG, "자료 필요")
    with db() as s:
        assert line_states(s, seq)[1] == (1, "보류") and status(s, did) == ("진행", "결재보류")
        assert (uid(s, JUNG), False) in cards(s, "결재요청") and cards(s, "(전자결재) 보류")
        assert events(ex)[-1] == "보류"
    with clock.freeze(T), db() as s:
        with pytest.raises(Conflict, match="다시 보류"):
            act(s, did, "보류", JUNG, "또")
    with clock.freeze(T), db() as s:
        act(s, did, "반려", JUNG, "끝")  # 보류 뒤 반려도 된다(4.3절)
        assert status(s, did)[0] == "반려"


def test_45_coop_row(db, ex):  # 4.5 협조 확인: 칸 협조, 다음 칸 차례, 협조요청 닫기, 반대 의견은 의견 필수·다음 결재요청에 반대 의견 줄
    with clock.freeze(T):
        with db() as s:
            r = gen_draft(s, KIM, lines={"approvals": [{"order": 1, "line_kind": "협조", "emp_no": LIM},
                                                        {"order": 2, "line_kind": "결재", "emp_no": JUNG},
                                                        {"order": 3, "line_kind": "결재", "emp_no": BAE}]})
            did = submit(s, r["doc_seq"], KIM)["doc_id"]
            seq = r["doc_seq"]
            assert status(s, did) == ("진행", "협조진행중")
        with db() as s:
            with pytest.raises(Invalid, match="반대"):
                act(s, did, "협조 확인", LIM, None, "반대 의견")
            with pytest.raises(Forbidden, match="협조자"):
                act(s, did, "반려", LIM, "x")  # 협조자는 반려·보류·전결 못 한다
            with pytest.raises(Forbidden, match="협조자"):
                act(s, did, "전결", LIM)
        with db() as s:
            act(s, did, "협조 확인", LIM, "예산 초과 우려", "반대 의견")
        with db() as s:
            assert line_states(s, seq)[1:] == [(1, "협조"), (2, "결재대기"), (3, "대기")] and events(ex)[-1] == "협조"
            assert status(s, did) == ("진행", "결재진행")
            req = [i for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, JUNG) and "결재요청" in i.card_json[:40]]
            assert "협조 반대 의견" in req[0].card_json and "1건" in req[0].card_json


def test_45_recall_row_and_after_first_line(db, ex, d3):  # 4.5 회수: 첫 칸 처리 전 기안자만, 사유 필수, 칸 종료, 문서 회수, AP-RECALL. 첫 칸 처리 뒤 회수 불가
    did, seq = d3
    with clock.freeze(T), db() as s:
        with pytest.raises(Forbidden):
            act(s, did, "회수", JUNG, "x")
        with pytest.raises(Invalid, match="사유"):
            act(s, did, "회수", KIM, "")
    with clock.freeze(T), db() as s:
        out = ap_recall(did, uid(s, KIM), "잘못 올림", rv(s, did), session=s)
        assert out["status"] == "회수"
    with db() as s:
        assert line_states(s, seq) == [(0, "상신"), (1, "종료"), (2, "종료")]
        assert status(s, did) == ("회수", None) and events(ex)[-1] == "회수" and cards(s, "(전자결재) 회수")
        assert ex.emitted[-1][4]["recall_reason"] == "잘못 올림" and doc_of(s, did).doc_no is None


def test_73_recall_after_first_line_processed(db, ex, d3):  # 7.3 회수: 첫 칸이 처리(승인·보류)한 뒤에는 막는다
    did, seq = d3
    with clock.freeze(T), db() as s:
        act(s, did, "보류", JUNG, "보류")
    with clock.freeze(T), db() as s:
        with pytest.raises(Conflict, match="회수할 수 없습니다"):
            act(s, did, "회수", KIM, "회수")


def test_73_not_your_turn(db, ex, d3):  # 7.3 누가: 차례가 아닌 사람(뒤 칸 결재자·남)은 처리할 수 없다
    did, seq = d3
    with clock.freeze(T), db() as s:
        for who in (BAE, KANG, KIM):
            with pytest.raises(Forbidden):
                act(s, did, "승인", who)


def test_73_stale_row_ver_409(db, ex, d3):  # 7.3 동시 처리: 낡은 row_ver는 409, 먼저 커밋한 처리만 남는다
    did, seq = d3
    with db() as s:
        old = rv(s, did)
    with clock.freeze(T), db() as s:
        act(s, did, "승인", JUNG)
    with clock.freeze(T), db() as s:
        with pytest.raises(Conflict, match="먼저 처리"):
            act(s, did, "보류", JUNG, "늦음", row_ver=old)
        with pytest.raises(Conflict):
            ap_act(did, "승인", uid(s, JUNG), None, None, None, session=s)  # row_ver 없이는 처리하지 않는다
    with db() as s:
        assert [x[0] for x in logs(s, seq)] == ["상신", "승인"]  # 늦은 처리는 이력도 알림도 없다


def test_73_ended_doc_cannot_be_processed(db, ex, d3):  # 7.3 문서가 진행이 아님
    did, seq = d3
    with clock.freeze(T), db() as s:
        act(s, did, "반려", JUNG, "x")
    with clock.freeze(T), db() as s:
        for a in ("승인", "반려", "보류", "전결"):
            with pytest.raises(Conflict):
                act(s, did, a, JUNG, "x")
        with pytest.raises(Conflict):
            act(s, did, "회수", KIM, "x")


def test_73_final_without_authority(db, ex):  # 7.3 전결: 02 can_final_approve가 거짓이면 이유를 보이며 막는다(품의서 1억 이상은 전결 없음)
    from decimal import Decimal
    with clock.freeze(T):
        with db() as s:
            from gw.modules.al.services import line_suggest
            from gw.modules.ap.drafts import draft_save
            body = {"tpl_cd": "TPL_APPR", "tpl_rev": 1, "parts": [
                {"part_no": 1, "kind": "머리표", "items": [{"key": "exec_date", "value": "2027-02-01"}]},
                {"part_no": 2, "kind": "명세표", "rows": [{"item": "x", "qty": 1, "unit_price": 150000000}]},
                {"part_no": 3, "kind": "자유 본문", "html": "<p>사유</p>"}]}
            sug = line_suggest("GEN_APPR", KIM, None, Decimal(150000000), None, {"sec_grade": "사내"}, None, session=s)
            r = draft_save(uid(s, KIM), {"form_seq": _form(s, "GEN_APPR"), "body": body, "lines": steps_lines(sug)}, session=s)
            did = submit(s, r["doc_seq"], KIM)["doc_id"]
            assert doc_of(s, did).amount == Decimal(150000000)
        with db() as s:
            with pytest.raises(Invalid, match="전결 없는 구간"):
                act(s, did, "전결", JUNG)


def test_73_control_grade_without_clearance(db, ex):  # 7.3·8.3 통제기술: 자격 없는 사람은 처리 못 한다(상신 뒤 자격이 회수된 경우)
    from gw.modules.sy.models import SyGradeClearance
    from gw.modules.og.models import OgEmp
    with clock.freeze(T):
        with db() as s:
            r = gen_draft(s, BAE, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": KANG}]})
            from gw.modules.ap.drafts import draft_save
            draft_save(uid(s, BAE), {"sec_grade": "통제기술"}, r["doc_seq"], session=s)
            did = submit(s, r["doc_seq"], BAE)["doc_id"]
        with db() as s:
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == KANG)).one()
            for c in s.scalars(select(SyGradeClearance).where(SyGradeClearance.emp_seq == e.emp_seq)):
                c.revoked_at = clock.now()
        with db() as s:
            with pytest.raises(Forbidden, match="자격"):
                act(s, did, "승인", KANG)


def _form(s, cd):
    from gw.modules.fm.services import form_get
    return form_get(cd, session=s)["form_seq"]


def test_73_unknown_action_and_missing_doc(db, ex, d3):
    from plant_common.errors import NotFound
    with db() as s:
        with pytest.raises(Invalid):
            act(s, d3[0], "삭제", JUNG)
        with pytest.raises(NotFound):
            act(s, "GW00000000-000000", "승인", JUNG, row_ver=1)


def test_73_ex_emit_failure_rolls_back(db, ex, d3):  # 7.3 8번·9.4: ex_emit이 실패하면 03 트랜잭션이 통째로 되돌려진다
    did, seq = d3
    ex.fail_on = "승인"
    with clock.freeze(T):
        with pytest.raises(RuntimeError):
            with db() as s:
                act(s, did, "승인", JUNG)
    with db() as s:
        assert line_states(s, seq) == [(0, "상신"), (1, "결재대기"), (2, "대기")]
        assert [x[0] for x in logs(s, seq)] == ["상신"] and status(s, did) == ("진행", "결재대기")
        assert cards(s, "결재요청") == [(uid(s, JUNG), False)]
