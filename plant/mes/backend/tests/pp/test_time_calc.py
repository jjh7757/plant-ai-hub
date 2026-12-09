"""03 7.4절 작업시간·공수 계산: 휴게·정지 빼기(겹친 부분은 한 번만), 사람별 구간, 인원 × 시간이 아닌 사람별 합, 반올림."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from mes.modules.pp import result_services as rs

from .helpers import at, freeze, pctx, result, save, setup_wo, start, stop_rows, worker_rows

pytestmark = pytest.mark.usefixtures("no_hold")


def test_window_net_pure():  # 03 7.4: 정지 중 휴게와 겹친 부분은 정지에서 뺀다
    b = [(datetime(2027, 1, 19, 12), datetime(2027, 1, 19, 13))]
    st = [(datetime(2027, 1, 19, 11, 30), datetime(2027, 1, 19, 12, 30))]
    brk, stp, work = rs.window_net(datetime(2027, 1, 19, 8), datetime(2027, 1, 19, 17), b, st)
    assert (brk, stp, work) == (3600, 1800, 9 * 3600 - 3600 - 1800)
    assert rs.mins(89) == 1 and rs.mins(90) == 2 and rs.mins(29) == 0  # 초 → 분 반올림


def test_break_and_stop_subtracted(db, pop_worker):  # 03 7.4 작업시간 = 종료 − 시작 − 휴게 − 정지
    freeze(at(11))
    a = pop_worker("TPT0001")
    wo, _ = setup_wo(db, "TPT00001")
    r = start(db, wo, a)["result_seq"]
    freeze(at(11, 40))
    with db() as s:
        rs.stop_start(r, "크레인·운반 대기", pctx(a), session=s)
    freeze(at(12, 20))
    with db() as s:
        p = s.scalars(rs.select(rs.PpStop).where(rs.PpStop.result_seq == r)).one()
        rs.stop_end(p.stop_seq, pctx(a), session=s)
    freeze(at(14))
    save(db, "종료", pctx(a), {"result_seq": r})
    x = result(db, r)
    # 180분 − 휴게 60 − 정지(40분 중 휴게와 겹친 20분 뺀 20분) = 100분
    assert (x["break_min"], x["stop_min"], x["work_min"], x["worker_cnt"]) == (60, 20, 100, 1)
    assert x["labor_hr"] == Decimal("1.66667") and stop_rows(db, r)[0].stop_min == 20


def test_worked_break_keeps_break(db, pop_worker):  # 03 7.4 ☐휴게 중에도 작업함 → 휴게 0
    freeze(at(11))
    a = pop_worker("TPT0002")
    wo, _ = setup_wo(db, "TPT00002")
    r = start(db, wo, a)["result_seq"]
    freeze(at(14))
    save(db, "종료", pctx(a), {"result_seq": r, "worked_break": True})
    x = result(db, r)
    assert x["break_min"] == 0 and x["work_min"] == 180 and x["worked_break"] is True


def test_person_windows_not_count_times_time(db, pop_worker):  # 03 7.22 WR202701140005: 240분·2명·6.0시간(8.0이 아님)
    freeze(at(13, day=14))
    a, b = pop_worker("TPT0011"), pop_worker("TPT0012")
    wo, _ = setup_wo(db, "TPT00011")
    r = start(db, wo, a, workers=[{"worker_seq": a}, {"worker_seq": b, "role": "보조"}])["result_seq"]
    freeze(at(15, day=14))
    with db() as s:
        rs.worker_remove(r, b, pctx(a), reason="자재 정리", session=s)
    freeze(at(17, day=14))
    save(db, "종료", pctx(a), {"result_seq": r})
    x = result(db, r)
    assert (x["work_min"], x["worker_cnt"], x["labor_hr"]) == (240, 2, Decimal("6.00000"))
    rows = {w.worker_seq: w for w in worker_rows(db, r)}
    assert (rows[a].work_min, rows[a].labor_hr, rows[b].work_min, rows[b].labor_hr) == (240, Decimal("4.00000"), 120, Decimal("2.00000"))


def test_overtime_has_no_break(db, pop_worker):  # 03 7.4 휴게: 조업외 실적은 0
    freeze(at(17, 30))
    a = pop_worker("TPT0021")
    wo, _ = setup_wo(db, "TPT00021")
    r = start(db, wo, a, confirm_overtime=True)["result_seq"]
    freeze(at(19, 0))
    save(db, "종료", pctx(a), {"result_seq": r})
    x = result(db, r)
    assert x["break_min"] == 0 and x["work_min"] == 90
