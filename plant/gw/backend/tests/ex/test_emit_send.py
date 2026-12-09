"""04 7.6 결재 상태 통지 `ex_emit`과 ERP 응답 처리 `ex_on_send_result`(표의 줄마다), 4.5절, 개요 G1·G9·G11.

가짜 ERP(`peer_erp`)가 IF-GW-03을 받는다. 본문 키는 ERP `sy/appr.py`의 `receive_event`가 읽는 이름으로 견준다.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

import httpx

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from gw.modules.ap.models import ApActionLog, ApDoc
from gw.modules.ex.events import ex_emit, ex_notify_state
from gw.modules.ex.models import ExDocMap, ExDraft, ExEvent, ExLink
from gw.modules.ifm.models import IfOutbox
from gw.modules.ifm.outbound import cancel_item, dispatch_due, resend_item
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyUser
from tests.ap.helpers import gen_draft, submit as ap_submit_gen

from . import samples as sm
from .flow import T0, act, events, link_of, make_submitted, outbox, peer as peer_erp

# ERP `receive_event`가 읽는 키(상신·처리·완료 공통)
ERP_KEYS = {"appr_doc_id", "doc_kind_cd", "erp_doc_no", "appr_round", "event_serl", "event_kind", "event_at", "actor_emp_no", "actor_name",
            "comment", "comment_withheld", "line_no", "line_kind", "acting_yn", "orig_emp_no", "orig_name", "drafter_emp_no", "appr_doc_no",
            "final_approver_emp_no", "final_actor_emp_no", "draft_dept_cd"}  # draft_dept_cd는 7.6절이 더한 값(ERP는 읽지 않는다)
BAE = "070002"


def erp_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []})


def alerts(db, rule_cd):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
        return [(u, k) for u, k in s.execute(select(SyUser.user_id, NtItem.dedup_key).join(SyUser, SyUser.user_seq == NtItem.recipient_user_seq)
                                            .where(NtItem.rule_seq == rule.rule_seq).order_by(NtItem.item_seq)).all()]


def acts(db, doc_seq):
    with db() as s:
        return [code_name(r.action) for r in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == doc_seq).order_by(ApActionLog.act_seq))]


# ---------------------------------------------------------------- 1·8 연동 문서만, 상신


def test_761_general_doc_does_nothing(db, app):  # 7.6 1단계: 일반 문서(작성 건 없음)는 아무것도 쌓지 않는다
    peer_erp(app)
    clock.set_frozen(T0)
    with db() as s:
        r = gen_draft(s, sm.LEE)
        ap_submit_gen(s, r["doc_seq"], sm.LEE)
    with db() as s:
        assert s.scalars(select(ExLink)).all() == [] and s.scalars(select(ExEvent)).all() == []
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03")).all() == []


def test_763_submit_creates_link_closes_draft_and_sends_first(post, db, app, demo_client):  # 7.6 3·6·7·8단계: 상신 → ex_link, 작성 건 상신됨, 순번 1, 커밋 뒤 바로 한 번 보냄(4.5절)
    sent = peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    assert len(sent) == 1 and sent[0].url.path == "/if/v1/gw/approval-events"  # if_dispatch_soon
    link = link_of(db, d["doc_id"])
    assert code_name(link["link_state"]) == "진행" and link["doc_seq"] == d["doc_seq"] and link["last_event_serl"] == 1
    assert link["last_ack_serl"] == 1 and code_name(link["notify_state"]) == "성공" and link["notify_wait_since"] is None
    assert (link["doc_kind_cd"], link["erp_doc_no"], link["appr_round"], link["drafter_emp_no"]) == ("ApprovalReqPMS", "PUApproReq202611160002", 2, sm.LEE)
    assert link["submitted_at"] == datetime(2026, 11, 18, 9, 20, 11) and code_name(link["sec_grade"]) == "대외비"
    with db() as s:
        dr = s.get(ExDraft, d["draft_seq"])
        assert code_name(dr.status) == "상신됨" and dr.doc_seq == d["doc_seq"] and dr.token_hash is None
    assert events(db, d["doc_id"]) == [(1, "상신", "성공")]


def test_body_keys_match_erp_receive_event_submit(post, db, app, demo_client):  # 7.6 본문 표 + 7.13 ⑥: 상신 본문은 ERP receive_event가 읽는 이름 그대로
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    p = outbox(db, d["doc_id"])[0]["payload"]
    assert p == {"appr_doc_id": d["doc_id"], "appr_doc_no": None, "doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002",
                 "appr_round": 2, "event_kind": "상신", "event_serl": 1, "actor_emp_no": sm.LEE, "actor_name": "이하늘",
                 "event_at": "2026-11-18T09:20:11+09:00", "comment": "상신합니다. 재가 바랍니다.", "comment_withheld": False,
                 "line_no": 0, "line_kind": "기안", "drafter_emp_no": sm.LEE, "draft_dept_cd": "D500"}
    assert set(p) <= ERP_KEYS


# ---------------------------------------------------------------- 4·5·6 순번과 본문


def full_flow(post, db, app, demo_client, handler=erp_ok):
    peer_erp(app, handler)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의. 견적 비교표 확인했습니다.", at=datetime(2026, 11, 18, 11, 5, 40))
    act(db, d["doc_id"], sm.NOH, "승인", "해당 기안을 승인합니다.", at=datetime(2026, 11, 18, 15, 40, 2))
    act(db, d["doc_id"], BAE, "전결", "전결합니다.", at=datetime(2026, 11, 19, 10, 2, 15))
    return d


def test_final_approve_emits_action_then_done_in_order(post, db, app, demo_client):  # 4.5절 끝·7.6 7단계: 전결 다음 완료가 연달아 순번 4·5, 완료는 doc_no·final_* (G11)
    d = full_flow(post, db, app, demo_client)
    assert events(db, d["doc_id"]) == [(1, "상신", "성공"), (2, "협조", "대기"), (3, "승인", "대기"), (4, "전결", "대기"), (5, "완료", "대기")]
    ob = outbox(db, d["doc_id"])
    p4, p5 = ob[3]["payload"], ob[4]["payload"]
    assert p4["event_kind"] == "전결" and p4["line_no"] == 3 and p4["line_kind"] == "결재" and p4["acting_yn"] is False and p4["orig_emp_no"] is None
    assert p4["comment"] == "전결합니다." and p4["comment_withheld"] is False and p4["actor_emp_no"] == BAE and p4["actor_name"] == "배성훈"
    assert p5["event_kind"] == "완료" and p5["appr_doc_no"].startswith("PPR-2026-") and p5["final_approver_emp_no"] == BAE and p5["final_actor_emp_no"] == BAE
    assert p5["comment"] is None and p5["comment_withheld"] is False and "line_no" not in p5 and set(p5) <= ERP_KEYS
    assert [o["seq"] for o in ob] == [1, 2, 3, 4, 5]
    link = link_of(db, d["doc_id"])
    assert code_name(link["link_state"]) == "완료" and link["doc_no"] == p5["appr_doc_no"] and link["ended_at"] == datetime(2026, 11, 19, 10, 2, 15)
    assert link["last_event_serl"] == 5


def test_coop_not_sent_when_mapping_off_and_no_serial_gap(post, db, app, demo_client):  # 7.6 4단계·6.4: 매핑의 협조 이벤트가 `보내지 않음`이면 행도 순번도 없다(ERP 순번이 비지 않게)
    with db() as s:
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one().send_coop_yn = False
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    act(db, d["doc_id"], sm.NOH, "승인", "승인")
    assert events(db, d["doc_id"]) == [(1, "상신", "성공"), (2, "승인", "대기")]
    assert "협조" in acts(db, d["doc_seq"])  # 03 처리 이력에는 있다


def test_comment_mode_not_sent_withholds_comment(post, db, app, demo_client):  # 7.6 5단계: 매핑 의견이 `보내지 않음`이면 빈 값과 comment_withheld 참(상신 의견도)
    with db() as s:
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one().comment_mode = code("4510", "보내지 않음", session=s)
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    ob = outbox(db, d["doc_id"])
    assert (ob[0]["payload"]["comment"], ob[0]["payload"]["comment_withheld"]) == (None, True)
    assert (ob[1]["payload"]["comment"], ob[1]["payload"]["comment_withheld"]) == (None, True)
    with db() as s:
        assert [e.comment_sent_yn for e in s.scalars(select(ExEvent).order_by(ExEvent.event_serl))] == [False, False]


def test_controlled_grade_withholds_comment(post, db, app, demo_client):  # 7.6 5단계·표 아래 설명: 통제기술 문서는 의견을 보내지 않는다(ERP 쪽 열람 자격을 알 수 없다)
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    with db() as s:  # 상신 뒤 등급이 통제기술인 문서로 본다(03이 읽는 등급)
        s.get(ApDoc, d["doc_seq"]).sec_grade = code("1508", "통제기술", session=s)
    # 협조 김도윤은 통제기술 처리 자격(03 _grade_gate)이 시연 seed에 없을 수 있어 ex_emit을 03이 부르는 모양 그대로 직접 부른다
    with db() as s:
        ex_emit(d["doc_seq"], "협조", sm.KIM, "내부 의견", {"line_no": 1, "line_kind": "협조", "acting_yn": False, "orig_emp_no": None,
                                                         "acted_at": datetime(2026, 11, 18, 11, 5, 40), "doc_id": d["doc_id"]}, session=s)
    p = outbox(db, d["doc_id"])[1]["payload"]
    assert p["comment"] is None and p["comment_withheld"] is True


def test_acting_event_carries_original_approver(post, db, app, demo_client):  # 7.6 본문 `대결`(개요 G1·G11): acting_yn 참이면 원 결재자(orig_emp_no·orig_name)
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    with db() as s:  # 03이 대결자 처리에서 넘기는 ctx(`_emit`)와 같은 모양
        ex_emit(d["doc_seq"], "승인", "140019", "대신 승인", {"line_no": 2, "line_kind": "결재", "acting_yn": True, "orig_emp_no": sm.NOH,
                                                         "orig_name": "노은정", "acted_at": datetime(2026, 11, 18, 15, 40, 2),
                                                         "doc_id": d["doc_id"]}, session=s)
    p = outbox(db, d["doc_id"])[1]["payload"]
    assert (p["actor_emp_no"], p["acting_yn"], p["orig_emp_no"], p["orig_name"]) == ("140019", True, sm.NOH, "노은정")
    with db() as s:
        e = s.scalars(select(ExEvent).where(ExEvent.event_serl == 2)).one()
        assert e.acting_yn and e.orig_emp_no == sm.NOH and e.actor_emp_no == "140019"


def test_final_done_by_delegate_carries_both_final_approvers(post, db, app, demo_client):  # 개요 G11: 완료는 원 결재자와 실제 처리자(대결자) 둘 다
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    with db() as s:
        ex_emit(d["doc_seq"], "완료", "140019", None, {"line_no": 3, "line_kind": "결재", "acting_yn": True, "orig_emp_no": BAE, "acted_at": T0,
                                                    "doc_id": d["doc_id"], "doc_no": "PPR-2026-0099", "final_approver_emp_no": BAE,
                                                    "final_actor_emp_no": "140019"}, session=s)
    p = outbox(db, d["doc_id"])[1]["payload"]
    assert (p["final_approver_emp_no"], p["final_actor_emp_no"], p["actor_emp_no"], p["appr_doc_no"]) == (BAE, "140019", "140019", "PPR-2026-0099")


def test_reject_event_closes_link(post, db, app, demo_client):  # 7.6 7단계·4.8절: 반려 이벤트, link_state 반려·끝난 일시
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    act(db, d["doc_id"], sm.NOH, "반려", "견적 비교표가 첨부되지 않음", at=datetime(2026, 11, 17, 10, 20, 30))
    assert [e[1] for e in events(db, d["doc_id"])] == ["상신", "협조", "반려"]
    link = link_of(db, d["doc_id"])
    assert code_name(link["link_state"]) == "반려" and link["ended_at"] == datetime(2026, 11, 17, 10, 20, 30)
    p = outbox(db, d["doc_id"])[2]["payload"]
    assert p["event_kind"] == "반려" and p["comment"] == "견적 비교표가 첨부되지 않음" and p["line_no"] == 2


def test_recall_event_carries_reason(post, db, app, demo_client):  # 7.6 본문 표: 회수는 회수 사유가 comment. link_state 회수
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.LEE, "회수", "금액을 고쳐 다시 올립니다.")
    assert events(db, d["doc_id"])[-1][1] == "회수"
    p = outbox(db, d["doc_id"])[-1]["payload"]
    assert p["event_kind"] == "회수" and p["comment"] == "금액을 고쳐 다시 올립니다." and p["line_no"] == 0 and p["line_kind"] == "기안"
    assert code_name(link_of(db, d["doc_id"])["link_state"]) == "회수"


def test_hold_event_then_approve_after_hold(post, db, app, demo_client):  # 4.8절: 보류 이벤트, 보류 해제라는 이벤트는 없다(다음 승인이 간다)
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    act(db, d["doc_id"], sm.NOH, "보류", "자료 보완 요청")
    act(db, d["doc_id"], sm.NOH, "승인", "확인했습니다")
    assert [e[1] for e in events(db, d["doc_id"])] == ["상신", "협조", "보류", "승인"]
    assert code_name(link_of(db, d["doc_id"])["link_state"]) == "진행"


def test_762_unknown_event_raises_for_linked_doc(post, db, app, demo_client):  # 7.6 2단계: 알리지 않는 이벤트(결재선변경 등)는 예외(03의 잘못)
    peer_erp(app, erp_ok)
    d = make_submitted(post, db, demo_client)
    with pytest.raises(Invalid):
        with db() as s:
            ex_emit(d["doc_seq"], "결재선변경", sm.LEE, None, {"acted_at": T0, "doc_id": d["doc_id"]}, session=s)
    with db() as s:  # 일반 문서에는 1단계가 먼저라 같은 이벤트도 아무 일 없다
        r = gen_draft(s, sm.LEE)
        ap_submit_gen(s, r["doc_seq"], sm.LEE)
        ex_emit(r["doc_seq"], "결재선변경", sm.LEE, None, {}, session=s)


def test_763_recheck_at_submit_blocks_expired_draft(post, db, app, demo_client):  # 7.6 3단계: 상신 직전 ex_draft_check를 다시 본다. 막히면 예외(03 트랜잭션이 되돌려진다)
    peer_erp(app, erp_ok)
    clock.set_frozen(T0)
    r = post(sm.pur_pms())
    no = r.json()["draft_no"]
    from .conftest import token_of
    assert demo_client(sm.LEE).post(f"/api/v1/gw/ex/compose/{no}/open", json={"token": token_of(r.json())}).status_code == 200
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
        late = d.expires_at  # 마감(유효 시각 − 2분) 지남
        with pytest.raises(Conflict, match="만료"):
            ex_emit(d.doc_seq, "상신", sm.LEE, "상신", {"line_no": 0, "line_kind": "기안", "acted_at": late, "doc_id": "GW20261118-000099",
                                                     "drafter_emp_no": sm.LEE, "draft_dept_cd": "D500", "submitted_at": late}, session=s)


# ---------------------------------------------------------------- ex_on_send_result


def test_send_200_marks_success_and_acks(post, db, app, demo_client):  # 7.6 표 200(processed 1): ex_event 성공·acked_at, last_ack_serl·last_notified_at, 완료면 done_acked_yn 1
    d = full_flow(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 10, 3))
    dispatch_due()
    assert [e[2] for e in events(db, d["doc_id"])] == ["성공"] * 5
    link = link_of(db, d["doc_id"])
    assert link["last_ack_serl"] == 5 and link["done_acked_yn"] is True and link["last_notified_at"] == datetime(2026, 11, 19, 10, 3)
    assert code_name(link["notify_state"]) == "성공" and link["notify_wait_since"] is None
    with db() as s:
        e = s.scalars(select(ExEvent).where(ExEvent.event_serl == 5)).one()
        assert e.acked_at == datetime(2026, 11, 19, 10, 3) and e.http_status == 200 and not e.erp_skipped_yn
        assert ex_notify_state(d["doc_seq"], session=s) == {"state": "정상", "pending_count": 0, "oldest_wait_at": None, "last_error": None,
                                                           "done_acked": True, "reject_reason": None, "warn": False, "failed_count": 0}


def test_send_200_skipped_marks_erp_skipped(post, db, app, demo_client):  # 7.6 표 200(skipped 1): 위와 같고 erp_skipped_yn 1(ERP가 이미 받은 순번을 무시)
    def skipped(req):
        return httpx.Response(200, json={"result": "ok", "processed": 0, "skipped": 1, "held": 0, "errors": [], "warnings": []})

    peer_erp(app, skipped)
    d = make_submitted(post, db, demo_client)
    with db() as s:
        e = s.scalars(select(ExEvent)).one()
        assert code_name(e.send_state) == "성공" and e.erp_skipped_yn is True


def test_send_other_4xx_marks_failed_and_later_events_wait(post, db, app, demo_client):  # 7.6 표 그 밖의 4xx + 순서: 앞 순번이 실패하면 뒤 순번은 보내지 않고 기다린다(01 7.13절)
    calls = []

    def erp(req):
        calls.append(req)
        return httpx.Response(422, json={"result": "error", "code": "invalid", "message": "알 수 없는 이벤트입니다"})

    peer_erp(app, erp)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    clock.set_frozen(datetime(2026, 11, 18, 11, 10))
    dispatch_due()
    assert len(calls) == 1  # 1번이 실패했으니 2번은 보내지 않았다
    assert events(db, d["doc_id"]) == [(1, "상신", "실패"), (2, "협조", "대기")]
    link = link_of(db, d["doc_id"])
    assert code_name(link["notify_state"]) == "실패"
    with db() as s:
        ns = ex_notify_state(d["doc_seq"], session=s)
        assert ns["state"] == "실패" and ns["pending_count"] == 1 and "422" in ns["last_error"] and ns["failed_count"] == 1


def test_send_5xx_keeps_waiting_with_last_error(post, db, app, demo_client):  # 7.6 표 5xx·시간 초과: ex_event는 대기 그대로(마지막 오류만). 10분 넘으면 warn
    peer_erp(app, lambda req: httpx.Response(503, json={"result": "error", "message": "점검 중"}))
    d = make_submitted(post, db, demo_client)
    assert events(db, d["doc_id"]) == [(1, "상신", "대기")]
    with db() as s:
        e = s.scalars(select(ExEvent)).one()
        assert e.http_status == 503 and "점검 중" in e.last_error and e.acked_at is None
        ns = ex_notify_state(d["doc_seq"], session=s)
        assert ns["state"] == "대기" and ns["pending_count"] == 1 and ns["warn"] is False and ns["oldest_wait_at"] == datetime(2026, 11, 18, 9, 20, 11)
    clock.set_frozen(datetime(2026, 11, 18, 9, 31))  # ex.notify_warn_min(10분) 넘음
    with db() as s:
        assert ex_notify_state(d["doc_seq"], session=s)["warn"] is True
        assert code_name(s.scalars(select(ExLink)).one().notify_state) == "대기"


def test_send_resend_after_failure_clears_failed(post, db, app, demo_client):  # 7.6 표 재발송 → 성공: 200과 같고 실패 표시가 사라진다
    mode = {"status": 422}

    def erp(req):
        return httpx.Response(mode["status"], json={"result": "ok", "processed": 1} if mode["status"] == 200 else {"result": "error", "message": "x"})

    peer_erp(app, erp)
    d = make_submitted(post, db, demo_client)
    assert code_name(link_of(db, d["doc_id"])["notify_state"]) == "실패"
    mode["status"] = 200
    with db() as s:
        resend_item(s, s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03")).one())
    clock.set_frozen(datetime(2026, 11, 18, 9, 22))
    dispatch_due()
    assert events(db, d["doc_id"]) == [(1, "상신", "성공")] and code_name(link_of(db, d["doc_id"])["notify_state"]) == "성공"


def test_send_person_cancel_marks_cancelled_and_cancels_later(post, db, app, demo_client):  # 7.6 표 사람이 취소: ex_event 취소(뒤 순번도), notify_state를 취소로 둔다(03이 "ERP 통지 취소됨")
    peer_erp(app, lambda req: httpx.Response(422, json={"result": "error", "message": "x"}))
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    with db() as s:
        cancel_item(s, s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03", IfOutbox.seq_no == 1)).one())
    assert events(db, d["doc_id"]) == [(1, "상신", "취소"), (2, "협조", "취소")]
    with db() as s:
        assert ex_notify_state(d["doc_seq"], session=s)["state"] == "취소"


# ---------------------------------------------------------------- 409 상신 거절 (G9)


def test_send_409_submit_closes_doc_cancels_rest_and_alerts(post, db, app, demo_client):  # 7.6 409 처리 1~5(G9): link ERP거절·사유, 03 ap_close_by_erp(회수·ERP거절), 뒤 순번 취소, EX-SUBMIT-REJECTED
    mode = {"status": 503}

    def erp(req):
        if mode["status"] == 409:
            return httpx.Response(409, json={"result": "error", "code": "conflict", "message": "만료"})
        return httpx.Response(503, json={"result": "error", "message": "점검"})

    peer_erp(app, erp)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의", at=datetime(2026, 11, 18, 11, 5, 40))  # 상신이 아직 가지 못한 사이 일어난 협조
    mode["status"] = 409
    clock.set_frozen(datetime(2026, 11, 18, 11, 30))
    dispatch_due()
    assert events(db, d["doc_id"]) == [(1, "상신", "거절"), (2, "협조", "취소")]
    link = link_of(db, d["doc_id"])
    assert code_name(link["link_state"]) == "ERP거절" and link["reject_reason"] == "만료" and link["ended_at"] == datetime(2026, 11, 18, 11, 30)
    assert code_name(link["notify_state"]) == "거절"
    with db() as s:
        doc = s.get(ApDoc, d["doc_seq"])
        assert code_name(doc.status) == "회수" and "ERP거절" in acts(db, d["doc_seq"])
        assert [(o.seq_no, code_name(o.state)) for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03").order_by(IfOutbox.seq_no))] == [(1, "실패"), (2, "취소")]
        assert code_name(s.get(ExDraft, d["draft_seq"]).status) == "상신됨"  # 작성 건은 상신됨 그대로(4)
        ns = ex_notify_state(d["doc_seq"], session=s)
        assert ns["state"] == "거절" and ns["reject_reason"] == "만료"
    got = alerts(db, "EX-SUBMIT-REJECTED")
    users = {u for u, _ in got}
    assert sm.LEE in users and sm.KIM in users  # 기안자, 이미 칸을 처리한 사람
    assert {k for _, k in got} == {f"DOC:{d['doc_id']}"}
    assert any(u == "110008" or u == "120015" or u == "090011" for u in users)  # 결재관리자 쪽(시연 결재관리자)


def test_send_409_for_non_submit_event_is_plain_failure(post, db, app, demo_client):  # 7.6 표 그 밖의 4xx: 상신이 아닌 이벤트의 409는 문서를 닫지 않고 실패로 둔다
    mode = {"n": 0}

    def erp(req):
        mode["n"] += 1
        if mode["n"] == 1:
            return httpx.Response(200, json={"result": "ok", "processed": 1})
        return httpx.Response(409, json={"result": "error", "code": "conflict", "message": "다른 회차 결재중"})

    peer_erp(app, erp)
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의")
    clock.set_frozen(datetime(2026, 11, 18, 11, 10))
    dispatch_due()
    assert events(db, d["doc_id"]) == [(1, "상신", "성공"), (2, "협조", "실패")]
    with db() as s:
        assert code_name(s.get(ApDoc, d["doc_seq"]).status) == "진행" and alerts(db, "EX-SUBMIT-REJECTED") == []
        assert code_name(s.scalars(select(ExLink)).one().link_state) == "진행"
