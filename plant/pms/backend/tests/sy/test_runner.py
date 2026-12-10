"""예약 작업 실행기: 선행 작업 대기 (01 4.9절)와 [지금 실행]. 시험용 작업 `T.*`를 `JOBS`에 끼워 순서를 본다."""

from __future__ import annotations

import inspect
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.jobs import JOBS, JobResult
from plant_common.screen import F

from pms import cli
from pms.modules.sy.models import SyJob, SyJobRun
from pms.modules.sy.runner import JOB_PARAMS, declare_job_params, parse_params, run_due_with_prereq, run_now
from pms.modules.sy.seed.s140_jobs import add_job

D0 = datetime(2027, 1, 12, 6, 0, 0)


class Calls(list):
    """실행된 시험 작업 이름. `reg(작업명)`으로 `@job` 처리를 끼운다."""

    def __init__(self, monkeypatch):
        super().__init__()
        self.mp = monkeypatch

    def reg(self, task, *, boom=False):
        def fn(ctx):
            self.append(task)
            if boom:
                raise RuntimeError("작업이 터졌다")
            return JobResult(processed=1, detail=f"{task} 끝")

        self.mp.setitem(JOBS, task, fn)


@pytest.fixture()
def calls(monkeypatch):
    return Calls(monkeypatch)


def db_of():
    from plant_common.system import cfg

    return cfg().database.session()


def add(db, task, *, due=D0, prereq=None, wait=120, timeout="실행", use=True, at=time(6, 0)):
    with db() as s:
        j = add_job(s, f"시험 {task}", task, "매일", at, prereq=prereq, wait_max_min=wait, timeout_action=timeout, use_yn=use)
        j.next_run_at = due
        return j.job_seq


def runs(db, task):
    with db() as s:
        return list(s.scalars(select(SyJobRun).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name == task)
                              .order_by(SyJobRun.run_seq)))


def job(db, task):
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == task)).one()
        s.expunge(j)
        return j


def tick(now):
    """실행기를 한 번 돌리고 시험 작업(`T.*`)의 실행 번호만 돌려준다(시연 seed의 간격 작업은 거른다)."""
    with clock.freeze(now):
        done = run_due_with_prereq(now)
    with db_of() as s:
        return [r for r in done if s.scalars(select(SyJob.task_name).join(SyJobRun, SyJobRun.job_seq == SyJob.job_seq)
                                             .where(SyJobRun.run_seq == r)).one().startswith("T.")]


def finished(db, task, at, result="성공"):
    """그 작업이 `at`에 끝난 실행 기록 하나."""
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == task)).one()
        s.add(SyJobRun(job_seq=j.job_seq, run_kind_cd=code("1206", "예약", session=s), base_date=at.date(), started_at=at,
                       ended_at=at, pms_result_cd=code("1205", result, session=s), processed_count=0, warn_count=0, error_count=0))


# ---------------------------------------------------------------- 선행 대기


def test_4_9_job_waits_for_its_prerequisite_without_running_or_recording(app, db, calls):
    calls.reg("T.A")
    calls.reg("T.B")
    add(db, "T.A", due=D0 + timedelta(days=1))  # 선행은 아직 때가 아니다
    add(db, "T.B", prereq=["T.A"], wait=30, due=D0 + timedelta(hours=3))
    assert tick(D0 + timedelta(hours=3)) == [] and runs(db, "T.B") == [] and calls == []  # 기다리는 동안 기록도 잠금도 없다
    assert job(db, "T.B").locked_until is None
    assert tick(D0 + timedelta(hours=3, minutes=29)) == [] and calls == []


