"""03 4.8·7.21절 예약 작업(`PP.OPEN.CLOSE`·`PP.WATCH`)과 7.20절 일일 알림 추출(`PP-UNCONFIRMED`)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from mes.modules.nt.services import EXTRACTORS
from mes.modules.pp import result_services as rs
from mes.modules.pp.jobs.watch import run_watch
from mes.modules.sy.job_services import run_task_now
from mes.modules.sy.models import SyJobRun

from ..wo.helpers import nt_items
from .helpers import FOREMAN, at, freeze, pctx, result, save, setup_wo, start, stop_rows, worker_seq

pytestmark = pytest.mark.usefixtures("no_hold")


def test_open_close_job_registered(db, pop_worker):  # 03 4.8: PP.OPEN.CLOSE가 등록되어 예약 실행기로 돈다(실행 기록에 건수)
    freeze(at(14))
    w = pop_worker("TPJ0001")
    wo, _ = setup_wo(db, "TPJ00001")
    r = start(db, wo, w)["result_seq"]
    freeze(at(18, 10))
    run_seq = run_task_now("PP.OPEN.CLOSE")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.processed_count == 1 and run.error_count == 0
    assert result(db, r)["close_kind_name"] == "자동종료"


def test_watch_long_stop(db, pop_worker):  # 03 7.5·7.21 긴 정지: 60분 넘은 정지마다 한 번 PP-STOP-LONG
    freeze(at(9))
    w = pop_worker("TPJ0011")
    wo, _ = setup_wo(db, "TPJ00011")
    r = start(db, wo, w)["result_seq"]
    with db() as s:
        rs.stop_start(r, "공구·장비 고장", pctx(w), session=s)
    with db() as s:
        assert run_watch(s, at(9, 59)).processed == 0
    with db() as s:
        assert run_watch(s, at(10, 0)).processed == 1
    with db() as s:
        assert run_watch(s, at(10, 5)).processed == 0
        assert nt_items(s, "PP-STOP-LONG")
    assert stop_rows(db, r)[0].long_alerted is True
    assert run_task_now("PP.WATCH")  # 등록 확인


def test_unconfirmed_extractor(db, pop_worker):  # 03 7.10·7.20 PP-UNCONFIRMED: 어제 이전 근무일의 미확인 실적, 작업반 + 근무일마다
    freeze(at(9))
    w = pop_worker("TPJ0021")
    wo, _ = setup_wo(db, "TPJ00021")
    r = start(db, wo, w)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(w), {"result_seq": r})
    fn = EXTRACTORS["PP-UNCONFIRMED"]
    with db():
        assert [x for x in fn(date(2027, 1, 19)) if x[3].endswith("2027-01-19")] == []  # 기준일 당일은 아니다
    with db():
        rows = [x for x in fn(date(2027, 1, 20)) if x[3] == "WC150-A:2027-01-19"]
    assert len(rows) == 1 and rows[0][2]["n"] >= 1 and rows[0][0][0][0] == "U"
    with db() as s:
        rs.confirm_results([r], pctx(worker_seq(db, FOREMAN)), session=s)
    with db():
        rows = [x for x in fn(date(2027, 1, 20)) if x[3] == "WC150-A:2027-01-19"]
    assert rows == []  # 확인하면 대상이 아니다
