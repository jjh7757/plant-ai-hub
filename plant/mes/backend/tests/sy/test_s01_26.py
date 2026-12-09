"""01-26 예약작업등록 (MES 01 5.26절) — 시각·대기 한도·사용만 바꾼다, [지금실행], 변경 기록, 권한."""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.core import JobResult, job
from mes.modules.sy.models import SyDataChangeLog, SyJob, SyJobRun

P = "/api/v1/mes/sy/01-26"


@job("T.S26.PARAM", params=[{"name": "base_date", "label": "기준일", "type": "date", "required": True}])
def _param_job(ctx):
    return JobResult(processed=7, detail=f"기준일 {ctx.base_date}")


def _rows(admin, **cond):
    r = admin.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return {x["task_name"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}


def test_query_seed_rows(admin):  # 5.26 시트: 4.8절 seed, 선행 작업·대기 한도
    rows = _rows(admin)
    nt = rows["NT.DAILY"]
    assert nt["job_name"] == "일일 알림" and nt["run_time"] == "06:30" and nt["wait_max_min"] == 30
    assert nt["prereq_tasks"].startswith("SY.MD.CHECK") and nt["timeout_action"] == "실행"
    assert rows["IF.OUTBOX.DISPATCH"]["job_kind_nm"] == "간격" and rows["IF.OUTBOX.DISPATCH"]["interval_min"] == 1
    assert set(_rows(admin, owner_doc="01")) >= {"SY.LOG.PURGE", "IF.OUTBOX.DISPATCH"}


def test_save_time_and_wait_logs_change(admin, db):  # 시각·대기 한도·사용을 바꾸고, 다음 실행 다시 계산, 변경 기록
    row = _rows(admin)["SY.LOG.PURGE"]
    upd = {**row, "_state": "U", "run_time": "04:15", "wait_max_min": 90, "job_name": "바꾼 이름",
           "prereq_tasks": "X.Y"}
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [upd]}})
    assert r.status_code == 200, r.text
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "SY.LOG.PURGE")).one()
        assert j.run_time.strftime("%H:%M") == "04:15" and j.wait_max_min == 90
        assert j.job_name == "기록 보관 정리" and j.prereq_tasks is None  # 회색 칸은 옮기지 않는다
        assert j.next_run_at is not None and j.next_run_at.day == 1 and j.next_run_at.hour == 4
        lg = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_job",
                                                     SyDataChangeLog.work_kind == "수정")).all()[-1]
        ch = json.loads(lg.changes)
        assert ch["wait_max_min"] == [60, 90] and "next_run_at" not in ch
    row = _rows(admin)["SY.LOG.PURGE"]
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "use_yn": False}]}})
    assert r.status_code == 200
    assert _rows(admin)["SY.LOG.PURGE"]["next_run_at"] is None  # 사용을 끄면 다음 실행을 비운다


def test_save_rules_422(admin, db):  # 행 추가·삭제 금지, 예약유형별 필수, 대기 한도 범위
    rows = _rows(admin)
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{"_state": "A", "job_kind": rows["NT.DAILY"]["job_kind"],
                                                             "wait_max_min": 10}]}})
    assert r.status_code == 422
    with db():
        interval = code("1520", "간격")
    bad = {**rows["NT.DAILY"], "_state": "U", "job_kind": interval, "interval_min": 0}
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [bad]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "interval_min"
    bad = {**rows["NT.DAILY"], "_state": "U", "run_time": "25:99"}
    assert admin.post(f"{P}/save", json={"sheets": {"sheet1": [bad]}}).json()["errors"][0]["field"] == "run_time"
    bad = {**rows["NT.DAILY"], "_state": "U", "wait_max_min": 2000}
    assert admin.post(f"{P}/save", json={"sheets": {"sheet1": [bad]}}).json()["errors"][0]["field"] == "wait_max_min"
    with db():
        immediate = code("1520", "즉시")
    bad = {**rows["NT.DAILY"], "_state": "U", "job_kind": immediate}
    assert admin.post(f"{P}/save", json={"sheets": {"sheet1": [bad]}}).status_code == 422


def test_run_now_manual(admin, db):  # [지금실행]: 예약유형과 상관없이 한 번, 실행구분 수동, 다음 실행은 그대로
    row = _rows(admin)["SY.LOG.PURGE"]
    with db() as s:
        before = s.get(SyJob, row["job_seq"]).next_run_at
    r = admin.post(f"{P}/actions/run_now", json={"rows": [{"job_seq": row["job_seq"]}]})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["mes_result"] == "성공"
    with db() as s:
        run = s.get(SyJobRun, r.json()["result"]["run_seq"])
        assert code_name(run.run_kind) == "수동" and run.run_by is not None
        assert s.get(SyJob, row["job_seq"]).next_run_at == before
    assert _rows(admin)["SY.LOG.PURGE"]["last_result"] == "성공"


def test_run_now_asks_declared_params(admin, db):  # 작업이 매개변수를 선언했으면 실행 전에 값을 묻는다
    from mes.modules.sy.seed.s160_jobs import add_job

    with db() as s:
        seq = add_job(s, "시험 집계", "T.S26.PARAM", "매일", run_time=None).job_seq
    r = admin.post(f"{P}/actions/run_now", json={"rows": [{"job_seq": seq}]})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params"
    r = admin.post(f"{P}/actions/run_now", json={"rows": [{"job_seq": seq}], "params": {"base_date": "2027-01-17"}})
    assert r.status_code == 200 and "2027-01-17" in r.json()["result"]["mes_detail"]


def test_only_sysadmin(make_user, login_as):  # 8.1: 01-26은 SYSADMIN RW, 다른 그룹은 끔
    make_user("t26s", ["SYSADMIN"])
    make_user("t26a", ["AUDIT"])
    assert login_as("t26s").get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert login_as("t26a").get(f"{P}/def").status_code == 403
