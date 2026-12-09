"""01-31 작업처리결과모니터링, 01-32 연동대기열조회, 01-33 연동내역조회 (MES 01 5.31~5.33절, 8.1·8.2절 권한)."""

from __future__ import annotations

import json

import httpx
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.core import InboundRequest, if_endpoint, if_enqueue
from mes.modules.ifm import services as ifs
from mes.modules.ifm.models import IfOutbox
from mes.modules.sy.job_services import run_task_now
from mes.modules.sy.models import SyDataChangeLog

P31, P32, P33 = "/api/v1/mes/if/01-31", "/api/v1/mes/if/01-32", "/api/v1/mes/if/01-33"
TODAY = {"run_from": None, "run_to": None}


@if_endpoint("IF-MES-T4", "/mes/test-t4", key_of=lambda b: b.get("k"))
def _t4(req: InboundRequest):
    if req.body.get("warn"):
        req.result.warn("업무경고 문구")
    req.result.ok()


def _today(admin) -> str:
    from plant_common import clock

    return clock.today().isoformat()


def _setup_traffic(db, erp_mock, erp_call):
    """보낸 건(성공 1, 4xx 실패 1)과 받은 호출(경고 1)을 만든다."""
    erp_mock(lambda r: httpx.Response(422, json={"code": "invalid_body", "message": "틀림"})
             if b"BAD" in r.content else httpx.Response(200, json={"result": "ok", "processed": 1, "warnings": []}))
    with db():
        ok = if_enqueue("IF-MES-03", "WR-OK", {"k": "OK"}, sec_grade="대외비")
        bad = if_enqueue("IF-MES-03", "WR-BAD", {"k": "BAD"})
    run_seq = run_task_now("IF.OUTBOX.DISPATCH")
    r = erp_call("/mes/test-t4", {"k": "K4", "warn": True}, allow=["IF-MES-T4"])
    assert r.status_code == 200
    return ok, bad, run_seq


# ---------------------------------------------------------------- 01-31


def test_01_31_rows_badge_and_jump(admin, db, erp_mock, erp_call):  # 5.31 행의 출처·Agent/MES·건수 배지·Jump
    ok, bad, run_seq = _setup_traffic(db, erp_mock, erp_call)
    d = _today(admin)
    r = admin.post(f"{P31}/query", json={"cond": {"run_from": d, "run_to": d}})
    assert r.status_code == 200, r.text
    rows = r.json()["sheets"]["sheet1"]["rows"]
    run = next(x for x in rows if x["row_kind"] == "run" and x["run_seq"] == run_seq)
    assert run["task_name"] == "IF.OUTBOX.DISPATCH" and run["job_kind_nm"] == "간격"
    assert run["agent_result_nm"] == "실패" and run["processed_count"] == 2 and run["error_count"] == 1
    recv = next(x for x in rows if x["row_kind"] == "log" and x["task_name"] == "IF-MES-T4")
    assert recv["job_kind_nm"] == "수신" and recv["mes_result_nm"] == "경고" and recv["warn_count"] == 1
    badge = r.json()["sheets"]["badge"]["rows"][0]
    assert badge["전체"] == len(rows) and badge["실패"] >= 1 and badge["경고"] >= 1
    only = admin.post(f"{P31}/query", json={"cond": {"run_from": d, "run_to": d, "only_error": True}}).json()
    assert all("실패" in (x["agent_result_nm"], x["mes_result_nm"]) for x in only["sheets"]["sheet1"]["rows"])
    j = admin.post(f"{P31}/jump/to_log", json={"rows": [run]}).json()
    assert j["program_id"] == "01-33" and j["cond"]["job_run_seq"] == run_seq
    q = admin.post(f"{P33}/query", json={"cond": j["cond"]}).json()["sheets"]["sheet1"]["rows"]
    assert {x["if_key"] for x in q} == {"WR-OK", "WR-BAD"}
    j = admin.post(f"{P31}/jump/to_outbox", json={"rows": [recv]}).json()
    assert j["program_id"] == "01-32" and j["cond"]["if_no"] == "IF-MES-T4"
    assert admin.post(f"{P31}/query", json={"cond": {}}).status_code == 422  # 처리일자★


def test_01_31_permissions(make_user, login_as):  # 8.1 [MES] 연동관리: SYSADMIN RW, PRODCTL r, AUDIT r, VIEWER —
    make_user("t31a", ["AUDIT"])
    make_user("t31v", ["VIEWER"])
    assert login_as("t31a").get(f"{P31}/def").status_code == 200
    assert login_as("t31v").get(f"{P31}/def").status_code == 403


# ---------------------------------------------------------------- 01-32