def test_4_9_timeout_run_action_runs_with_pending_warning_and_records_wait_minutes(app, db, calls):
    calls.reg("T.A")
    calls.reg("T.B")
    add(db, "T.A", due=D0 + timedelta(days=1))
    add(db, "T.B", prereq=["T.A"], wait=30, timeout="실행", due=D0 + timedelta(hours=3))
    now = D0 + timedelta(hours=3, minutes=30)
    assert len(tick(now)) == 1 and calls == ["T.B"]
    (r,) = runs(db, "T.B")
    assert r.wait_min == 30 and code_name(r.pms_result_cd) == "경고" and r.warn_count == 1
    assert r.pms_detail.startswith("선행 미완료(T.A): 30분 기다린 뒤 실행.") and "T.B 끝" in r.pms_detail
    assert code_name(r.run_kind_cd) == "예약" and r.base_date == date(2027, 1, 12) and r.run_by is None
    assert job(db, "T.B").next_run_at == datetime(2027, 1, 13, 6, 0, 0) and job(db, "T.B").last_run_seq == r.run_seq


def test_4_9_timeout_skip_action_leaves_one_warning_line_and_does_not_run(app, db, calls):
    calls.reg("T.A")
    calls.reg("T.B")
    add(db, "T.A", due=D0 + timedelta(days=1))
    add(db, "T.B", prereq=["T.A"], wait=30, timeout="건너뜀", due=D0)
    assert tick(D0 + timedelta(minutes=29)) == [] and runs(db, "T.B") == []
    assert len(tick(D0 + timedelta(minutes=45))) == 1 and calls == []  # 돌지 않는다
    (r,) = runs(db, "T.B")
    assert code_name(r.pms_result_cd) == "경고" and "건너뜀" in r.pms_detail and r.processed_count == 0 and r.wait_min == 45
    assert job(db, "T.B").next_run_at == datetime(2027, 1, 13, 6, 0, 0)  # 다음 예약으로 넘어간다
    assert tick(D0 + timedelta(minutes=50)) == []  # 같은 날 두 번 남기지 않는다


def test_4_9_job_runs_at_once_when_the_prerequisite_ended_today_and_warns_when_it_failed(app, db, calls):
    calls.reg("T.A")
    calls.reg("T.B")
    calls.reg("T.C")
    calls.reg("T.X")
    add(db, "T.A", due=D0 + timedelta(days=1))
    add(db, "T.X", prereq=None, due=D0 + timedelta(days=1))
    add(db, "T.B", prereq=["T.A"], due=D0 + timedelta(hours=1))
    finished(db, "T.A", D0 - timedelta(hours=1), "성공")  # 오늘 끝남
    assert len(tick(D0 + timedelta(hours=1))) == 1
    (r,) = runs(db, "T.B")
    assert code_name(r.pms_result_cd) == "성공" and r.wait_min == 0 and r.warn_count == 0
    # 선행이 실패로 끝났다 → 돌되 "선행 실패" 경고
    add(db, "T.C", prereq=["T.X"], due=D0 + timedelta(hours=2))
    finished(db, "T.X", D0 + timedelta(minutes=10), "실패")
    tick(D0 + timedelta(hours=2))
    (r,) = runs(db, "T.C")
    assert code_name(r.pms_result_cd) == "경고" and r.pms_detail.startswith("선행 실패(T.X)") and r.warn_count == 1


def test_4_9_yesterdays_prerequisite_run_does_not_count(app, db, calls):
    calls.reg("T.A")
    calls.reg("T.B")
    add(db, "T.A", due=D0 + timedelta(days=1))
    add(db, "T.B", prereq=["T.A"], wait=60, due=D0)
    finished(db, "T.A", D0 - timedelta(days=1), "성공")  # 어제 끝났다 — 오늘이 아니다
    assert tick(D0 + timedelta(minutes=10)) == [] and calls == []
    assert len(tick(D0 + timedelta(minutes=60))) == 1  # 한도가 지나서야 돈다
    assert "선행 미완료" in runs(db, "T.B")[0].pms_detail


def test_4_9_chain_of_prerequisites_runs_in_order_within_one_tick(app, db, calls):
    for t in ("T.A", "T.B", "T.C"):
        calls.reg(t)
    add(db, "T.C", prereq=["T.B"])  # 순번이 가장 앞이어도 선행을 기다린다
    add(db, "T.B", prereq=["T.A"])
    add(db, "T.A")
    assert len(tick(D0)) == 3 and calls == ["T.A", "T.B", "T.C"]
    assert [code_name(runs(db, t)[0].pms_result_cd) for t in ("T.A", "T.B", "T.C")] == ["성공"] * 3
    assert tick(D0 + timedelta(minutes=1)) == []  # 다음 날까지 다시 돌지 않는다


