"""작업처리결과모니터링 (ERP 01 5.58절) — 예약 실행·즉시 호출·받은 호출이 한 목록에 나온다."""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.outbox import dispatch_due, enqueue
from plant_common.integration.signing import derive_sign_key, sign_headers
from plant_common.jobs import JOBS, run_task_now

from erp.modules.ifm.models import IfAccount, IfLog
from erp.modules.sy.models import SyJob, SyJobRun, SyUser

P = "/api/v1/if/FrmWIFJobMonitor"
EVENT_BODY = json.dumps({"appr_doc_id": "X", "doc_kind_cd": "Slip", "erp_doc_no": "none", "appr_round": 1,
                         "event_serl": 1, "event_kind": "상신"}).encode()


def _admin_seq(db) -> int:
    with db() as s:
        return s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().user_seq


@pytest.fixture()
def world(admin, db, client):
    """송신 작업 한 번(예약 실행에 묶인 기록), 직접 부른 송신 한 번(즉시), 받은 호출 한 번(수신, 연동 건 없어 404)을 만든다."""
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        accounts.input_key(a, "mes-issued-key-0123456789abc")
        g = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        gw_raw = accounts.issue_key(g)
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={"result": "ok"})))
    with db() as s:
        enqueue("IF-MES-01", "warehouses:W1", {"bundle": "warehouses", "rows": [{"wh_cd": "W1"}]})
    run_seq = run_task_now("IF.OUTBOX.DISPATCH", manual_by=_admin_seq(db))
    with db() as s:
        enqueue("IF-MES-01", "warehouses:W2", {"bundle": "warehouses", "rows": [{"wh_cd": "W2"}]})
    dispatch_due()  # 실행 번호 없이 부른 송신 = 즉시
    h = sign_headers("gw-to-erp", derive_sign_key(gw_raw), EVENT_BODY, method="POST", url="/if/v1/gw/approval-events")
    assert client.post("/if/v1/gw/approval-events", content=EVENT_BODY, headers=h).status_code == 404
    return {"run_seq": run_seq}


def _q(admin, **cond):
    cond.setdefault("run_from", clock.today().isoformat())
    cond.setdefault("run_to", clock.today().isoformat())
    r = admin.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


# 5.58 화면 정의
def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [j["id"] for j in d["jumps"]] == ["to_log", "to_outbox"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWIFLogList", "FrmWIFOutbox"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["예약명", "작업명", "예약유형", "시작시간", "종료시간", "소요시간(초)", "Agent 처리결과",
                      "Agent 상세내역", "ERP 처리결과", "ERP 상세내역", "처리건수", "오류건수"]
    cond = {c["name"]: c for c in d["cond"]}
    assert cond["run_from"]["required"] and cond["run_to"]["required"] and "only_error" in cond


# 5.58 행의 출처: 예약 실행 한 번이 한 행, 실행 번호 없는 연동 기록도 행
def test_rows_from_runs_and_unattached_logs(admin, world, db):
    rows = _q(admin)
    runs = [r for r in rows if r["row_kind"] == "run"]
    logs = [r for r in rows if r["row_kind"] == "log"]
    assert len(runs) == 1 and runs[0]["run_seq"] == world["run_seq"]
    run = runs[0]
    assert (run["job_name"], run["task_name"], run["job_kind_nm"]) == ("연동 대기열 송신", "IF.OUTBOX.DISPATCH", "간격")
    assert run["agent_result"] == "성공" and run["erp_result"] == "성공" and run["processed_count"] == 1
    assert run["error_count"] == 0 and run["started_at"] and run["ended_at"] and run["elapsed_sec"] is not None
    # 즉시: 예약명은 인터페이스 이름, 작업명은 인터페이스 번호. 송신 작업에 묶인 기록은 따로 행이 되지 않는다
    imm = [r for r in logs if r["job_kind_nm"] == "즉시"]
    assert len(imm) == 1 and (imm[0]["job_name"], imm[0]["task_name"]) == ("기준정보", "IF-MES-01")
    assert imm[0]["agent_result"] == "성공" and imm[0]["processed_count"] is None
    rec = [r for r in logs if r["job_kind_nm"] == "수신"]
    assert len(rec) == 1 and (rec[0]["job_name"], rec[0]["task_name"]) == ("결재 상태 통지", "IF-GW-03")
    # 받은 호출: Agent = 서명·형식 검증, ERP = 업무 반영 결과
    assert rec[0]["agent_result"] == "성공" and rec[0]["agent_detail"] == "서명 확인" and rec[0]["erp_result"] == "실패"
    assert len(rows) == 3
    with db() as s:
        with_run_logs = [x for x in s.scalars(select(IfLog)) if x.job_run_seq == world["run_seq"]]
    assert len(with_run_logs) == 1  # 위 목록에 행으로 나오지 않은 실행 소속 기록


