"""예약 작업 실행기 — MES 01 7.14절(선행 대기·한도·선행 실패 경고·잠금·실행 기록), 4.8절(아침 배치), 9.5절 `@job`.

seed의 예약 작업은 끄고(`use_yn` 0) 이 파일이 넣은 시험 작업만 돌린다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select, update

from plant_common import clock
from plant_common.codes import code_name

from mes.core import JobResult, job
from mes.modules.sy.job_services import JOBS, prereq_state, run_due, run_job
from mes.modules.sy.models import SyDataChangeLog, SyJob, SyJobRun
from mes.modules.sy.seed.s160_jobs import add_job

CALLS: list[tuple[str, object]] = []
DAY = datetime(2027, 1, 18)


@job("T.JOB.A")
def _a(ctx):
    CALLS.append(("A", ctx.base_date))
    return JobResult(processed=3)


@job("T.JOB.FAIL")
def _fail(ctx):
    CALLS.append(("FAIL", ctx.base_date))
    raise RuntimeError("판정 실패")


@job("T.JOB.B", prereq=["T.JOB.A"])
def _b(ctx):
    CALLS.append(("B", ctx.wait_min))
    return JobResult(processed=1)


@job("T.JOB.P", params=[{"name": "base_date", "label": "기준일", "type": "date", "required": True}])
def _p(ctx):
    CALLS.append(("P", ctx.base_date, ctx.params))
    return JobResult(processed=1, warnings=1, detail="집계 경고")


@pytest.fixture(autouse=True)
def _only_test_jobs(db):
    CALLS.clear()
    with db() as s:
        s.execute(update(SyJob).values(use_yn=False))
    yield
    CALLS.clear()


def _add(db, task, kind="매일", **kw) -> int:
    with db() as s:
        return add_job(s, f"시험 {task}", task, kind, **kw).job_seq


def _run(db, run_seq) -> SyJobRun:
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        r.result_name = code_name(r.mes_result)
        r.kind_name = code_name(r.run_kind)
        return r


def _job(db, seq) -> SyJob:
    with db() as s:
        return s.get(SyJob, seq)


def _arm(db, seq, at: datetime) -> None:
    with db() as s:
        s.get(SyJob, seq).next_run_at = at


def test_new_job_gets_next_run_only(db):  # 7.14 새로 넣은 작업은 다음 실행만 정하고 돌지 않는다
    seq = _add(db, "T.JOB.A", run_time=time(5, 0))
    assert run_due(DAY.replace(hour=4)) == []
    assert _job(db, seq).next_run_at == DAY.replace(hour=5)
    assert CALLS == []


def test_run_due_records_run(db):  # 7.14 실행 한 번 = sy_job_run 한 줄, 다음 실행 계산, 잠금 풀림
    seq = _add(db, "T.JOB.A", run_time=time(5, 0))
    _arm(db, seq, DAY.replace(hour=5))
    [rs] = run_due(DAY.replace(hour=5, minute=0, second=20))
    r = _run(db, rs)
    assert r.result_name == "성공" and r.kind_name == "예약" and r.processed_count == 3
    assert r.base_date == DAY.date() and r.wait_min == 0 and r.ended_at is not None
    j = _job(db, seq)
    assert j.last_run_seq == rs and j.locked_until is None and j.next_run_at == DAY.replace(hour=5) + timedelta(days=1)
    assert CALLS == [("A", DAY.date())]


def test_prereq_wait_then_timeout_runs_with_warning(db):  # 7.14 선행 미완료: 1분마다 다시 보고, 한도 지나면 경고 남기고 실행
    _add(db, "T.JOB.A", run_time=time(5, 0))
    b = _add(db, "T.JOB.B", run_time=time(5, 10), prereq=["T.JOB.A"], wait_max_min=60)
    _arm(db, b, DAY.replace(hour=5, minute=10))
    assert run_due(DAY.replace(hour=5, minute=11)) == []  # 선행이 아직 → 기다림
    assert _job(db, b).locked_until is None and _job(db, b).next_run_at == DAY.replace(hour=5, minute=10)
    assert run_due(DAY.replace(hour=6, minute=9)) == []
    [rs] = run_due(DAY.replace(hour=6, minute=10))  # 대기 한도 60분
    r = _run(db, rs)
    assert r.result_name == "경고" and "선행 미완료: T.JOB.A" in r.mes_detail and r.wait_min == 60
    assert r.warn_count >= 1 and CALLS == [("B", 60)]


def test_prereq_done_runs_after_prereq(db):  # 4.8 아침 배치: 선행이 그날 끝나면 돈다(대기 분 기록)
    a = _add(db, "T.JOB.A", run_time=time(5, 0))
    b = _add(db, "T.JOB.B", run_time=time(5, 10), prereq=["T.JOB.A"])
    _arm(db, a, DAY.replace(hour=5, minute=20))  # 선행이 늦게 돈다
    _arm(db, b, DAY.replace(hour=5, minute=10))
    assert run_due(DAY.replace(hour=5, minute=10)) == []
    runs = run_due(DAY.replace(hour=5, minute=20))  # A가 먼저 돌아 끝나고, 같은 확인에서 B가 선행 완료를 본다
    assert len(runs) == 2
    rb = _run(db, runs[-1])
    assert rb.result_name == "성공" and rb.wait_min == 10 and rb.mes_detail is None
    with db() as s:
        assert prereq_state(s, ["T.JOB.A"], DAY.date()) == ([], [])


def test_prereq_failed_warns(db):  # 7.14 선행이 실패로 끝나도 뒤 작업은 돌고 "선행 실패" 경고
    f = _add(db, "T.JOB.FAIL", run_time=time(5, 0))
    b = _add(db, "T.JOB.B", run_time=time(5, 10), prereq=["T.JOB.FAIL"])
    _arm(db, f, DAY.replace(hour=5))
    [rf] = run_due(DAY.replace(hour=5))
    rr = _run(db, rf)
    assert rr.result_name == "실패" and "판정 실패" in rr.mes_detail and rr.error_count == 1
    _arm(db, b, DAY.replace(hour=5, minute=10))
    [rb] = run_due(DAY.replace(hour=5, minute=10))
    r = _run(db, rb)
    assert r.result_name == "경고" and "선행 실패: T.JOB.FAIL" in r.mes_detail


def test_timeout_action_skip(db):  # 7.14 한도 지남 = 건너뜀이면 돌지 않고 경고 한 줄
    b = _add(db, "T.JOB.B", run_time=time(5, 10), prereq=["T.JOB.A"], wait_max_min=5, timeout_action="건너뜀")
    _arm(db, b, DAY.replace(hour=5, minute=10))
    assert run_due(DAY.replace(hour=5, minute=15)) == []
    with db() as s:
        r = s.scalars(select(SyJobRun).where(SyJobRun.job_seq == b)).one()
        assert code_name(r.mes_result) == "경고" and "건너뜀" in r.mes_detail
    assert CALLS == [] and _job(db, b).next_run_at == DAY.replace(hour=5, minute=10) + timedelta(days=1)


def test_lock_prevents_second_runner(db):  # 7.14 locked_until로 잠가 서버 하나에서만 돈다
    a = _add(db, "T.JOB.A", run_time=time(5, 0))
    _arm(db, a, DAY.replace(hour=5))
    with db() as s:
        s.get(SyJob, a).locked_until = DAY.replace(hour=5, minute=30)
    assert run_due(DAY.replace(hour=5, minute=1)) == [] and CALLS == []
    assert len(run_due(DAY.replace(hour=5, minute=31))) == 1  # 잠금이 끝나면(다른 실행기가 죽었으면) 돈다


def test_unregistered_task_is_warning(db):  # seed 행의 처리가 아직 없으면 죽지 않고 경고
    t = _add(db, "T.NOT.REGISTERED", run_time=time(1, 0))
    _arm(db, t, DAY.replace(hour=1))
    [rs] = run_due(DAY.replace(hour=1))
    r = _run(db, rs)
    assert r.result_name == "경고" and "등록되지 않은 처리" in r.mes_detail


def test_manual_run_keeps_schedule(db):  # 5.26 [지금실행]: 실행구분 수동, 다음 실행은 그대로
    a = _add(db, "T.JOB.A", run_time=time(5, 0))
    _arm(db, a, DAY.replace(hour=5))
    rs = run_job(a, manual_by=1)
    r = _run(db, rs)
    assert r.kind_name == "수동" and r.run_by == 1 and _job(db, a).next_run_at == DAY.replace(hour=5)


def test_params_base_date(db):  # 9.5 @job(params=): 매개변수와 기준일
    p = _add(db, "T.JOB.P", run_time=time(5, 30))
    rs = run_job(p, manual_by=1, params={"base_date": "2027-01-10"})
    r = _run(db, rs)
    assert r.base_date.isoformat() == "2027-01-10" and r.result_name == "경고" and r.mes_detail == "집계 경고"
    assert CALLS[0][1].isoformat() == "2027-01-10" and JOBS["T.JOB.P"].params[0]["name"] == "base_date"


def test_runner_columns_not_in_change_log(db):  # 실행기가 바꾸는 칸(다음 실행·잠금·최근 결과)은 데이터 변경 기록에 없다
    a = _add(db, "T.JOB.A", run_time=time(5, 0))
    _arm(db, a, DAY.replace(hour=5))
    with db() as s:
        before = len(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_job")).all())
    run_due(DAY.replace(hour=5))
    with db() as s:
        after = len(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_job")).all())
    assert after == before


def test_duplicate_registration_rejected():
    with pytest.raises(ValueError):
        job("T.JOB.A")(lambda ctx: None)


def test_now_param_default_is_today(db):
    a = _add(db, "T.JOB.A", run_time=time(5, 0))
    with clock.freeze(DAY.replace(hour=9)):
        rs = run_job(a, manual_by=1)
    assert _run(db, rs).base_date == DAY.date()