def test_4_9_failed_prerequisite_run_still_lets_the_next_job_run_with_a_warning(app, db, calls):
    calls.reg("T.A", boom=True)
    calls.reg("T.B")
    add(db, "T.B", prereq=["T.A"])
    add(db, "T.A")
    assert len(tick(D0)) == 2 and calls == ["T.A", "T.B"]
    assert code_name(runs(db, "T.A")[0].pms_result_cd) == "실패"
    r = runs(db, "T.B")[0]
    assert code_name(r.pms_result_cd) == "경고" and "선행 실패(T.A)" in r.pms_detail


def test_4_9_unused_or_unregistered_prerequisites_are_treated_as_done(app, db, calls):
    calls.reg("T.B")
    calls.reg("T.D")
    add(db, "T.Off", use=False, due=D0 + timedelta(days=1))
    calls.reg("T.Off")
    add(db, "T.NoCode", due=D0 + timedelta(days=1))  # @job 등록이 없다(아직 만들지 않은 모듈)
    add(db, "T.B", prereq=["T.Off", "T.NoCode"], wait=120)
    add(db, "T.D", prereq=["T.Missing"], wait=120)  # sy_job에도 없는 선행
    assert len(tick(D0)) == 2 and sorted(calls) == ["T.B", "T.D"]
    for t in ("T.B", "T.D"):
        r = runs(db, t)[0]
        assert code_name(r.pms_result_cd) == "성공" and r.wait_min == 0 and r.warn_count == 0


def test_4_9_job_without_registered_handler_leaves_one_warning_and_does_not_stop_the_runner(app, db, calls):
    calls.reg("T.Z")
    add(db, "T.None", due=D0)
    add(db, "T.Z", due=D0)
    done = tick(D0)
    assert len(done) == 2 and calls == ["T.Z"]  # 등록 없는 작업이 있어도 다른 작업은 돈다
    (r,) = runs(db, "T.None")
    assert code_name(r.pms_result_cd) == "경고" and r.warn_count == 1 and "등록되지 않은 처리" in r.pms_detail
    assert job(db, "T.None").next_run_at == datetime(2027, 1, 13, 6, 0, 0)
    assert tick(D0 + timedelta(minutes=5)) == [] and len(runs(db, "T.None")) == 1


def test_4_9_waiting_continues_while_a_pending_prerequisite_is_itself_about_to_run(app, db, calls):
    for t in ("T.X", "T.A", "T.B"):
        calls.reg(t)
    add(db, "T.X", due=D0 + timedelta(days=1))
    add(db, "T.A", prereq=["T.X"], wait=120, due=D0)  # A도 선행을 기다리는 중
    add(db, "T.B", prereq=["T.A"], wait=30, due=D0)
    assert tick(D0 + timedelta(minutes=40)) == [] and calls == []  # B의 한도(30분)가 지났어도 A가 곧 돌 차례라 기다린다
    assert len(tick(D0 + timedelta(hours=2))) == 2 and calls == ["T.A", "T.B"]  # A가 한도로 돌고 이어서 B
    assert "선행 미완료(T.X)" in runs(db, "T.A")[0].pms_detail and code_name(runs(db, "T.B")[0].pms_result_cd) == "성공"


def test_4_9_locked_or_disabled_jobs_are_not_picked(app, db, calls):
    calls.reg("T.L")
    calls.reg("T.U")
    add(db, "T.L")
    add(db, "T.U", use=False)
    with db() as s:
        s.scalars(select(SyJob).where(SyJob.task_name == "T.L")).one().locked_until = D0 + timedelta(minutes=10)
    assert tick(D0) == [] and calls == []