def test_conditions(admin, world, db):
    assert {r["job_kind_nm"] for r in _q(admin, job_kind=code_of("수신"))} == {"수신"}
    assert {r["job_kind_nm"] for r in _q(admin, job_kind=code_of("즉시"))} == {"즉시"}
    assert {r["job_kind_nm"] for r in _q(admin, job_kind=code_of("간격"))} == {"간격"}
    assert [r["task_name"] for r in _q(admin, task_name="OUTBOX")] == ["IF.OUTBOX.DISPATCH"]
    assert [r["task_name"] for r in _q(admin, job_name="결재 상태")] == ["IF-GW-03"]
    assert [r["task_name"] for r in _q(admin, job_name="대기열")] == ["IF.OUTBOX.DISPATCH"]
    # 처리일자 기간
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    assert _q(admin, run_from=tomorrow, run_to=tomorrow) == []
    # 처리일자는 필수 조회조건
    r = admin.post(f"{P}/query", json={"cond": {"run_from": None, "run_to": None}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"run_from", "run_to"}


def code_of(name: str) -> str:
    from plant_common.codes import code

    return code("1011", name)


# 5.58 규칙: ☐오류여부는 Agent나 ERP 중 하나라도 실패인 행만
def test_only_error(admin, world, db, monkeypatch):
    rows = _q(admin, only_error=True)
    assert [r["job_kind_nm"] for r in rows] == ["수신"] and rows[0]["erp_result"] == "실패"

    def boom(ctx):
        raise RuntimeError("마감된 달")

    monkeypatch.setitem(JOBS, "SY.USER.DORMANT", boom)
    run_task_now("SY.USER.DORMANT", manual_by=_admin_seq(db))
    rows = _q(admin, only_error=True)
    assert {r["task_name"] for r in rows} == {"IF-GW-03", "SY.USER.DORMANT"}
    failed = next(r for r in rows if r["task_name"] == "SY.USER.DORMANT")
    assert failed["erp_result"] == "실패" and "RuntimeError" in failed["erp_detail"] and "마감된 달" not in failed["erp_detail"] and failed["error_count"] == 1
    # 성공 행은 오류만 보기에 나오지 않는다
    assert "IF.OUTBOX.DISPATCH" not in {r["task_name"] for r in rows}
    # Agent만 실패인 행: 송신이 502를 받은 즉시 호출
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(502, json={"message": "게이트웨이"})))
    with db() as s:
        enqueue("IF-MES-01", "warehouses:W9", {"bundle": "warehouses", "rows": []})
    dispatch_due()
    rows = _q(admin, only_error=True)
    agent_failed = [r for r in rows if r["task_name"] == "IF-MES-01"]
    assert len(agent_failed) == 1 and agent_failed[0]["agent_result"] == "실패" and agent_failed[0]["erp_result"] is None


