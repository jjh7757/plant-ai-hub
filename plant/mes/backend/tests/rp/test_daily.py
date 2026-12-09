"""`RP.DAILY`(06 7.18절)와 일일 알림의 대상 추출 `RP-CREW-DAY`(7.19절). 단계 등록형이다(`jobs/daily.py` 머리말)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.db.engine import bind_session

from mes.modules.rp import calc_services as calc
from mes.modules.rp.jobs import daily as rd
from mes.modules.rp.jobs.daily import STEPS, register_rp_step, rp_ext_crew_day
from mes.modules.rp.models import RpPlanDay
from mes.modules.rp.screens.s06_15 import parse_detail
from mes.modules.sy.job_services import JOBS, PURGES, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun

from .helpers import PAST, plan, setup, wo


@pytest.fixture()
def steps(monkeypatch):
    """등록된 단계를 시험이 더한 만큼만 되돌린다."""
    monkeypatch.setattr(rd, "STEPS", dict(rd.STEPS))
    return rd.STEPS


def _run(day="2027-01-19", at=datetime(2027, 1, 19, 5, 30), **params):
    with clock.freeze(at):
        return run_task_now("RP.DAILY", params=params or None)


def test_job_registered_with_seed_prereq(db):  # 06 4.6·7.18: 05:30, 선행 WD.QUAL.DAILY·CL.CALIB.DAILY·QI.DAILY·WO.DAILY
    assert "RP.DAILY" in JOBS and set(JOBS["RP.DAILY"].prereq) == {"WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY"}
    assert JOBS["RP.DAILY"].params[0]["name"] == "base_date"
    assert 10 in STEPS and STEPS[10][0] == "집계"
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "RP.DAILY")).one()
        assert set((j.prereq_tasks or "").split(",")) >= {"WD.QUAL.DAILY", "WO.DAILY"}
    assert {PURGES[t].env_key for t in ("rp_crew_day", "rp_wo_day", "rp_plan_day", "rp_unit_day", "rp_qi_day")} == {"rp.keep_years"}  # 6.7 @purge


def test_default_base_date_is_yesterday_and_builds(db, make_plant):  # 06 7.18: 기준일 기본값은 어제. 1 집계가 다섯 표를 만든다
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        wo(s, p, "TRPD00001", "완료", step=10, done_at=datetime(2027, 1, 18, 9, 0))
        wo(s, p, "TRPD00002", "진행", step=20)
        plan_seq = p.plan_seq
    run_seq = _run()
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.mes_result) == "성공" and run.error_count == 0
        info = parse_detail(run.mes_detail)
        assert info["base_date"] == PAST and 10 in info["steps"] and info["steps"][10][0] == "집계"
        kv = info["steps"][10][1]
        assert int(kv["작업지시"]) >= 2 and int(kv["생산계획"]) >= 1 and int(kv["호기"]) >= 1 and int(kv["품질"]) >= 1
        assert run.processed_count == sum(int(v) for v in kv.values())
        pd = s.get(RpPlanDay, (PAST, plan_seq))
        assert (pd.wo_total, pd.wo_done, pd.progress_pct) == (2, 1, Decimal("50.0"))


def test_param_base_date(db, make_plant):  # 06 7.18 params=['기준일']: 매개변수가 있으면 그 날을 집계한다
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        wo(s, p, "TRPD10001", "진행", first_recv_at=datetime(2027, 1, 10, 9, 0))
        plan_seq = p.plan_seq
    run_seq = _run(base_date="2027-01-15")
    with db() as s:
        assert parse_detail(s.get(SyJobRun, run_seq).mes_detail)["base_date"] == date(2027, 1, 15)
        assert s.get(RpPlanDay, (date(2027, 1, 15), plan_seq)) is not None
        assert s.scalar(select(func.count()).select_from(RpPlanDay).where(RpPlanDay.work_date == PAST)) == 0


def test_registered_steps_run_in_order_and_failure_does_not_stop(db, make_plant, steps):  # 06 7.18: 단계 등록형 — 한 단계가 실패해도 다음 단계는 돈다
    setup(db, make_plant)
    seen: list[str] = []

    def ok(ctx, day):
        seen.append(f"ok {day}")
        return {"processed": 3, "warnings": 1, "detail": "차이=2"}

    def boom(ctx, day):
        seen.append("boom")
        raise RuntimeError("색인 없음 (시험)")

    def last(ctx, day):
        seen.append("last")
        return {"detail": "감지=1"}

    register_rp_step(40, "발행본 감시", last)
    register_rp_step(20, "색인 대조", boom, fail_as="warning")  # 7.18: 경고로 남기고 다음 단계로
    register_rp_step(30, "데이터북", ok)
    run_seq = _run()
    assert seen == ["boom", "ok 2027-01-18", "last"]  # order 순서
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.mes_result) == "경고" and run.warn_count == 2 and run.error_count == 0
        info = parse_detail(run.mes_detail)
        assert [info["steps"][k][0] for k in sorted(info["steps"])] == ["집계", "색인 대조", "데이터북", "발행본 감시"]
        assert info["steps"][30][1] == {"차이": "2"} and info["steps"][40][1] == {"감지": "1"}
        assert len(info["failed"]) == 1 and "색인 대조" in info["failed"][0]


def test_failed_build_table_is_an_error_but_next_steps_run(db, make_plant, steps, monkeypatch):  # 06 7.18 1 집계: 실패하면 그 표만 실패, 다음 단계로
    setup(db, make_plant)
    monkeypatch.setattr(calc, "unit_rows", lambda snap, prows=None: (_ for _ in ()).throw(RuntimeError("호기 계산 실패")))
    register_rp_step(40, "발행본 감시", lambda ctx, day: {"detail": "감지=0"})
    run_seq = _run()
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.mes_result) == "실패" and run.error_count >= 1
        info = parse_detail(run.mes_detail)
        assert 40 in info["steps"]  # 다음 단계는 돌았다
        assert "rp_unit_day" in run.mes_detail


def test_rp_crew_day_extractor(db, make_plant, monkeypatch):  # 06 7.19 RP-CREW-DAY: 전일 실적이 있는 작업반. 수신자 작업반(POP 띠) + 반장, dedup_key = 작업반 + 기준일
    ids = setup(db, make_plant)
    monkeypatch.setattr(calc, "pp_day_summary", lambda crew_seq, d, *, session=None: {
        "result_cnt": 2 if crew_seq == ids.crew else 0, "labor_hr": Decimal("3.5"), "stop_min": 10, "open_cnt": 0, "call_open_cnt": 0,
        "call_done_cnt": 0, "proc_done_cnt": 0})
    with db() as s:
        p = plan(s, ids.plant)
        wo(s, p, "TRPE00001", "배분", start=date(2027, 1, 17))  # 시작늦음 1
        calc.rp_build(PAST, plant_seq=ids.plant, session=s)
    with db() as s, bind_session(s):
        rows = [r for r in rp_ext_crew_day(date(2027, 1, 19)) if r[1]["ref_seq"] == ids.crew]
        assert len(rows) == 1
        recipients, target, params, dedup, importance, merge = rows[0]
        assert ("C", ids.crew) in recipients and dedup == f"{ids.crew}:2027-01-18" and (importance, merge) == (None, None)
        assert target["ref_table"] == "md_crew" and target["plant_seq"] == ids.plant
        assert (params["crew_name"], params["result_cnt"], params["work_mh"], params["stop_min"], params["late_cnt"]) == (
            "시험작업반 WCRP1-A", 2, Decimal("3.5"), 10, 1)
        assert rp_ext_crew_day(date(2027, 1, 20)) == [] or all(r[1]["ref_seq"] != ids.crew for r in rp_ext_crew_day(date(2027, 1, 20)))  # 집계가 없는 날
