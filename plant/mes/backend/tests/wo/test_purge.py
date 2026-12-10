"""6.0절 보관 — 수신·배분·자격 확인 기록은 `wo.log_years`(10년)가 지나면 `SY.LOG.PURGE`가 지운다."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common import clock

from mes.modules.sy import job_services as js
from mes.modules.sy.job_services import run_task_now
from mes.modules.wo.models import WoAssignCheck, WoDispatchLog, WoRecvLog

from .helpers import add_assign_check, add_dispatch_log, add_recv_log, make_plan, make_wo, worker_of

NOW = datetime(2027, 1, 18, 3, 0, 0)


def test_registered(db):  # db 픽스처가 앱을 불러온다
    for t, col in (("wo_recv_log", "received_at"), ("wo_dispatch_log", "acted_at"), ("wo_assign_check", "checked_at")):
        assert js.PURGES[t].date_column == col and js.PURGES[t].env_key == "wo.log_years" and js.PURGES[t].unit == "years"


def test_purge_removes_old_rows_only(db):
    old, keep = datetime(2016, 12, 1, 9, 0), datetime(2017, 6, 1, 9, 0)  # 기준 2017-01-18
    with db() as s:
        w = make_wo(s, make_plan(s, "T-PLAN-PRG"), "T0000PRG001", "P50")
        wk = worker_of(s, "190027")
        add_recv_log(s, None, "T0000PRG001", old)
        add_recv_log(s, None, "T0000PRG002", keep)
        add_dispatch_log(s, w, "배분", old)
        add_dispatch_log(s, w, "배분", keep)
        add_assign_check(s, w, wk, old)
        add_assign_check(s, w, wk, keep)
    with clock.freeze(NOW):
        run_task_now("SY.LOG.PURGE")
    with db() as s:
        assert [r.erp_wo_no for r in s.scalars(select(WoRecvLog).where(WoRecvLog.erp_wo_no.like("T0000PRG%")))] == ["T0000PRG002"]
        assert [r.acted_at for r in s.scalars(select(WoDispatchLog))] == [keep]
        assert [r.checked_at for r in s.scalars(select(WoAssignCheck))] == [keep]