# 5.58 버튼: Jump [연동내역조회], [연동대기열조회]
def test_jump_to_log_list(admin, world):
    rows = _q(admin)
    run = next(r for r in rows if r["row_kind"] == "run")
    j = admin.post(f"{P}/jump/to_log", json={"rows": [run]})
    # 응답 ③(규격 2.6절): 연동내역조회를 이 조건으로 바로 조회한다. 일자는 그 실행의 날이다
    day = clock.today().isoformat()
    assert j.status_code == 200 and j.json() == {
        "program_id": "FrmWIFLogList", "cond": {"log_from": day, "log_to": day, "job_run_seq": world["run_seq"]}}
    lp = "/api/v1/if/FrmWIFLogList"
    got = admin.post(f"{lp}/query", json={"cond": j.json()["cond"]})
    assert got.status_code == 200
    got_rows = got.json()["sheets"]["sheet1"]["rows"]
    assert len(got_rows) == 1 and got_rows[0]["if_key"] == "warehouses:W1"
    rec = next(r for r in rows if r["job_kind_nm"] == "수신")
    jk = admin.post(f"{P}/jump/to_log", json={"rows": [rec]}).json()["cond"]
    assert jk["log_seq"] == rec["log_seq"] and jk["log_from"] == day
    one = admin.post(f"{lp}/query", json={"cond": jk}).json()
    assert [x["if_no"] for x in one["sheets"]["sheet1"]["rows"]] == ["IF-GW-03"]
    # 일자 조건을 무시하지 않는다: 다른 날로 바꾸면 나오지 않는다
    none = admin.post(f"{lp}/query", json={"cond": {**jk, "log_from": "2020-01-01", "log_to": "2020-01-01"}}).json()
    assert none["sheets"]["sheet1"]["rows"] == []
    assert admin.post(f"{P}/jump/to_log", json={"rows": []}).status_code == 422


def test_jump_to_outbox(admin, world):
    rows = _q(admin)
    imm = next(r for r in rows if r["job_kind_nm"] == "즉시")
    j = admin.post(f"{P}/jump/to_outbox", json={"rows": [imm]})
    assert j.status_code == 200 and j.json()["program_id"] == "FrmWIFOutbox"
    key = j.json()["cond"]
    assert key["if_no"] == "IF-MES-01" and key["if_key"] == "warehouses:W2"
    ob = admin.post("/api/v1/if/FrmWIFOutbox/query", json={"cond": key}).json()["sheets"]["sheet1"]["rows"]
    assert [x["if_key"] for x in ob] == ["warehouses:W2"]
    run = next(r for r in rows if r["row_kind"] == "run")
    k2 = admin.post(f"{P}/jump/to_outbox", json={"rows": [run]}).json()["cond"]
    ob2 = admin.post("/api/v1/if/FrmWIFOutbox/query", json={"cond": k2}).json()["sheets"]["sheet1"]["rows"]
    assert {x["if_key"] for x in ob2} == {"warehouses:W1", "warehouses:W2"}  # 그날 생긴 대기열 건


# 7.1 권한
def test_permissions(admin, world, make_user, login_as):
    make_user("mon_viewer", ["회계"])
    make_user("mon_none", ["인사"])
    v = login_as("mon_viewer")
    cond = {"run_from": clock.today().isoformat(), "run_to": clock.today().isoformat()}
    assert v.post(f"{P}/query", json={"cond": cond}).status_code == 200
    d = v.get(f"{P}/def").json()["def"]
    assert [j["id"] for j in d["jumps"]] == ["to_log", "to_outbox"]  # 읽기 권한이면 Jump 대상 화면도 읽을 수 있다
    n = login_as("mon_none")
    assert n.get(f"{P}/def").status_code == 403 and n.post(f"{P}/query", json={"cond": cond}).status_code == 403
    assert n.post(f"{P}/jump/to_log", json={"rows": [{"row_kind": "log", "log_seq": 1}]}).status_code == 403
    _ = (IfLog, SyJob, SyJobRun)
