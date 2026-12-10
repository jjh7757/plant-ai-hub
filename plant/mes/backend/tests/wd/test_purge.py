"""04 6.0절 보관 — 기록 테이블은 `wd.log_years`(10년)가 지나면 `SY.LOG.PURGE`가 지운다. 이음·용접 기록·WPQ·차지는 지우지 않는다."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.ht.models import HtChargeLog
from mes.modules.sy import job_services as js
from mes.modules.sy.job_services import run_task_now
from mes.modules.wd.models import WdJointHist, WdQualHist, WdWeldEdit

NOW = datetime(2027, 1, 18, 3, 0, 0)
OLD, KEEP = datetime(2016, 12, 1, 9, 0), datetime(2017, 6, 1, 9, 0)  # 기준 2017-01-18(10년 전)


def test_registered(db):
    for t in ("wd_qual_hist", "wd_joint_hist", "wd_weld_edit", "ht_charge_log"):
        sp = js.PURGES[t]
        assert sp.date_column == "at" and sp.env_key == "wd.log_years" and sp.unit == "years"
    for t in ("wd_joint", "wd_weld", "wd_wpq", "ht_charge", "wd_weld_pass"):  # 데이터북이 가리키는 행은 지우지 않는다
        assert t not in js.PURGES


def test_purge_removes_old_rows_only(db):
    with db() as s:
        for when in (OLD, KEEP):
            tag = f"TWDP {when:%Y}"
            s.add(WdQualHist(welder_seq=1, process=code("4501", "GTAW", session=s), event=code("4516", "판정변경", session=s), reason=tag, at=when))
            s.add(WdJointHist(joint_seq=1, event=code("4521", "등록", session=s), src="배치", detail=tag, at=when))
            s.add(WdWeldEdit(table_name="wd_weld", row_seq=1, action="정정", changes="{}", reason=tag, at=when))
            s.add(HtChargeLog(charge_seq=1, event=code("4524", "계획", session=s), detail=tag, at=when))
    with clock.freeze(NOW):
        run_task_now("SY.LOG.PURGE")
    with db() as s:
        assert [x.reason for x in s.scalars(select(WdQualHist).where(WdQualHist.reason.like("TWDP %")))] == ["TWDP 2017"]
        assert [x.detail for x in s.scalars(select(WdJointHist).where(WdJointHist.detail.like("TWDP %")))] == ["TWDP 2017"]
        assert [x.reason for x in s.scalars(select(WdWeldEdit).where(WdWeldEdit.reason.like("TWDP %")))] == ["TWDP 2017"]
        assert [x.detail for x in s.scalars(select(HtChargeLog).where(HtChargeLog.detail.like("TWDP %")))] == ["TWDP 2017"]
