"""03 6.0절 보관 — 기록 테이블(`pp_event`·`pp_result_hist`·`mt_issue_log`)은 `pp.log_years`(10년)가 지나면 `SY.LOG.PURGE`가 지운다.
실적·투입·식별표·피스는 지우지 않는다."""

from __future__ import annotations

from datetime import datetime

import pytest
from plant_common import clock
from plant_common.codes import code
from sqlalchemy import select

from mes.modules.mt.models import MtIssueLog
from mes.modules.pp.models import PpEvent, PpResult, PpResultHist
from mes.modules.sy import job_services as js
from mes.modules.sy.job_services import run_task_now

from .helpers import at, freeze, pctx, save, setup_wo, start

from .scr import quiet_panels  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")
NOW = datetime(2027, 1, 18, 3, 0, 0)


def test_registered(db):  # db 픽스처가 앱을 불러온다
    for t, col in (("pp_event", "occurred_at"), ("pp_result_hist", "occurred_at"), ("mt_issue_log", "received_at")):
        assert js.PURGES[t].date_column == col and js.PURGES[t].env_key == "pp.log_years" and js.PURGES[t].unit == "years"
    for t in ("pp_result", "pp_stop", "mt_input", "mt_idtag", "mt_piece"):  # 데이터북이 가리키는 행은 지우지 않는다
        assert t not in js.PURGES


def test_purge_removes_old_rows_only(db, pop_worker):
    old, keep = datetime(2016, 12, 1, 9, 0), datetime(2017, 6, 1, 9, 0)  # 기준 2017-01-18(10년 전은 2017-01-18)
    w = pop_worker("TPG0001")
    freeze(at(8))
    wo, _ = setup_wo(db, "TPG00001")
    r = start(db, wo, w)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(w), {"result_seq": r})
    with db() as s:
        res = s.get(PpResult, r)
        for when in (old, keep):
            s.add(PpEvent(occurred_at=when, plant_seq=res.plant_seq, crew_seq=res.crew_seq, src_kind="POP", event_kind=code("3503", "시작", session=s),
                          detail=f"TPG {when:%Y}"))
            s.add(PpResultHist(result_seq=r, seq_no=1, act=code("3503", "종료", session=s), before_json="{}", after_json="{}", src_kind="POP",
                               occurred_at=when, reason=f"TPG {when:%Y}"))
            s.add(MtIssueLog(request_id="T" * 36, erp_out_no=f"TPG{when:%Y}", erp_out_serl=1, seq_no=1, out_kind=code("3510", "출고", session=s),
                             result="반영", received_at=when))
    with clock.freeze(NOW):
        run_task_now("SY.LOG.PURGE")
    with db() as s:
        assert [e.detail for e in s.scalars(select(PpEvent).where(PpEvent.detail.like("TPG %")))] == ["TPG 2017"]
        assert [h.reason for h in s.scalars(select(PpResultHist).where(PpResultHist.reason.like("TPG %")))] == ["TPG 2017"]
        assert [x.erp_out_no for x in s.scalars(select(MtIssueLog).where(MtIssueLog.erp_out_no.like("TPG%")))] == ["TPG2017"]
        assert s.get(PpResult, r) is not None  # 실적 행은 그대로
