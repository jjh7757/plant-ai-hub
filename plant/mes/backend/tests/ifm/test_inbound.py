"""받는 쪽 연동 장치 — MES 01 4.7절 [받음] 그림의 갈래, 7.13절 표(받는 순서·서명·받은 순번·보류·경고·응답 본문·본문 기록).

시험용 받는 인터페이스 `IF-MES-T1`(`/if/v1/mes/test-t1`)을 이 파일에서 등록한다. 반영은 `log_change("t1_test", …)`로
`sy_data_change_log`에 한 줄을 남기는 것으로 흉내 낸다(같은 트랜잭션이라 되돌리면 사라진다).
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.audit import log_change
from plant_common.integration.signing import derive_sign_key

from mes.core import IfReject, InboundRequest, hold_inbound, if_endpoint, if_seq_ok, release_hold
from mes.modules.ifm import services as ifs
from mes.modules.ifm.models import IfKeyState, IfLog, IfOutbox
from mes.modules.sy.models import SyDataChangeLog, SyEnv

T1 = "IF-MES-T1"
PATH = "/mes/test-t1"
MISSING: set[str] = set()  # "기준정보가 아직 없는" 품목


@if_endpoint(T1, PATH, key_of=lambda b: b.get("doc_no") if isinstance(b, dict) else None,
             validate=lambda b: None if isinstance(b, dict) and "rows" in b else "rows가 없습니다.")
def receive_t1(req: InboundRequest):
    res = req.result
    body = req.body
    mode = body.get("mode")
    if mode == "reject":
        raise IfReject(409, "result_exists", "취소되지 않은 실적이 있습니다.")
    if mode == "boom":
        raise RuntimeError("버그")
    res.sec_grade = body.get("grade")
    for row in body["rows"]:
        key = f"{body['doc_no']}|{row['serl']}"
        if not if_seq_ok(T1, key, row.get("seq_no")):
            res.skip(key)
            continue
        if mode == "hold_all":
            hold_inbound(f"수동 대기 {body['doc_no']}")
        if row.get("item") in MISSING:
            hold_inbound(f"기준정보 대기 품목 {row['item']}", rows=[row])
            continue
        if row.get("qty", 1) <= 0:
            res.error(key, "invalid_body", "수량이 0 이하입니다.")
            continue
        log_change("t1_test", key, "반영", {"qty": [None, row.get("qty", 1)]})
        res.ok(key)
    if mode == "warn":
        res.warn("외부직원 X250031의 소속업체 C00087 미수신")
    return res


@pytest.fixture(autouse=True)
def _clear_missing():
    MISSING.clear()
    yield
    MISSING.clear()


def _body(doc="D1", rows=None, **kw):
    return {"doc_no": doc, "rows": rows if rows is not None else [{"serl": 1, "seq_no": 1, "qty": 3}], **kw}


def _applied(db) -> int:
    with db() as s:
        return s.scalar(select(func.count()).select_from(SyDataChangeLog).where(SyDataChangeLog.table_name == "t1_test"))


def _last_log(db) -> IfLog:
    with db() as s:
        return s.scalars(select(IfLog).where(IfLog.if_no == T1).order_by(IfLog.log_seq.desc())).first()


def _outbox(db, **where) -> list[IfOutbox]:
    with db() as s:
        q = select(IfOutbox).where(IfOutbox.if_no == T1)
        for k, v in where.items():
            q = q.where(getattr(IfOutbox, k) == v)
        return list(s.scalars(q.order_by(IfOutbox.outbox_seq)))


def _name(db, cd):
    with db():
        return ifs.state_name(cd)


# ---------------------------------------------------------------- 받는 순서·응답 본문 (7.13절)


def test_receive_ok_body_and_log(erp_call, db):  # 01 7.13 응답 본문, 4.7 [받음] 반영 → 200, if_log
    r = erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 1, "qty": 2}, {"serl": 2, "seq_no": 1, "qty": 1}]), allow=[T1])
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "processed": 2, "skipped": 0, "held": 0, "errors": [], "warnings": []}
    assert _applied(db) == 2
    lg = _last_log(db)
    with db():
        assert ifs.state_name(lg.direction) == "받음" and lg.if_key == "D1" and lg.account_id == "erp-to-mes"
        assert ifs.state_name(lg.agent_result) == "성공" and ifs.state_name(lg.mes_result) == "성공"
    assert (lg.processed_count, lg.skipped_count, lg.held_count, lg.error_count) == (2, 0, 0, 0)
    assert lg.http_status == 200 and lg.request_id and json.loads(lg.body)["doc_no"] == "D1"
    with db() as s:  # 받는 처리가 만든 행의 처리자: 연동:계정ID (7.15절 데이터 변경)
        row = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "t1_test")).first()
        assert row.actor_label == "연동:erp-to-mes" and row.actor_kind == "연동"


def test_not_allowed_interface_403(erp_call, db):  # 01 7.13 서명: 허용 인터페이스 밖이면 거절
    r = erp_call(PATH, _body())
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert r.json()["errors"][0]["code"] == "forbidden" and _applied(db) == 0
    with db():
        assert ifs.state_name(_last_log(db).agent_result) == "실패"


def test_bad_signature_and_unknown_account_401(erp_call, db):  # 01 7.13 서명
    erp_call.issue()
    r = erp_call(PATH, _body(), allow=[T1], sign_key=derive_sign_key("wrong-key-1234567890"))
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."
    assert "서명" in _last_log(db).agent_detail  # 사유는 연동 기록에만
    r2 = erp_call(PATH, _body(), allow=[T1], account="no-such-account")
    assert r2.status_code == 401 and r2.json()["message"] == r.json()["message"]
    assert _applied(db) == 0


def test_bad_signature_is_401_even_when_interface_not_allowed(erp_call, db):  # 연동 계약 6절: 서명 전 실패는 모두 같은 401
    erp_call.issue()
    r = erp_call(PATH, _body(), sign_key=derive_sign_key("wrong-key-1234567890"))  # T1을 허용하지 않은 계정 + 틀린 서명
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated" and "IF-MES" not in r.text


def test_oversized_body_is_413(erp_call, db):  # 연동 계약 6절: 본문 상한 1MB
    big = _body(rows=[{"serl": 1, "seq_no": 1, "qty": 1, "memo": "x" * 1_100_000}])
    r = erp_call(PATH, big, allow=[T1])
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large" and _applied(db) == 0
    assert _last_log(db).http_status == 413


def test_time_skew_300(erp_call, db):  # 01 7.13 서명: 시각 차 300초 초과는 거절
    now = clock.epoch_seconds()
    assert erp_call(PATH, _body(doc="S1"), allow=[T1], timestamp=now - 301).status_code == 401
    assert erp_call(PATH, _body(doc="S2"), allow=[T1], timestamp=now - 290).status_code == 200  # 경계(300초)에 10초 여유: 느린 기계에서 요청이 늦게 닿아도 흔들리지 않게


def test_request_id_replay_409(erp_call, db):  # 01 7.13 서명: 같은 (계정, 요청ID)는 거절
    rid = str(uuid.uuid4())
    assert erp_call(PATH, _body(doc="R1"), allow=[T1], request_id=rid).status_code == 200
    r = erp_call(PATH, _body(doc="R2"), allow=[T1], request_id=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"
    assert _applied(db) == 1


def test_invalid_body_422(erp_call, db):  # 01 7.13 받는 순서: 본문 형식 검사
    r = erp_call(PATH, allow=[T1], raw=b"{not json")
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    r = erp_call(PATH, {"doc_no": "X"}, allow=[T1])  # validate가 문구를 돌려줌
    assert r.status_code == 422 and r.json()["errors"][0]["message"] == "rows가 없습니다."


# ---------------------------------------------------------------- 받은 순번 (7.13절)


def test_seq_filter_skips_old(erp_call, db):  # 01 7.13 받은 순번: 이미 처리한 순번 이하는 반영 없이 200
    assert erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 2}]), allow=[T1]).json()["processed"] == 1
    r = erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 1}]), allow=[T1])
    assert r.status_code == 200 and r.json()["skipped"] == 1 and r.json()["processed"] == 0
    assert erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 2}]), allow=[T1]).json()["skipped"] == 1
    assert erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 3}]), allow=[T1]).json()["processed"] == 1
    with db() as s:
        st = s.get(IfKeyState, (T1, "D1|1"))
        assert st.last_recv_seq == 3 and st.last_recv_changed_at is not None
    assert _applied(db) == 2
    assert _last_log(db).skipped_count == 0 and _last_log(db).processed_count == 1


# ---------------------------------------------------------------- 보류 (7.13절, 4.7 [받음] hold_inbound)


def test_hold_some_rows_then_release(erp_call, db):  # 01 7.13 보류: 행 일부만 보류, held, release_hold 뒤 다시 처리
    MISSING.add("HPEV-9")
    rows = [{"serl": 1, "seq_no": 1, "qty": 1}, {"serl": 2, "seq_no": 1, "qty": 2, "item": "HPEV-9"}]
    r = erp_call(PATH, _body(rows=rows), allow=[T1], request_id="11111111-1111-4111-8111-111111111111")
    assert r.status_code == 200 and r.json() == {"result": "ok", "processed": 1, "skipped": 0, "held": 1,
                                                 "errors": [], "warnings": []}
    assert _applied(db) == 1
    [ob] = _outbox(db)
    assert _name(db, ob.state) == "보류" and _name(db, ob.direction) == "받음"
    assert ob.hold_reason == "기준정보 대기 품목 HPEV-9" and ob.held_rows == 1 and ob.if_key == "D1"
    assert ob.request_id == "11111111-1111-4111-8111-111111111111"
    assert ob.method == "POST" and ob.path == "/if/v1/mes/test-t1"
    held_body = json.loads(ob.payload)
    assert held_body["doc_no"] == "D1" and [x["serl"] for x in held_body["rows"]] == [2]  # 보류된 행만
    lg = _last_log(db)
    assert lg.held_count == 1 and "보류 1건" in lg.mes_detail

    # 기준정보가 들어와 보류를 푼다 → 송신 작업이 받는 처리를 다시 부른다(원 요청ID와 함께)
    MISSING.clear()
    with db():
        assert release_hold("기준정보 대기 품목 HPEV-9") == 1
    st = ifs.dispatch_due()
    assert st.success == 1
    [ob] = _outbox(db)
    assert _name(db, ob.state) == "성공" and ob.done_at is not None
    assert _applied(db) == 2  # 보류했던 행(순번 1, 이미 올라간 순번)도 재처리에서는 받는다
    lg = _last_log(db)
    assert lg.agent_detail == "보류 재처리" and lg.request_id == ob.request_id and lg.processed_count == 1


def _hold_one(erp_call, db):
    MISSING.add("HPEV-9")
    rows = [{"serl": 1, "seq_no": 1, "qty": 2, "item": "HPEV-9"}]
    assert erp_call(PATH, _body(rows=rows), allow=[T1]).json()["held"] == 1
    [ob] = _outbox(db)
    assert ob.hold_account == "erp-to-mes"  # 보류할 때 보낸 계정을 적는다
    MISSING.clear()
    with db():
        assert release_hold("기준정보 대기 품목 HPEV-9") == 1


def test_hold_reprocess_actor_is_original_account(erp_call, db):  # 연동 계약 6절 "재처리": 행위자 연동:{계정}(재처리)
    _hold_one(erp_call, db)
    assert ifs.dispatch_due().success == 1
    with db() as s:
        row = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "t1_test")).one()
        assert row.actor_label == "연동:erp-to-mes(재처리)" and row.actor_kind == "연동"
    assert _last_log(db).account_id == "erp-to-mes"


def test_hold_reprocess_fails_after_key_revoked(erp_call, db):  # 키를 폐기한 뒤 보류 건 재처리 → 반영하지 않고 실패
    from plant_common.integration import accounts

    _hold_one(erp_call, db)
    with db() as s:
        accounts.revoke_key(s.scalars(select(ifs.cfg().b("if_account").model)
                                      .where(ifs.cfg().b("if_account").col("account_id") == "erp-to-mes")).one())
    st = ifs.dispatch_due()
    assert st.failed == 1 and st.success == 0 and _applied(db) == 0
    [ob] = _outbox(db)
    assert _name(db, ob.state) == "실패" and "계정 사용 불가" in ob.last_error
    lg = _last_log(db)
    assert lg.agent_detail == "보류 재처리" and _name(db, lg.mes_result) == "실패" and "계정 사용 불가" in lg.mes_detail


def test_signature_covers_path_query_and_method(erp_call, db):  # 연동 계약 6절 "인증" 서명 v2(2026-12-11)
    body = _body(doc="SV")
    assert erp_call(PATH, body, allow=[T1], signed_as=("POST", "/if/v1/mes/other")).status_code == 401  # 경로
    assert erp_call(PATH + "?x=1", body, allow=[T1], signed_as=("POST", "/if/v1" + PATH)).status_code == 401  # 쿼리
    assert erp_call(PATH, body, allow=[T1], signed_as=("PUT", "/if/v1" + PATH)).status_code == 401  # 메서드
    assert _applied(db) == 0
    assert erp_call(PATH, body, allow=[T1]).status_code == 200


def test_hold_whole_request(erp_call, db):  # 01 7.13 보류: rows 없으면 요청 전체, 반영은 되돌아간다
    r = erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 5}, {"serl": 2, "seq_no": 5}], mode="hold_all"), allow=[T1])
    assert r.status_code == 200 and r.json()["held"] == 2 and r.json()["processed"] == 0
    assert _applied(db) == 0
    [ob] = _outbox(db)
    assert ob.hold_reason == "수동 대기 D1" and ob.held_rows == 2 and len(json.loads(ob.payload)["rows"]) == 2
    with db() as s:  # 보류로 되돌아가 순번도 올라가지 않았다
        st = s.get(IfKeyState, (T1, "D1|1"))
        assert st is None or st.last_recv_seq is None


def test_new_receipt_cancels_old_hold(erp_call, db):  # 01 7.13 보류: 같은 키의 새 수신이 오면 옛 보류는 취소
    MISSING.add("M1")
    erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 1, "item": "M1"}]), allow=[T1])
    assert _name(db, _outbox(db)[0].state) == "보류"
    erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 2}]), allow=[T1])
    [ob] = _outbox(db)
    assert _name(db, ob.state) == "취소" and "새 수신" in ob.last_error


def test_resend_received_hold_reprocesses(erp_call, db):  # 4.7 [받음] [재전송](받음 보류) → 대기 → 받는 처리를 다시 부름
    MISSING.add("M3")
    erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 1, "item": "M3"}]), allow=[T1])
    MISSING.clear()
    with db() as s:
        ifs.resend(s.get(IfOutbox, _outbox(db)[0].outbox_seq))
    assert ifs.dispatch_due().success == 1
    assert _name(db, _outbox(db)[0].state) == "성공" and _applied(db) == 1


def test_rehold_on_reprocess_keeps_row(erp_call, db):  # 01 7.13 보류: 풀었는데 아직 없으면 다시 보류
    MISSING.add("M2")
    erp_call(PATH, _body(rows=[{"serl": 1, "seq_no": 1, "item": "M2"}]), allow=[T1])
    with db():
        release_hold("기준정보 대기 품목 M2")
    st = ifs.dispatch_due()
    assert st.held == 1
    [ob] = _outbox(db)
    assert _name(db, ob.state) == "보류" and ob.held_rows == 1


# ---------------------------------------------------------------- 업무 거절·경고 (7.13절, 연동-요청 10번)


def test_all_rows_rejected_422(erp_call, db):  # 요청의 행이 모두 거절이면 422, 같은 모양 result: error
    r = erp_call(PATH, _body(rows=[{"serl": 1, "qty": 0}, {"serl": 2, "qty": -1}]), allow=[T1])
    assert r.status_code == 422
    b = r.json()
    assert b["result"] == "error" and b["processed"] == 0 and len(b["errors"]) == 2
    assert b["errors"][0] == {"key": "D1|1", "code": "invalid_body", "message": "수량이 0 이하입니다."}
    lg = _last_log(db)
    with db():
        assert ifs.state_name(lg.mes_result) == "실패" and lg.error_count == 2 and lg.http_status == 422


def test_some_rows_rejected_partial_200(erp_call, db):  # 일부 거절은 200 partial
    r = erp_call(PATH, _body(rows=[{"serl": 1, "qty": 1}, {"serl": 2, "qty": 0}]), allow=[T1])
    assert r.status_code == 200 and r.json()["result"] == "partial" and r.json()["processed"] == 1
    assert len(r.json()["errors"]) == 1 and _applied(db) == 1
    with db():
        assert ifs.state_name(_last_log(db).mes_result) == "경고"


def test_business_reject_409(erp_call, db):  # 4.7 [받음] 업무 거절 → 받는 처리가 정한 409/422, if_log 실패
    r = erp_call(PATH, _body(mode="reject"), allow=[T1])
    assert r.status_code == 409
    b = r.json()
    assert b["result"] == "error" and b["code"] == "result_exists"
    assert b["errors"] == [{"key": "D1", "code": "result_exists", "message": "취소되지 않은 실적이 있습니다."}]
    with db():
        assert ifs.state_name(_last_log(db).mes_result) == "실패"


def test_warning_200(erp_call, db):  # 01 7.13 경고: 반영 + 경고 → 200, if_log 경고·warn_detail
    r = erp_call(PATH, _body(mode="warn"), allow=[T1])
    assert r.status_code == 200 and r.json()["warnings"] == ["외부직원 X250031의 소속업체 C00087 미수신"]
    lg = _last_log(db)
    with db():
        assert ifs.state_name(lg.mes_result) == "경고" and "C00087" in lg.warn_detail
    assert _applied(db) == 1  # 경고는 반영을 되돌리지 않는다


def test_handler_bug_500(erp_call, db):
    r = erp_call(PATH, _body(mode="boom"), allow=[T1])
    assert r.status_code == 500 and r.json()["result"] == "error"
    assert "RuntimeError" in _last_log(db).mes_detail


# ---------------------------------------------------------------- 본문 기록 (7.13절)


def test_body_log_summary_for_secret_grade(erp_call, db):  # 대외비 이상이면 요약(인터페이스, 키, 항목 수, SHA-256)
    erp_call(PATH, _body(grade="대외비"), allow=[T1])
    lg = _last_log(db)
    assert lg.body_is_summary
    summ = json.loads(lg.body)
    assert summ["if_no"] == T1 and summ["if_key"] == "D1" and summ["items"] == 1 and len(summ["sha256"]) == 64


def test_body_log_mode_full(erp_call, db):  # if.body_log_mode = 전체면 대외비도 본문 전체
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "if.body_log_mode")).one().env_value = "전체"
    erp_call(PATH, _body(grade="대외비", password="secret!"), allow=[T1])
    lg = _last_log(db)
    assert not lg.body_is_summary and json.loads(lg.body)["password"] == "(가림)"  # 비밀번호는 어떤 기록에도 없다


def test_employee_bundle_always_summary(db):  # 사원 묶음은 늘 요약
    ep = ifs.InEndpoint(("IF-MES-01",), "/mes/master/{bundle}", "POST", lambda r: None)
    assert ifs._always_summary(ep, None, "IF-MES-01", {"bundle": "employees"}) is True
    assert ifs._always_summary(ep, None, "IF-MES-01", {"bundle": "items"}) is False
    with db() as s:
        text, summ = ifs.log_body("IF-MES-01", "employees 1", {"bundle": "employees", "rows": [{"emp_no": "1"}]}, None,
                                  always_summary=True, session=s)
    assert summ and json.loads(text)["items"] == 1 and "emp_no" not in text


def test_hold_outside_handler_is_error():
    with pytest.raises(RuntimeError):
        hold_inbound("x", rows=[{}])


def test_seq_column_shared_by_02_and_08(db):  # 7.13 받은 순번: IF-MES-02·08은 작업지시번호마다 한 열
    with db() as s:
        assert if_seq_ok("IF-MES-02", "WO-1", 1) is True
        assert if_seq_ok("IF-MES-08", "WO-1", 1) is False  # 같은 열이라 이미 처리한 순번
        assert if_seq_ok("IF-MES-08", "WO-1", 2) is True
        assert if_seq_ok("IF-MES-02", "WO-1", 2) is False
        assert s.get(IfKeyState, ("IF-MES-08", "WO-1")) is None
        assert if_seq_ok("IF-MES-02", "WO-1", None) is True  # 순번 없는 수신은 거르지 않는다
