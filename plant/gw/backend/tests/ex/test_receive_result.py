"""04 7.7 처리 결과 회신 받기 `ex_receive_result`(IF-GW-04) — 처리 순서 표의 줄마다, 4.6절, 7.13 시험 사례 (3), ERP `sy/appr.py`의 `_reply`·`_run_confirm` 본문."""

from __future__ import annotations

import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from gw.modules.ap.models import ApActionLog, ApDoc
from gw.modules.ex.models import ExReply
from gw.modules.ex.results import ex_result_of
from tests.ifhelp import signed_post

from . import samples as sm
from .flow import alerts, completed, link_of, make_submitted, peer, replies, reply_body

PATH = "/gw/approval-results"
NOW = datetime(2026, 11, 19, 10, 2, 41)


def send(client, body, **kw):
    kw.setdefault("request_id", str(uuid.uuid4()))
    return signed_post(client, PATH, body, **kw)


@pytest.fixture()
def done(post, db, app, demo_client):
    d = completed(post, db, app, demo_client)
    clock.set_frozen(NOW)
    return d


def log_actions(db, doc_seq):
    with db() as s:
        return [(code_name(r.action), r.actor_emp_no) for r in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == doc_seq).order_by(ApActionLog.act_seq))]


# ---------------------------------------------------------------- 1 형식


@pytest.mark.parametrize("patch,why", [
    ({"reply_serl": 0}, "reply_serl 0"), ({"reply_serl": None}, "reply_serl 없음"), ({"reply_kind": "확정중"}, "구분 값"),
    ({"reply_kind": "확정실패", "reason": None}, "실패 사유"), ({"reply_kind": "확정취소", "reason": "x"}, "취소 일시·사용자"),
    ({"confirmer_emp_no": None}, "성공 확정자"), ({"confirmed_at": "어제"}, "확정일 형식"), ({"erp_status": None}, "ERP 상태"),
    ({"appr_round": "둘"}, "회차 형식"), ({"result": "x"}, "result 모양"),
])
def test_771_format_422(client, done, patch, why):  # 7.7 1: 필수 항목, reply_serl ≥ 1, 구분 값, 구분별 필수 → 422 본문형식
    r = send(client, reply_body(done["doc_id"], **patch))
    assert r.status_code == 422 and r.json()["code"] == "본문형식", why


def test_771_slip_success_needs_both_slip_numbers(client, done):  # 7.7 요청 본문 표: Slip 성공은 전표번호·회계전표번호 필수
    r = send(client, reply_body(done["doc_id"], doc_kind_cd="Slip", slip_no="20270115-0012", acct_slip_no=None))
    assert r.status_code == 422 and r.json()["code"] == "본문형식" and "acct_slip_no" in r.json()["message"]


def test_771_body_not_object(client, done):
    assert send(client, ["x"]).status_code == 422


# ---------------------------------------------------------------- 2·3·4


def test_772_unknown_doc_422(client, done):  # 7.7 2: 결재 문서 ID가 없으면 422 없는문서
    r = send(client, reply_body("GW20990101-000001"))
    assert r.status_code == 422 and r.json()["code"] == "없는문서"


def test_773_key_mismatch_422(client, done):  # 7.7 3: 링크의 (문서 종류, ERP 문서 번호, 회차) ≠ 요청 → 422 키다름
    for patch in ({"erp_doc_no": "OTHER"}, {"appr_round": 1}, {"doc_kind_cd": "PjtBudget"}):
        r = send(client, reply_body(done["doc_id"], **patch))
        assert r.status_code == 422 and r.json()["code"] == "키다름", patch


def test_774_not_done_409(post, db, app, demo_client, client):  # 7.7 4: 문서 상태가 완료가 아니면 409 완료아님(ERP가 완료 이벤트 없이 회신할 일은 없다)
    peer(app)
    d = make_submitted(post, db, demo_client)
    r = send(client, reply_body(d["doc_id"]))
    assert r.status_code == 409 and r.json()["code"] == "완료아님"
    assert replies(db, d["doc_id"]) == []


