"""예약 작업 `WD.WATCH`(04 4.7·7.16절): ① 노출 한도 지난 불출 → 한도초과 + WD-CONS-OVER ② 실적이 끝났는데 남은 진행 패스 → 미완."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.pp.models import PpResult
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdConsIssue, WdWeldPass

from .helpers import actor, fake_inputs, fitup_body, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


def test_registered_interval(db):  # 4.7: 간격 10분, 선행 없음
    assert "WD.WATCH" in JOBS and JOBS["WD.WATCH"].prereq == ()
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "WD.WATCH")).one()
        assert j.interval_min == 10


def test_watch_runs_both_steps(db, pop_worker, weld_env, monkeypatch, make_user):  # 7.16 WD.WATCH ①②
    sc = weld_scene(db, pop_worker, "W1", n_joints=1)
    r = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
        iss = s.get(WdConsIssue, sc.issue_seq)
        iss.limit_at = datetime(2027, 1, 19, 8, 30)  # 노출 한도
        res = s.get(PpResult, r)  # 패널 on_close를 거치지 않고 끝난 실적(실패 흉내)
        res.status, res.end_at = code("3501", "종료", session=s), datetime(2027, 1, 19, 8, 40)
    u = make_user("tw_watch", groups=["SYSADMIN"], plant="P1").user_seq
    with clock.freeze(datetime(2027, 1, 19, 9, 0)):
        run_seq = run_task_now("WD.WATCH", manual_by=u)
    with db() as s:
        assert code_name(s.get(WdConsIssue, sc.issue_seq).status) == "한도초과"
        pp_ = s.get(WdWeldPass, p["pass_seq"])
        assert code_name(pp_.status) == "미완" and pp_.end_at == datetime(2027, 1, 19, 8, 40)
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-CONS-OVER")).one()
        assert s.scalars(select(NtItem).where(NtItem.rule_seq == rule)).first() is not None
        run = s.get(SyJobRun, run_seq)
        assert "한도초과 1건" in run.mes_detail and "미완으로 닫은 패스 1건" in run.mes_detail