def test_01_32_query_badge_and_actions(admin, db, erp_mock, erp_call):  # 5.32 재전송·보류·취소, 연동재처리 기록
    ok, bad, _ = _setup_traffic(db, erp_mock, erp_call)
    d = _today(admin)
    r = admin.post(f"{P32}/query", json={"cond": {"created_from": d, "created_to": d, "if_no": "IF-MES-03"}})
    assert r.status_code == 200, r.text
    rows = {x["if_key"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}
    assert rows["WR-BAD"]["state_nm"] == "실패" and rows["WR-OK"]["state_nm"] == "성공"
    assert rows["WR-OK"]["seq_no"] == 1 and rows["WR-OK"]["direction_nm"] == "보냄"
    badge = r.json()["sheets"]["badge"]["rows"][0]
    assert badge["성공"] == 1 and badge["실패"] == 1 and badge["대기"] == 0
    # [재전송] 실패 → 대기, 시도횟수 0
    r = admin.post(f"{P32}/actions/resend", json={"rows": [{"outbox_seq": bad}]})
    assert r.status_code == 200, r.text
    with db() as s:
        o = s.get(IfOutbox, bad)
        assert code_name(o.state) == "대기" and o.try_count == 0
    # [보류] 대기 → 보류(수동), [취소] 보류 → 취소
    assert admin.post(f"{P32}/actions/hold", json={"rows": [{"outbox_seq": bad}]}).status_code == 200
    with db() as s:
        assert s.get(IfOutbox, bad).hold_reason == "수동"
    assert admin.post(f"{P32}/actions/cancel", json={"rows": [{"outbox_seq": bad}]}).status_code == 200
    with db() as s:
        assert code_name(s.get(IfOutbox, bad).state) == "취소"
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "if_outbox")))
        assert [lg.work_kind for lg in logs] == ["연동재처리"] * 3
        assert [json.loads(lg.changes)["처리"][1] for lg in logs] == ["재전송", "보류", "취소"]
    # 성공 건은 재전송할 수 없다
    assert admin.post(f"{P32}/actions/resend", json={"rows": [{"outbox_seq": ok}]}).status_code == 409
    # [본문보기]: 대외비면 요약만
    b = admin.post(f"{P32}/actions/body", json={"rows": [{"outbox_seq": ok}]}).json()
    assert b["result"]["summary"] is True and b["result"]["body"]["if_key"] == "WR-OK" and "k" not in b["result"]["body"]


def test_01_32_receive_hold_cancel_message(admin, db):  # 받음 보류를 취소하면 ERP가 다시 보내야 반영된다
    with db() as s:
        o = IfOutbox(direction=code("1517", "받음", session=s), if_no="IF-MES-02", if_key="WO1", payload="{}",
                     state=code("1516", "보류", session=s), hold_reason="작업지시 없음 WO0", held_rows=1, try_count=0)
        s.add(o)
        s.flush()
        seq = o.outbox_seq
    r = admin.post(f"{P32}/actions/cancel", json={"rows": [{"outbox_seq": seq}]})
    assert r.status_code == 200 and "ERP에서 다시 보내야" in r.json()["message"]
    d = admin.get(f"{P32}/def").json()["def"]
    assert "ERP에서 다시 보내야" in next(a for a in d["actions"] if a["id"] == "cancel")["ask"]


def test_01_32_actions_need_if_resend(make_user, login_as, db):  # 8.2 IF.RESEND(SYSADMIN)만 처리 버튼
    make_user("t32p", ["PRODCTL"])
    c = login_as("t32p")
    d = c.get(f"{P32}/def").json()["def"]
    assert [a["id"] for a in d["actions"]] == ["body"]
    with db():
        seq = if_enqueue("IF-MES-03", "WR-P", {"n": 1})
    assert c.post(f"{P32}/actions/hold", json={"rows": [{"outbox_seq": seq}]}).status_code == 403
    make_user("t32s", ["SYSADMIN"])
    s = login_as("t32s")
    assert {a["id"] for a in s.get(f"{P32}/def").json()["def"]["actions"]} == {"resend", "hold", "cancel", "body"}
    assert s.post(f"{P32}/actions/hold", json={"rows": [{"outbox_seq": seq}]}).status_code == 200


def test_01_32_invalid_rows_422(admin):
    assert admin.post(f"{P32}/actions/resend", json={"rows": []}).status_code == 422


# ---------------------------------------------------------------- 01-33


def test_01_33_query_warn_only_and_body(admin, db, erp_mock, erp_call):  # 5.33 업무경고만, 본문보기 요약
    _setup_traffic(db, erp_mock, erp_call)
    d = _today(admin)
    r = admin.post(f"{P33}/query", json={"cond": {"log_from": d, "log_to": d}})
    rows = r.json()["sheets"]["sheet1"]["rows"]
    labels = [c["label"] for c in admin.get(f"{P33}/def").json()["def"]["sheets"][0]["columns"]]
    for want in ("일시", "방향", "인터페이스", "연동키", "요청ID", "연동 계정", "소요(ms)", "HTTP 상태", "Agent 결과",
                 "MES 결과", "처리", "건너뜀", "보류", "오류", "오류 내용", "업무경고", "본문 요약 여부"):
        assert want in labels
    bad = next(x for x in rows if x["if_key"] == "WR-BAD")
    assert bad["http_status"] == 422 and "Agent: HTTP 422" in bad["error_text"]
    warn = admin.post(f"{P33}/query", json={"cond": {"log_from": d, "log_to": d, "warn_only": True}}).json()
    assert [x["if_key"] for x in warn["sheets"]["sheet1"]["rows"]] == ["K4"]
    okrow = next(x for x in rows if x["if_key"] == "WR-OK")
    assert okrow["body_is_summary"] is True
    b = admin.post(f"{P33}/actions/body", json={"rows": [{"log_seq": okrow["log_seq"]}]}).json()
    assert b["result"]["summary"] is True and b["result"]["body"]["if_no"] == "IF-MES-03"
    recv = next(x for x in rows if x["if_key"] == "K4")
    b = admin.post(f"{P33}/actions/body", json={"rows": [{"log_seq": recv["log_seq"]}]}).json()
    assert b["result"]["summary"] is False and b["result"]["body"]["k"] == "K4"
    assert admin.post(f"{P33}/save", json={"sheets": {}}).status_code == 403  # 기록은 고치는 화면이 없다
    _ = ifs