def test_find_by_key_when_no_doc_id(client, done, db):  # ERP `_reply`는 결재 문서 ID가 없으면 키로 보낸다: 문서 종류·ERP 문서 번호·회차로 찾는다
    r = send(client, reply_body(None))
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert replies(db, done["doc_id"]) == [(1, 1, "확정성공", True)]


# ---------------------------------------------------------------- 8·9·11 정상


def test_778_success_saves_reply_link_and_calls_03(client, done, db):  # 7.7 8·9·11 + 7.13 ⑦: 확정성공 → ex_reply, ex_link 요약, 03 처리 이력 ERP회신 + AP-ERP-RESULT(기안자·최종 결재자), 200 본문
    r = send(client, reply_body(done["doc_id"]))
    assert r.status_code == 200
    assert r.json() == {"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []}
    link = link_of(db, done["doc_id"])
    assert (link["reply_cnt"], link["last_reply_serl"], code_name(link["last_reply_kind"]), link["last_reply_at"]) == (1, 1, "확정성공", NOW)
    assert link["confirmed_at"] == date(2026, 11, 19) and link["confirmer_name"] == "배성훈"
    with db() as s:
        rp = s.scalars(select(ExReply)).one()
        assert (rp.erp_status, rp.confirm_name, rp.confirmed_at, rp.confirmer_emp_no, rp.applied_yn, rp.recv_no) == ("결재완료", "구매품의확정", date(2026, 11, 19), "070002", True, 1)
        assert '"confirmer": "배성훈"' in rp.result_json
    assert log_actions(db, done["doc_seq"])[-1] == ("ERP회신", "SYSTEM")
    got = alerts(db, "AP-ERP-RESULT")
    assert {u for u, _, _ in got} == {sm.LEE, "070002"}  # 기안자·최종 결재자
    assert alerts(db, "EX-CONFIRM-FAIL") == [] and alerts(db, "EX-CONFIRM-CANCEL") == []  # 확정성공이라 운영자 알림 없음


def test_778_doc_state_unchanged(client, done, db):  # 4.6절: 문서 상태는 바꾸지 않는다(확정실패여도 확정취소여도 완료)
    send(client, reply_body(done["doc_id"], reply_kind="확정실패", reason="행 002의 거래처가 거래중지 상태입니다", erp_status="결재중",
                            confirm_name=None, confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None))
    with db() as s:
        assert code_name(s.get(ApDoc, done["doc_seq"]).status) == "완료"


def test_778_confirmed_at_accepts_plain_date(client, done, db):  # 7.13 IF-GW-04 견본(날짜 문자열)도 받는다
    assert send(client, reply_body(done["doc_id"], confirmed_at="2026-11-19")).status_code == 200
    assert link_of(db, done["doc_id"])["confirmed_at"] == date(2026, 11, 19)


# ---------------------------------------------------------------- 10 운영자 알림, 확정 실패 → 재실행 성공 (7.13 (3))


FAIL = dict(reply_kind="확정실패", reason="행 002의 거래처 한빛상사가 거래중지 상태입니다", erp_status="결재중", confirm_name=None,
            confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None)


def test_7710_fail_alerts_operators_then_retry_success_closes(client, done, db):  # 7.7 10 + 7.13 (3): 확정실패 → EX-CONFIRM-FAIL(결재관리자·시스템관리자), 재실행 성공(회신 2) → 그 알림 닫기, 문서에는 두 줄
    r1 = send(client, reply_body(done["doc_id"], reply_serl=1, **FAIL))
    assert r1.status_code == 200 and r1.json()["processed"] == 1
    got = alerts(db, "EX-CONFIRM-FAIL")
    key = f"DOC:{done['doc_id']}"
    assert got and {k for _, k, _ in got} == {key} and not any(c for _, _, c in got)
    assert {u for u, _, _ in alerts(db, "AP-ERP-RESULT")} == {sm.LEE, "070002"}
    clock.set_frozen(datetime(2026, 11, 19, 15, 0, 12))
    r2 = send(client, reply_body(done["doc_id"], reply_serl=2, erp_user_name="재무팀 담당"))
    assert r2.status_code == 200 and r2.json()["processed"] == 1
    assert all(c for _, _, c in alerts(db, "EX-CONFIRM-FAIL"))  # 닫힘
    assert replies(db, done["doc_id"]) == [(1, 1, "확정실패", True), (2, 1, "확정성공", True)]
    link = link_of(db, done["doc_id"])
    assert (link["reply_cnt"], code_name(link["last_reply_kind"]), link["last_reply_serl"]) == (2, "확정성공", 2)
    with db() as s:
        res = ex_result_of(done["doc_seq"], session=s)
        assert [(x["reply_serl"], x["kind"]) for x in res] == [(1, "확정실패"), (2, "확정성공")]
        assert res[0]["reason"].startswith("행 002") and res[1]["erp_user_name"] == "재무팀 담당"
    assert [a for a, _ in log_actions(db, done["doc_seq"]) if a == "ERP회신"] == ["ERP회신", "ERP회신"]


def test_7710_cancel_alerts_admin_and_audit_only_display(client, done, db):  # 7.7 10 + 4.6절·G5: 확정취소 → EX-CONFIRM-CANCEL(결재관리자·보안감사), 문서는 완료 그대로
    send(client, reply_body(done["doc_id"], reply_serl=1))
    clock.set_frozen(datetime(2026, 11, 25, 9, 0))
    r = send(client, reply_body(done["doc_id"], reply_serl=2, reply_kind="확정취소", reason="발주 철회", erp_status="상신전", confirm_name=None,
                                confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None, erp_user_name="이하늘",
                                canceled_at="2026-11-25T09:00:00", canceled_by_name="이하늘"))
    assert r.status_code == 200 and r.json()["warnings"] == []
    link = link_of(db, done["doc_id"])
    assert code_name(link["last_reply_kind"]) == "확정취소" and link["canceled_at"] == datetime(2026, 11, 25, 9, 0) and link["canceled_by_name"] == "이하늘"
    got = alerts(db, "EX-CONFIRM-CANCEL")
    assert got and {k for _, k, _ in got} == {f"DOC:{done['doc_id']}"}
    with db() as s:
        assert code_name(s.get(ApDoc, done["doc_seq"]).status) == "완료"
        assert ex_result_of(done["doc_seq"], session=s)[-1]["canceled_by_name"] == "이하늘"


def test_777_cancel_without_success_warns(client, done):  # 7.7 7: 앞에 반영한 확정성공이 없는 확정취소는 반영하되 warnings "확정성공 없이 확정취소"
    r = send(client, reply_body(done["doc_id"], reply_kind="확정취소", reason="x", erp_status="상신전", confirm_name=None, confirmed_at=None,
                                confirmer_emp_no=None, confirmer_name=None, result=None, canceled_at="2026-11-25T09:00:00", canceled_by_name="이하늘"))
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["warnings"] == ["확정성공 없이 확정취소"]


# ---------------------------------------------------------------- 5·6 순서


def test_776_late_smaller_serial_recorded_not_applied(client, done, db):  # 7.7 6: 이미 더 큰 순번을 반영했으면 ex_reply에 applied 0으로 남기고 200 skipped 1, 상태에는 반영 안 함
    assert send(client, reply_body(done["doc_id"], reply_serl=2)).json()["processed"] == 1  # 1이 ERP 대기열에서 대체돼 2부터 온다
    r = send(client, reply_body(done["doc_id"], reply_serl=1, **FAIL))
    assert r.status_code == 200 and r.json()["skipped"] == 1 and r.json()["processed"] == 0
    assert replies(db, done["doc_id"]) == [(1, 1, "확정실패", False), (2, 1, "확정성공", True)]
    assert code_name(link_of(db, done["doc_id"])["last_reply_kind"]) == "확정성공"
    assert alerts(db, "EX-CONFIRM-FAIL") == []  # 늦은 실패는 운영자에게 알리지 않는다
    with db() as s:
        assert [x["reply_serl"] for x in ex_result_of(done["doc_seq"], session=s)] == [2]  # 반영된 것만(04-04 [회신]에서만 둘 다)


def test_775_same_serial_again_recv_no_2(client, done, db):  # 7.7 5: 같은 순번이 다른 요청 ID로 또 오면 recv_no 2로 남기고 반영하지 않는다(ERP 재전송)
    send(client, reply_body(done["doc_id"]))
    r = send(client, reply_body(done["doc_id"]))
    assert r.json()["skipped"] == 1
    assert replies(db, done["doc_id"]) == [(1, 1, "확정성공", True), (1, 2, "확정성공", False)]
    assert link_of(db, done["doc_id"])["reply_cnt"] == 1
    assert len([a for a, _ in log_actions(db, done["doc_seq"]) if a == "ERP회신"]) == 1


def test_gap_serial_is_accepted(client, done, db):  # 7.7 끝 설명: 확정실패 회신이 대체돼 1 없이 2가 들어와도 받는다(순번은 크기만 본다)
    assert send(client, reply_body(done["doc_id"], reply_serl=3)).json()["processed"] == 1
    assert replies(db, done["doc_id"]) == [(3, 1, "확정성공", True)]


def test_same_request_id_replays_response(client, done, db):  # 01 대기열 수신: 같은 요청 ID를 다시 받으면 처리하지 않고 앞의 응답을 돌려준다
    rid = str(uuid.uuid4())
    assert send(client, reply_body(done["doc_id"]), request_id=rid).json()["processed"] == 1
    r = send(client, reply_body(done["doc_id"]), request_id=rid)
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert replies(db, done["doc_id"]) == [(1, 1, "확정성공", True)]


# ---------------------------------------------------------------- ex_result_of 출력 (9.3절)


def test_result_of_output_shape_with_display(client, done, db):  # 9.3절 ex_result_of: 04-02 [처리 결과]에서 03-04에 보임인 필드를 display로, 목록 표시는 list_mark(없으면 None)
    send(client, reply_body(done["doc_id"]))
    with db() as s:
        (r,) = ex_result_of(done["doc_seq"], session=s)
    assert r["reply_serl"] == 1 and r["kind"] == "확정성공" and r["applied"] is True and r["replied_at"] == NOW
    assert (r["erp_status"], r["confirm_name"], r["confirmed_at"], r["confirmer_name"]) == ("결재완료", "구매품의확정", date(2026, 11, 19), "배성훈")
    assert r["display"] == [{"label": "확정명", "value": "구매품의확정"}, {"label": "확정일", "value": "2026-11-19"},
                            {"label": "확정자", "value": "배성훈"}, {"label": "ERP 문서 상태", "value": "결재완료"}]
    assert r["list_mark"] is None
    for k in ("slip_no", "acct_slip_no", "reason", "erp_user_name", "canceled_at", "canceled_by_name"):
        assert k in r


def test_result_of_empty_for_general_and_unreplied(post, db, app, demo_client):  # 9.3절: 회신이 없으면 빈 목록
    peer(app)
    d = make_submitted(post, db, demo_client)
    with db() as s:
        assert ex_result_of(d["doc_seq"], session=s) == [] and ex_result_of(99999, session=s) == []


def test_shown_value_일시는_날짜로_줄인다():
    from gw.modules.ex.mapping import shown_value
    assert shown_value({"role": "확정일", "type": "글"}, "2026-11-19T10:02:41") == "2026-11-19"
    assert shown_value({"role": "없음", "type": "날짜"}, "2026-11-19 10:02") == "2026-11-19"
    assert shown_value({"role": "확정명", "type": "글"}, "2026-11-19T10:02:41") == "2026-11-19T10:02:41"
    assert shown_value({"role": "확정일", "type": "날짜"}, "2026-11-19") == "2026-11-19"