def test_4_9_worker_uses_the_prerequisite_aware_runner():
    src = inspect.getsource(cli._worker)
    assert "run_due_with_prereq" in src and "run_due()" not in src


# ---------------------------------------------------------------- 지금 실행


def test_5_15_run_now_records_a_manual_run_and_skips_waiting(app, db, calls, make_user):
    calls.reg("T.A")
    calls.reg("T.M")
    a = add(db, "T.A", due=D0 + timedelta(days=1))
    m = add(db, "T.M", prereq=["T.A"], wait=120, due=D0 + timedelta(days=1))
    u = make_user("ntr1", ["SYSADMIN"])
    with clock.freeze(D0), db() as s:
        out = run_now(s, m, u, None)
    assert calls == ["T.M"] and out["result"] == "성공" and out["processed_count"] == 1  # 선행(T.A)이 안 끝났어도 돈다
    (r,) = runs(db, "T.M")
    assert code_name(r.run_kind_cd) == "수동" and r.run_by == u and r.base_date == D0.date()
    assert job(db, "T.M").next_run_at == D0 + timedelta(days=1)  # 수동 실행은 예약을 건드리지 않는다
    assert a  # 사용하지 않는 변수 방지


def test_5_15_run_now_rejects_running_and_unknown_jobs_and_logs_unregistered_ones(app, db, calls, make_user):
    u = make_user("ntr2", ["SYSADMIN"])
    seq = add(db, "T.L2", due=D0 + timedelta(days=1))
    calls.reg("T.L2")
    with clock.freeze(D0), db() as s:
        s.get(SyJob, seq).locked_until = D0 + timedelta(minutes=5)
        with pytest.raises(Conflict):
            run_now(s, seq, u, None)
        with pytest.raises(NotFound):
            run_now(s, 999999, u, None)
    none = add(db, "T.None2", due=D0 + timedelta(days=1))
    with clock.freeze(D0), db() as s:
        out = run_now(s, none, u, None)
    assert out["result"] == "경고" and "등록되지 않은" in out["detail"]
    assert code_name(runs(db, "T.None2")[0].run_kind_cd) == "수동"


def test_5_15_declared_params_are_checked_and_passed_to_the_job(app, db, make_user, monkeypatch):
    got = {}

    def fn(ctx):
        got.update(ctx.params)
        return JobResult(processed=1)

    monkeypatch.setitem(JOBS, "T.P", fn)
    monkeypatch.setitem(JOB_PARAMS, "T.P", [F("pjt_seq", "프로젝트", "int", required=True), F("full", "전체", "check"),
                                            F("since", "기준일", "date")])
    seq = add(db, "T.P", due=D0 + timedelta(days=1))
    u = make_user("ntr3", ["SYSADMIN"])
    with clock.freeze(D0), db() as s:
        run_now(s, seq, u, "pjt_seq=7, full=1, since=2027-01-05")
    assert got == {"pjt_seq": 7, "full": True, "since": "2027-01-05"}
    with db() as s:
        for bad, why in (("", "넣으십시오"), ("full=1", "넣으십시오"), ("pjt_seq=abc", "형식"), ("pjt_seq=7, nope=1", "받지 않는"),
                         ("pjt_seq", "이름=값")):
            with pytest.raises(Invalid) as e:
                parse_params("T.P", bad)
            assert why in e.value.message, (bad, e.value.message)
    assert parse_params("T.P", '{"pjt_seq": "9"}') == {"pjt_seq": 9}
    assert parse_params("T.NoDecl", None) == {}
    with pytest.raises(Invalid):
        parse_params("T.NoDecl", "x=1")  # 매개변수가 없는 작업


def test_5_15_declare_job_params_registers_for_the_screen(app):
    from pms.modules.sy.runner import JOB_PARAMS as P

    declare_job_params("T.Decl", [F("a", "에이", "int")])
    try:
        assert [f.name for f in P["T.Decl"]] == ["a"] and "base_date" in [f.name for f in P["NT.DAILY"]]
    finally:
        P.pop("T.Decl", None)
