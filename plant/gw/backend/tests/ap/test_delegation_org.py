"""03 7.4 대결, 7.5 조직 변동·결재선 변경, 7.12 ERP 자리, 9.2 읽는 처리, 등록·seed."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from gw.core import code_name
from gw.modules.al import hooks as al_hooks
from gw.modules.al.services import absence_save  # noqa: F401
from gw.modules.ap import reads
from gw.modules.ap.delegation import ap_on_absence_change
from gw.modules.ap.erp import ap_close_by_erp, ap_on_erp_result
from gw.modules.ap.models import ApActionLog, ApLine
from gw.modules.ap.org_change import ap_line_change, ap_on_org_change, ap_open_lines_of
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.og.models import OgEmp
from tests.al.helpers import absence

from .helpers import *

D = date
T = datetime(2027, 1, 14, 13, 30)


def titles(s, user_emp, key="결재요청"):
    return [(i.closed_at is not None) for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, user_emp) and key in i.card_json[:40]]


def waiting_doc(db):
    """기안서 김도윤 → 정민아 → 배성훈, 정민아 차례."""
    with clock.freeze(T), db() as s:
        seq = gen_draft(s, KIM)["doc_seq"]
        return submit(s, seq, KIM)["doc_id"], seq


def test_74_start_and_end_of_absence(db, ex):  # 7.4 부재 시작: 차례인 문서마다 대결자에게 결재요청(원 결재자 것은 그대로) / 끝남: 대결자 것 닫고 원 결재자에게 다시, 대결되돌림
    did, seq = waiting_doc(db)
    with clock.freeze(datetime(2027, 1, 15, 5, 10)):
        with db() as s:
            a = absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), LIM)
            av = {"absence_seq": a.absence_seq, "from_date": a.from_date, "to_date": a.to_date, "delegate_emp_no": LIM}
            assert ap_on_absence_change(JUNG, "시작", av, session=s) == {"moved": 1, "notified": 1}
            assert titles(s, LIM) == [False] and titles(s, JUNG) == [False]
    with clock.freeze(datetime(2027, 1, 20, 5, 10)):
        with db() as s:
            a = s.scalars(select(__import__("gw.modules.al.models", fromlist=["AlAbsence"]).AlAbsence)).one()
            a.status = code("2510", "끝남", session=s)
            assert ap_on_absence_change(JUNG, "끝남", av, session=s) == {"moved": 1, "notified": 1}
            assert titles(s, LIM) == [True]  # 대결자 것은 닫음
            assert logs(s, seq)[-1][:2] == ("대결되돌림", "SYSTEM")
            assert reads.ap_delegated_actions(a.absence_seq, session=s) == []


def test_74_delegate_hold_then_owner_finishes(db, ex):  # 7.4: 대결자가 보류한 칸은 보류 그대로, 부재가 끝나면 원 결재자가 이어 처리
    did, seq = waiting_doc(db)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)):
        with db() as s:
            a = absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), LIM)
            aseq = a.absence_seq
        with db() as s:
            out = act(s, did, "보류", LIM, "대결 보류")
            assert out["acting_yn"] and out["badge"] == "결재보류"
        with db() as s:
            assert [x["action"] for x in reads.ap_delegated_actions(aseq, session=s)] == ["보류"]
            assert reads.ap_waiting_steps_of(JUNG, session=s)[0]["doc_id"] == did  # 보류 칸도 원 결재자의 차례
    with clock.freeze(datetime(2027, 1, 21, 9, 0)), db() as s:
        out = act(s, did, "승인", JUNG)
        assert out["acting_yn"] is False and lines(s, seq)[1].actor_emp_no == JUNG


def test_74_delegate_is_drafter_no_delegation(db, ex):  # 7.4 대결자가 기안자: delegate_of가 기안자 본인으로 없음 → 대결 처리 못 함
    did, seq = waiting_doc(db)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)), db() as s:
        absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), KIM)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)), db() as s:
        with pytest.raises(Forbidden):
            act(s, did, "승인", KIM)


def test_74_non_delegate_cannot_act(db, ex):  # 7.3 표: 대결자도 원 결재자도 아닌 사람은 거절
    did, seq = waiting_doc(db)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)), db() as s:
        absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), LIM)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)), db() as s:
        with pytest.raises(Forbidden):
            act(s, did, "승인", JO)


def test_75_org_change_blocked_reason(db, ex):  # 7.5: 퇴직·휴직이면 처리 전 칸에 blocked_reason, 복직이면 휴직 표시를 지움. 기안자 퇴직은 그대로
    did, seq = waiting_doc(db)
    with db() as s:
        assert ap_on_org_change(JUNG, None, {"kind": "휴직"}, session=s) == 1
        assert lines(s, seq)[1].blocked_reason == "결재자 휴직"
        assert ap_on_org_change(JUNG, None, {"kind": "휴직"}, session=s) == 0  # 같은 결과면 아무것도 안 함
        assert ap_on_org_change(BAE, None, {"kind": "퇴직"}, session=s) == 1  # 뒤 칸(대기)에도
        assert lines(s, seq)[2].blocked_reason == "결재자 퇴직"
        assert ap_on_org_change(KIM, None, {"kind": "퇴직"}, session=s) == 0  # 기안자
        assert ap_on_org_change(JUNG, None, {"kind": "복직"}, session=s) == 1 and lines(s, seq)[1].blocked_reason is None
        assert ap_on_org_change(BAE, None, {"kind": "복직"}, session=s) == 0  # 퇴직 표시는 복직으로 안 지운다
        assert {x["doc_id"] for x in ap_open_lines_of(BAE, session=s)} == {did}
        assert ap_open_lines_of(HWANG, session=s) == []


def test_75_listener_registered(db):  # 7.5: @og_listener(퇴직·휴직·복직)로 등록
    from gw.modules.og.services import _LISTENERS
    assert any(fn is ap_on_org_change and ks == frozenset(["퇴직", "휴직", "복직"]) for ks, fn in _LISTENERS)


def _admin(db):
    """임수빈은 결재관리자(APPRADMIN, 2단계 인증). 기능권한 AP.LINE.CHANGE."""
    return None


def test_75_line_change_rules(db, ex):  # 7.5 결재선 변경: 결재관리자만·사유 필수·자기 지정 금지·처리 전 칸만·이력 결재선변경·알림·본문 안 봄
    did, seq = waiting_doc(db)
    with clock.freeze(T), db() as s:
        o = rv(s, did)
        with pytest.raises(Forbidden):  # 일반 사원
            ap_line_change(did, uid(s, KIM), 1, NOH, "x", o, session=s)
        with pytest.raises(Invalid, match="사유"):
            ap_line_change(did, uid(s, LIM), 1, NOH, " ", o, session=s)
        with pytest.raises(Invalid, match="자기 자신"):
            ap_line_change(did, uid(s, LIM), 1, LIM, "x", o, session=s)
        with pytest.raises(Conflict):
            ap_line_change(did, uid(s, LIM), 1, NOH, "x", o + 9, session=s)
        with pytest.raises(Invalid):  # 기안자 본인
            ap_line_change(did, uid(s, LIM), 1, KIM, "x", o, session=s)
        out = ap_line_change(did, uid(s, LIM), 1, NOH, "정민아 장기 휴직", o, session=s)
    with db() as s:
        ln = lines(s, seq)[1]
        assert (ln.emp_no, ln.replaced_from_emp_no, ln.name_snap, ln.blocked_reason) == (NOH, JUNG, "노은정", None)
        assert titles(s, JUNG) == [True] and titles(s, NOH) == [False]  # 앞 사람 요청 닫고 새 사람에게
        assert logs(s, seq)[-1][0] == "결재선변경" and events(ex) == ["상신"]  # ERP에는 보내지 않는다
        assert any("결재선 변경" in i.card_json[:40] for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, YUN))  # 보안감사
        chg = next(i.card_json for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, YUN) and "결재선 변경" in i.card_json[:40])
        assert "정민아 부장 (PM팀) → 노은정 차장 (구매팀)" in chg and "임수빈 부장 (재무팀)" in chg  # 사람 표기 `이름 직급 (부서)`
        assert "body" not in out
    with clock.freeze(T), db() as s:  # 처리한 칸·보류 칸은 못 바꾼다
        act(s, did, "보류", NOH, "보류")
    with clock.freeze(T), db() as s:
        with pytest.raises(Conflict, match="처리 전"):
            ap_line_change(did, uid(s, LIM), 1, JUNG, "x", rv(s, did), session=s)


def test_75_line_change_validate_blocks(db, ex):  # 7.5: line_validate(관리자변경)의 막음(퇴직자를 새 사람으로)
    did, seq = waiting_doc(db)
    with db() as s:
        s.scalars(select(OgEmp).where(OgEmp.emp_no == NOH)).one().work_status = code("2003", "퇴직", session=s)
        s.flush()
        with pytest.raises(Invalid, match="재직 아님"):
            ap_line_change(did, uid(s, LIM), 2, NOH, "x", rv(s, did), session=s)


def test_712_close_by_erp(db, ex):  # 7.3 ERP 거절로 닫기: 회수, 칸 종료, ERP거절(SYSTEM), ex_emit 안 부름, 진행이 아니면 안 바꿈
    did, seq = waiting_doc(db)
    n = len(ex.emitted)
    with clock.freeze(T), db() as s:
        d = doc_of(s, did)
        old = d.row_ver
        assert ap_close_by_erp(d.doc_seq, "만료된 작성 건", session=s) == {"closed": True, "status": "회수"}
        assert line_states(s, seq) == [(0, "상신"), (1, "종료"), (2, "종료")] and d.row_ver == old + 1
        lg = s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == seq).order_by(ApActionLog.act_seq.desc())).first()
        assert (code_name(lg.action, session=s), lg.actor_emp_no, lg.comment) == ("ERP거절", "SYSTEM", "만료된 작성 건")
        assert len(ex.emitted) == n and d.retain_until
        assert ap_close_by_erp(d.doc_seq, "또", session=s) == {"closed": False, "status": "회수"}
        with pytest.raises(Conflict):  # 열려 있던 처리 화면은 다음 처리에서 409
            act(s, did, "승인", JUNG, row_ver=old)


def test_712_erp_result_notifies_and_keeps_status(db, ex):  # 7.12: ERP회신 이력과 AP-ERP-RESULT(기안자·최종 결재자, 실패는 중요도 높음), 문서 상태는 그대로
    with clock.freeze(T):
        with db() as s:
            seq = gen_draft(s, KIM, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": JUNG}, {"order": 2, "line_kind": "결재", "emp_no": BAE}]})["doc_seq"]
            did = submit(s, seq, KIM)["doc_id"]
        with db() as s:
            act(s, did, "승인", JUNG)
        with db() as s:
            act(s, did, "전결", BAE)
        with db() as s:
            ap_on_erp_result(seq, {"reply_serl": 1, "kind": "확정실패", "reason": "계정 없음", "replied_at": "x"}, session=s)
            ap_on_erp_result(seq, {"reply_serl": 2, "kind": "확정성공", "slip_no": "V1", "replied_at": "y"}, session=s)
            assert status(s, did)[0] == "완료"
            res = [i for i in s.scalars(select(NtItem)) if "ERP 처리 결과" in i.card_json[:40]]
            assert {i.recipient_user_seq for i in res} == {uid(s, KIM), uid(s, BAE)} and len(res) == 4
            assert [logs(s, seq)[-2][0], logs(s, seq)[-1][0]] == ["ERP회신", "ERP회신"]


def test_92_reads(db, ex):  # 9.2: doc_get(row_ver 포함·본문 없음)·doc_line_get·doc_view_url·ap_form_doc_counts·ap_doc_brief·ap_remind_check
    did, seq = waiting_doc(db)
    with clock.freeze(T), db() as s:
        g = reads.doc_get(seq, session=s)
        assert g["doc_id"] == did and g["status"] == "진행" and g["badge"] == "결재대기" and "body" not in g and g["row_ver"]
        ls = reads.doc_line_get(seq, session=s)
        assert [x["line_kind"] for x in ls] == ["기안", "결재", "결재"] and ls[1]["status"] == "결재대기" and ls[0]["comment"] == "상신합니다. 재가 바랍니다."
        assert reads.doc_view_url(did, session=s).endswith(f"/approval/docs/{did}?from=erp")
        assert reads.ap_form_doc_counts(g["form_seq"], session=s) == {"open": 1, "total": 1}
        assert reads.ap_doc_brief(did, session=s)["status"] == "진행" and reads.ap_doc_brief("없음", session=s) is None
        assert reads.doc_get(9999, session=s) is None
        item = s.scalars(select(NtItem).where(NtItem.recipient_user_seq == uid(s, JUNG))).first()
        assert reads.ap_remind_check(item) == {"open": True, "days_waiting": 0}
    with clock.freeze(T), db() as s:
        act(s, did, "보류", JUNG, "보류")
    with clock.freeze(datetime(2027, 1, 20, 9, 0)), db() as s:  # 보류 칸은 리마인더가 멈춘다
        item = s.scalars(select(NtItem).where(NtItem.recipient_user_seq == uid(s, JUNG))).first()
        assert reads.ap_remind_check(item)["open"] is False


def test_92_remind_days_waiting(db, ex):  # 7.10 리마인더: days_waiting = arrived_at부터 오늘까지 영업일
    did, seq = waiting_doc(db)
    with clock.freeze(datetime(2027, 1, 19, 9, 0)), db() as s:  # 목요일 도착 → 화요일: 영업일 3
        item = s.scalars(select(NtItem).where(NtItem.recipient_user_seq == uid(s, JUNG))).first()
        assert reads.ap_remind_check(item) == {"open": True, "days_waiting": 3}


def test_92_doc_line_get_masks_control_grade_comments(db, ex):  # 9.2 doc_line_get: 통제기술이면 for_erp일 때 의견을 비운다
    with clock.freeze(T), db() as s:
        r = gen_draft(s, BAE, lines={"approvals": [{"order": 1, "line_kind": "결재", "emp_no": KANG}]})
        from gw.modules.ap.drafts import draft_save
        draft_save(uid(s, BAE), {"sec_grade": "통제기술"}, r["doc_seq"], session=s)
        submit(s, r["doc_seq"], BAE, "비밀 의견")
        assert reads.doc_line_get(r["doc_seq"], True, session=s)[0]["comment"] is None
        assert reads.doc_line_get(r["doc_seq"], False, session=s)[0]["comment"] == "비밀 의견"


def test_registration_and_seed(db, app):  # 3.3 등록: 02 자리 넷, 양식 사용 검사, 알림 규칙 열네 개·리마인더, 환경설정, 화면, 기능
    from gw.modules.fm import services as fm
    assert set(al_hooks.AP_HOOKS) == set(al_hooks.NAMES) and "doc_counts" in fm._USAGE
    with db() as s:
        rules = [r.rule_cd for r in s.scalars(select(NtRule)) if r.rule_cd.startswith("AP-")]
        assert len(rules) == 14
        rem = {r.rule_cd for r in s.scalars(select(NtRule)) if r.remind_yn and r.rule_cd.startswith("AP-")}
        assert rem == {"AP-REQUEST", "AP-COOP-REQUEST"}
        from gw.modules.sy.models import SyCodeMajor, SyEnv, SyFunc, SyProgram
        assert len(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("35%"))).all()) == 14
        assert len(s.scalars(select(SyEnv).where(SyEnv.env_key.like("ap.%"))).all()) == 14
        assert sorted(p.program_id for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("03-%")))) == [f"03-{i:02d}" for i in range(1, 13)]
        assert {f.func_cd for f in s.scalars(select(SyFunc).where(SyFunc.func_cd.like("AP.%")))} == {"AP.LINE.CHANGE", "AP.PROGRESS.EXPORT"}
