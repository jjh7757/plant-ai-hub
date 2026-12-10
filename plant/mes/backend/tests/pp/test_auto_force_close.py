"""03 7.9절 자동 종료(`PP.OPEN.CLOSE`)·강제 종료(`pp_force_close`, 02 중단 수신)와 7.3절 재직이 끝난 사람, 4.4절 상태는 그대로."""

from __future__ import annotations

from datetime import date

import pytest

from plant_common.codes import code

from mes.modules.md.models import MdWorker
from mes.modules.pp import services as pp
from mes.modules.pp.jobs.open_close import run_open_close

from ..wo.helpers import nt_items, recv, set_dispatched, wo_by_no
from .helpers import at, freeze, outbox, pctx, result, setup_wo, start, status_name, stop_rows, worker_rows

pytestmark = pytest.mark.usefixtures("no_hold")


def _run(db, now):
    freeze(now)
    with db() as s:
        return run_open_close(s, now)


def test_auto_close_after_shift_grace(db, pop_worker):  # 03 7.9 조업 종료 + 60분 → 종료 시각 = 조업 종료, PP-AUTO-CLOSED
    freeze(at(14))
    w = pop_worker("TPA0001")
    wo, _ = setup_wo(db, "TPA00001")
    r = start(db, wo, w)["result_seq"]
    with db() as s:
        from mes.modules.pp import result_services as rs

        rs.stop_start(r, "자재대기", pctx(w), session=s)
    assert _run(db, at(17, 59)).processed == 0  # 아직 60분 안
    res = _run(db, at(18, 0))
    assert res.processed == 1 and res.errors == 0
    x = result(db, r)
    assert x["status_name"] == "종료" and x["close_kind_name"] == "자동종료" and x["end_at"] == at(17) and x["closed_by"] is None
    assert x["good_qty"] == 0 and x["is_proc_done"] is False and x["remark"].startswith("[자동종료]")
    assert stop_rows(db, r)[0].end_kind == "자동종료" and status_name(db, wo) == "진행"  # 상태는 바꾸지 않는다
    body = outbox(db, "IF-MES-03", x["result_no"])[0]["body"]
    assert body["close_kind"] == "자동종료" and body["end_at"] == "2027-01-19T17:00:00"
    with db() as s:
        assert len(nt_items(s, "PP-AUTO-CLOSED")) >= 1


def test_night_shift_auto_close(db, pop_worker):  # 03 7.22 야간 조: 05:00 + 60분 뒤 첫 실행, 작업시간 = 530 − 휴게 60 = 470분
    freeze(at(20, 10, day=18))
    w = pop_worker("TPA0002")
    wo, _ = setup_wo(db, "TPA00002", start=date(2027, 1, 18))
    r = start(db, wo, w)["result_seq"]
    _run(db, at(6, 0, day=19))
    x = result(db, r)
    assert x["end_at"] == at(5, 0, day=19) and x["work_min"] == 470 and x["break_min"] == 60 and x["work_date"] == date(2027, 1, 18)


def test_overtime_auto_close_by_last_activity(db, pop_worker):  # 03 7.9 조업외 시작 + 12시간 → 종료 시각 = 마지막 기록 시각
    freeze(at(17, 30))
    w, b = pop_worker("TPA0003"), pop_worker("TPA0004")
    wo, _ = setup_wo(db, "TPA00003")
    r = start(db, wo, w, confirm_overtime=True)["result_seq"]
    freeze(at(18, 40))
    with db() as s:
        from mes.modules.pp import result_services as rs

        rs.worker_add(r, b, pctx(w), session=s)  # 마지막 기록
    assert _run(db, at(5, 29, day=20)).processed == 0
    _run(db, at(5, 31, day=20))
    assert result(db, r)["end_at"] == at(18, 40)


def test_inactive_worker_rows_closed(db, pop_worker):  # 03 7.3 재직이 끝난 사람의 열린 행은 다음 실행이 닫는다
    freeze(at(9))
    a, b = pop_worker("TPA0011"), pop_worker("TPA0012")
    wo, _ = setup_wo(db, "TPA00011")
    r = start(db, wo, b, workers=[{"worker_seq": b}, {"worker_seq": a}])["result_seq"]
    with db() as s:
        s.get(MdWorker, b).work_status = code("2003", "퇴직", session=s)
    _run(db, at(10))
    rows = {x.worker_seq: x for x in worker_rows(db, r)}
    assert rows[b].to_at == at(10) and rows[a].to_at is None and rows[a].is_rep
    assert result(db, r)["status_name"] == "작업중"
    with db() as s:  # 7.3: 실적이 계속 열려 있어도 행을 닫았으면 반장에게 PP-AUTO-CLOSED
        items = nt_items(s, "PP-AUTO-CLOSED")
        assert len(items) >= 1 and any(i.recipient_crew_seq for i in items) and any(i.recipient_crew_seq is None for i in items)
    _run(db, at(10, 20))  # 같은 행을 다시 닫지 않으므로 알림이 더 쌓이지 않는다
    with db() as s:
        assert len(nt_items(s, "PP-AUTO-CLOSED")) == len(items)


def test_force_close_direct(db, pop_worker):  # 03 7.9 강제 종료: 모든 작업중 실적, 시작보다 이르면 시작, 수량 0, 상태 그대로
    freeze(at(9))
    a, b = pop_worker("TPA0021"), pop_worker("TPA0022")
    wo, _ = setup_wo(db, "TPA00021")
    r1 = start(db, wo, a)["result_seq"]
    freeze(at(10))
    r2 = start(db, wo, b)["result_seq"]
    freeze(at(11))
    with db() as s:
        assert pp.pp_force_close(wo, at(9, 30), "중단 수신", session=s) == 2
    x1, x2 = result(db, r1), result(db, r2)
    assert x1["end_at"] == at(9, 30) and x2["end_at"] == at(10) and x1["close_kind_name"] == "강제종료" and "중단 수신" in x1["remark"]
    assert status_name(db, wo) == "진행"
    with db() as s:
        items = nt_items(s, "PP-FORCE-CLOSED")
        assert any(i.recipient_crew_seq for i in items) and any(i.recipient_crew_seq is None for i in items)  # 작업반 띠 + 반장


def test_force_close_via_erp_stop(db, erp_call, pop_worker):  # 03 7.9·02 7.3: IF-MES-02 중단을 실제로 넣으면 같은 트랜잭션에서 강제 종료
    freeze(at(9))
    w = pop_worker("TPA0031")
    recv(erp_call, "TPF0000001", 1, plan_no="TP-PLN-F01")
    with db() as s:
        x = wo_by_no(s, "TPF0000001")
        set_dispatched(s, x, start=date(2027, 1, 19), end=date(2027, 1, 20))
        wo = x.wo_seq
    r = start(db, wo, w)["result_seq"]
    freeze(at(10))
    recv(erp_call, "TPF0000001", 2, plan_no="TP-PLN-F01", is_stopped=True)
    x = result(db, r)
    assert x["status_name"] == "종료" and x["close_kind_name"] == "강제종료" and x["prod_qty"] == 0 and x["end_at"] == at(10)
    assert outbox(db, "IF-MES-03", x["result_no"])[0]["body"]["close_kind"] == "강제종료"
    assert status_name(db, wo) == "진행"
    with db() as s:
        w2 = wo_by_no(s, "TPF0000001")
        assert w2.is_stopped is True
    e = None
    try:
        start(db, wo, w)
    except pp.PpReject as ex:
        e = ex
    assert e is not None and e.code == "stopped"  # 중단된 작업지시는 시작하지 않는다(8.4)
