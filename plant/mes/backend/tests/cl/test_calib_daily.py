"""05 7.18 `CL.CALIB.DAILY`와 일일 알림 `CL-DUE`의 대상 추출 `cl_ext_due`(7.19)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.cl import calib_services as cs
from mes.modules.cl.jobs.calib_daily import cl_ext_due
from mes.modules.md.models import MdCrew
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.nt.services import EXTRACTORS, nt_daily
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun

from ..md.helpers import grant_plants, make_crew, make_wc
from .helpers import add_use, make_calib, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")


def test_job_registered_with_prereq(db):  # 4.5·7.18: @job('CL.CALIB.DAILY', prereq=['SY.MD.CHECK'])와 seed의 예약(05:10)
    assert "CL.CALIB.DAILY" in JOBS and JOBS["CL.CALIB.DAILY"].prereq == ("SY.MD.CHECK",)
    assert EXTRACTORS["CL-DUE"] is cl_ext_due
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "CL.CALIB.DAILY")).one()
        assert (j.run_time.hour, j.run_time.minute) == (5, 10)


def test_job_run_updates_states_and_reports(db, make_plant):  # 7.18: 실행 기록에 계측기 수, 만료임박·만료로 바뀐 수를 남긴다. 알림은 넣지 않는다
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-J1", cycle=1)
        make_calib(s, "TG-J1", date(2027, 1, 1))  # 차기 1/31: 오늘(1/18)은 만료임박
        make_gauge(s, p, "TG-J2", cycle=12)
        make_calib(s, "TG-J2", date(2027, 1, 5))
        make_gauge(s, p, "TG-J3", cycle=1)
        make_calib(s, "TG-J3", date(2026, 11, 1))
    run_seq = run_task_now("CL.CALIB.DAILY")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.mes_result, session=s) in ("성공", "경고") and run.processed_count >= 3
        assert "계측기" in run.mes_detail and "바뀐 것" in run.mes_detail
        g = cs.gauge_get("TG-J1", session=s)
        assert code_name(g.valid_state, session=s) == "만료임박"
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "CL-DUE")).one()
        assert s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)).first() is None  # 알림은 NT.DAILY가 뽑는다


def test_job_reports_expired_today_with_last_use(db, make_plant):  # 7.16: 오늘 만료가 된 계측기는 어제까지의 마지막 사용을 남긴다
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-J4", cycle=1)
        make_calib(s, "TG-J4", date(2026, 12, 10))  # 차기 2027-01-09
        add_use(s, "TG-J4", date(2027, 1, 8))
        cs.calib_daily(date(2027, 1, 1), session=s)  # 만료임박
    run_seq = run_task_now("CL.CALIB.DAILY")  # 오늘 1/18: 만료
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert "TG-J4(마지막 사용 2027-01-08)" in run.mes_detail and run.warn_count >= 1


def _due_gauge(s, p, no, calib, cycle, **kw):
    g = make_gauge(s, p, no, cycle=cycle, **kw)
    make_calib(s, no, calib)
    return g


def _items(s, rule_cd, **kw):
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))


def test_ext_due_days_and_recipients(db, make_plant, make_user):  # 7.19 CL-DUE: 만료임박(바뀐 날·7일 전)·만료(바뀐 날), 품질책임자·검사원·위치 작업반 반장
    p = make_plant("TP1")
    qa, ins, lead, other = make_user("tcq", ["QAMGR"]), make_user("tci", ["INSPECTOR"]), make_user("tcl", []), make_user("tco", ["QAMGR"], plant="TP2")
    for u in (qa, ins, lead):
        grant_plants(db, u.worker_seq, r=[p])
    wc = make_wc(db, p, "TWCCL")
    crew = make_crew(db, p, wc, "TCCL-A")
    with db() as s:
        s.get(MdCrew, crew).leader_worker_seq = lead.worker_seq
        _due_gauge(s, p, "TG-E1", date(2027, 1, 1), 2, wc_seq=wc)  # 차기 2027-02-28 (2/28 − 30일 = 1/29)
        due = cs.gauge_get("TG-E1", session=s).due_date
        assert due == date(2027, 2, 28)
    from datetime import timedelta

    soon, soon7, exp = ("soon", "만료임박"), ("soon7", "만료임박"), ("exp", "만료")
    # 구간으로 본다(기준일이 정확히 그날일 필요 없음): 만료임박 구간 = 차기 교정일 − 30일 이후, 7일 전 이후는 7일 전 단계, 차기 교정일 다음 날부터 만료
    expect = {due - timedelta(days=30): soon, due - timedelta(days=15): soon, due - timedelta(days=8): soon, due - timedelta(days=7): soon7,
              due: soon7, due + timedelta(days=1): exp, due + timedelta(days=9): exp}
    for day in (due - timedelta(days=31), due - timedelta(days=90)):
        with db() as s:
            from plant_common.db.engine import bind_session

            with bind_session(s):
                assert cl_ext_due(day) == [], day
    for day, (stage, state) in expect.items():
        with db() as s:
            from plant_common.db.engine import bind_session

            with bind_session(s):
                rows = cl_ext_due(day)
            assert len(rows) == 1, day
            recips, target, params, dedup, imp, _ = rows[0]
            users = {r[1] for r in recips}
            assert users == {qa.user_seq, ins.user_seq, lead.user_seq} and other.user_seq not in users  # 다른 공장의 품질책임자는 받지 않는다
            assert params["state"] == state and dedup == f"TG-E1:{due.isoformat()}:{stage}" and (imp == "높음") == (state == "만료")
            assert target["ref_table"] == "cl_gauge"


def test_ext_due_catches_skipped_day_and_does_not_repeat(db, make_plant, make_user):  # 7.18: 매일 작업이 하루 못 돌아도 한 번 나가고, 다음 날 또 나가지 않는다
    from datetime import timedelta

    p = make_plant("TP1")
    qa = make_user("tcq5", ["QAMGR"])
    grant_plants(db, qa.worker_seq, r=[p])
    with db() as s:
        g = _due_gauge(s, p, "TG-E6", date(2027, 1, 1), 2)
        due = g.due_date

        def mine():
            return sorted((i for i in _items(s, "CL-DUE") if i.recipient_user_seq == qa.user_seq and "TG-E6" in i.message), key=lambda i: i.item_seq)

        nt_daily(due - timedelta(days=31), session=s)
        assert mine() == []
        nt_daily(due - timedelta(days=29), session=s)  # 만료임박이 된 날(−30)을 건너뜀 → 다음 날 한 번
        assert len(mine()) == 1
        nt_daily(due - timedelta(days=28), session=s)
        nt_daily(due - timedelta(days=10), session=s)
        assert len(mine()) == 1  # 다시 나가지 않는다
        nt_daily(due - timedelta(days=6), session=s)  # 7일 전 날(−7)을 건너뜀 → 다음 날 한 번
        nt_daily(due - timedelta(days=5), session=s)
        assert len(mine()) == 2
        nt_daily(due + timedelta(days=3), session=s)  # 만료 다음 날(+1)을 건너뜀
        nt_daily(due + timedelta(days=4), session=s)
        nt_daily(due + timedelta(days=4), session=s)
        assert len(mine()) == 3 and mine()[-1].message.endswith("(만료)")


def test_ext_due_skips_unvalidated_and_stopped(db, make_plant, make_user):  # 미교정·불합격·사용중지는 교정 만료 알림이 아니다
    p = make_plant("TP1")
    qa = make_user("tcq2", ["QAMGR"])
    grant_plants(db, qa.worker_seq, r=[p])
    from plant_common.db.engine import bind_session

    with db() as s:
        make_gauge(s, p, "TG-E2")  # 교정 기록 없음
        g = make_gauge(s, p, "TG-E3", cycle=1)
        make_calib(s, "TG-E3", date(2027, 1, 1), judge="불합격")
        g2 = _due_gauge(s, p, "TG-E4", date(2027, 1, 1), 1)
        cs.gauge_set_status(g2.gauge_seq, "사용중지", session=s)
        with bind_session(s):
            for d in (date(2027, 1, 2), date(2027, 1, 24), date(2027, 2, 1), date(2027, 2, 24), date(2027, 3, 3)):
                assert [r for r in cl_ext_due(d) if r[2]["gauge_no"] in ("TG-E2", "TG-E3", "TG-E4")] == []


def test_nt_daily_creates_cl_due_item_once(db, make_plant, make_user):  # NT.DAILY가 추출 처리로 알림을 넣고, 같은 날 다시 돌려도 한 번
    p = make_plant("TP1")
    qa = make_user("tcq3", ["QAMGR"])
    grant_plants(db, qa.worker_seq, r=[p])
    with db() as s:
        _due_gauge(s, p, "TG-E5", date(2026, 12, 20), 1)  # 차기 2027-01-19 → 만료 1/20, 만료임박 30일 전은 지났고 7일 전은 1/12
        nt_daily(date(2027, 1, 12), session=s)
        nt_daily(date(2027, 1, 12), session=s)
        mine = [i for i in _items(s, "CL-DUE") if i.recipient_user_seq == qa.user_seq]
        assert len(mine) == 1 and "TG-E5" in mine[0].message and "만료임박" in mine[0].message
        nt_daily(date(2027, 1, 20), session=s)
        mine = [i for i in _items(s, "CL-DUE") if i.recipient_user_seq == qa.user_seq]
        assert len(mine) == 2 and "만료" in mine[-1].message
