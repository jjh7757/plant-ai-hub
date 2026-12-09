"""03 7.2절 시작 판정과 실적 시작, 7.1절 단위(실적번호·근무일·조업·생산 Lot), 4.4절 작업지시 상태 배분 → 진행."""

from __future__ import annotations

import re
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt.models import MtProdLot
from mes.modules.pp.models import PpTermWo
from mes.modules.wo.models import WoStatusHist, WoWorkorder

from .helpers import at, events, freeze, pctx, reject, result, setup_wo, start, status_name, worker_rows

pytestmark = pytest.mark.usefixtures("no_hold")


def test_start_creates_result(db, pop_worker):  # 03 7.2 순서 7~10, 7.1 실적번호·근무일, 4.4 배분 → 진행
    freeze(at(8, 10))
    w = pop_worker("TPS0001")
    wo, plan = setup_wo(db, "TPS00001")
    out = start(db, wo, w, term=None)
    assert re.fullmatch(r"WR20270119\d{4}", out["result_no"]) and out["existing"] is False and out["seq_no"] == 0
    r = result(db, out["result_seq"])
    assert r["status_name"] == "작업중" and r["start_at"] == at(8, 10) and r["work_date"] == date(2027, 1, 19)
    assert r["is_overtime"] is False and r["end_at"] is None and r["seq_no"] == 0 and r["lot_no"] == "TP-PL-TPS00001-01"
    assert [(x["worker_seq"], x["is_rep"], x["role_name"]) for x in r["workers"]] == [(w, True, "작업자")]
    assert status_name(db, wo) == "진행"
    with db() as s:
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == wo).order_by(WoStatusHist.hist_seq.desc())).first()
        assert h.result_no == out["result_no"] and h.worker_seq == w  # 02 이력에 실적번호·작업자
        wc = s.get(WoWorkorder, wo).disp_wc_seq
        assert r["wc_seq"] == wc  # 워크센터 = 02가 배분한 워크센터
        lot = s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan)).one()
        assert lot.is_default and lot.status == code("3517", "생산중", session=s)
    assert [k for k, _ in events(db, out["result_seq"])] == ["시작"]


def test_start_again_returns_existing(db, pop_worker):  # 03 7.2 순서 2: 이미 든 열린 실적이 있으면 새로 만들지 않는다
    freeze(at(9))
    w = pop_worker("TPS0002")
    wo, _ = setup_wo(db, "TPS00002")
    a = start(db, wo, w)
    b = start(db, wo, w)
    assert b["existing"] is True and b["result_seq"] == a["result_seq"]


def test_second_crew_start_keeps_progress(db, pop_worker):  # 03 4.4: 진행 중 두 번째 작업은 진행 → 진행, 열린 실적 둘(7.1)
    freeze(at(9))
    w1, w2 = pop_worker("TPS0003"), pop_worker("TPS0004")
    wo, _ = setup_wo(db, "TPS00003")
    a = start(db, wo, w1, term=None)
    b = start(db, wo, w2)
    assert a["result_seq"] != b["result_seq"] and status_name(db, wo) == "진행"
    assert int(b["result_no"][-4:]) == int(a["result_no"][-4:]) + 1  # 같은 근무일 일련번호


@pytest.mark.parametrize("prep,code_", [
    ("stopped", "stopped"), ("proc_done", "cannot_start"), ("other_crew", "cannot_start"), ("not_dispatched", "cannot_start"),
])
def test_cannot_start(db, pop_worker, prep, code_):  # 03 7.2 순서 3, 8.4: 02 wo_can_start가 막으면 아무것도 남기지 않는다
    freeze(at(9))
    w = pop_worker(f"TPC{prep[:4]}")
    wo, plan = setup_wo(db, f"TPC{prep[:6]}", status="공정완료" if prep == "proc_done" else "배분")
    with db() as s:
        x = s.get(WoWorkorder, wo)
        if prep == "stopped":
            x.is_stopped = True
        if prep == "not_dispatched":
            x.status = code("2501", "접수", session=s)
    crew = None
    if prep == "other_crew":
        from .helpers import crew_seq

        crew = crew_seq(db, "WC151-A")
    e = reject(db, "시작", pctx(w, crew=crew), {"wo_seq": wo})
    assert e.code == code_ and e.message
    with db() as s:
        assert s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan)).first() is None  # 되돌려졌다


def test_hold_wait_blocks(db, pop_worker, monkeypatch):  # 03 7.2 순서 3: 05 hold_check 대기는 사유 창(문구 그대로)
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": True, "points": [], "message": "ITP 미확정 ITP-T"})
    freeze(at(9))
    w = pop_worker("TPS0005")
    wo, _ = setup_wo(db, "TPS00005")
    e = reject(db, "시작", pctx(w), {"wo_seq": wo})
    assert e.code == "cannot_start" and e.message == "ITP 미확정 ITP-T" and e.detail["code"] == "hold_wait"


def test_overtime_needs_confirm(db, pop_worker):  # 03 7.2 순서 5: 조업외면 확인 창 → 잔업 실적(조업 NULL)
    freeze(at(18, 30))
    w = pop_worker("TPS0006")
    wo, _ = setup_wo(db, "TPS00006")
    e = reject(db, "시작", pctx(w), {"wo_seq": wo})
    assert e.code == "confirm_required" and e.detail["kind"] == "overtime"
    out = start(db, wo, w, confirm_overtime=True)
    r = result(db, out["result_seq"])
    assert r["is_overtime"] is True and r["shift_kind"] is None and r["work_date"] == date(2027, 1, 19)


def test_night_shift_work_date(db, pop_worker):  # 03 7.1 조업 하나 안: 야간 새벽 시작은 전날 근무일·야간
    freeze(at(1, 30, day=20))
    w = pop_worker("TPS0007")
    wo, _ = setup_wo(db, "TPS00007")
    out = start(db, wo, w)
    r = result(db, out["result_seq"])
    assert r["work_date"] == date(2027, 1, 19) and out["result_no"].startswith("WR20270119")
    with db() as s:
        assert r["shift_kind"] == code("1506", "야간", session=s)


def test_worker_bundle_and_busy(db, pop_worker):  # 03 7.2 순서 4, 7.3: 준비 목록, 한 사람 한 실적(확인 뒤 옮김), 재직 밖은 뺀다
    freeze(at(9))
    a, b, gone = pop_worker("TPS0011"), pop_worker("TPS0012"), pop_worker("TPS0013", work_status="퇴직")
    wo1, _ = setup_wo(db, "TPS00011")
    wo2, _ = setup_wo(db, "TPS00012")
    first = start(db, wo1, a, workers=[{"worker_seq": a}, {"worker_seq": b, "role": "보조"}])
    freeze(at(9, 30))
    e = reject(db, "시작", pctx(a), {"wo_seq": wo2, "workers": [{"worker_seq": a}, {"worker_seq": b}]})
    assert e.code == "worker_busy" and e.detail["confirmable"] is True and len(e.detail["workers"]) == 2  # 확인 창
    e = reject(db, "시작", pctx(a), {"wo_seq": wo2, "workers": [{"worker_seq": a}, {"worker_seq": b}], "confirm_move": True})
    assert e.code == "worker_busy" and e.detail["confirmable"] is False  # 둘 다 옮기면 첫 실적이 빈다(마지막 작업자)
    second = start(db, wo2, a, workers=[{"worker_seq": a}, {"worker_seq": gone}], confirm_move=True)
    assert any("재직" in x for x in second["warnings"])
    rows = worker_rows(db, first["result_seq"])
    moved = [x for x in rows if x.worker_seq == a][0]
    assert moved.to_at == at(9, 30) and moved.leave_reason == "다른 작업으로 이동"
    assert [x.worker_seq for x in rows if x.is_rep] == [b]  # 대표가 빠지면 남은 사람
    assert [x.worker_seq for x in worker_rows(db, second["result_seq"])] == [a]


def test_lot_choice_when_split(db, pop_worker):  # 03 7.2 순서 6, 7.17: 계획에 생산중 Lot이 둘 이상이면 고르는 창
    freeze(at(9))
    w = pop_worker("TPS0021")
    wo, plan = setup_wo(db, "TPS00021")
    with db() as s:
        for no, dflt in (("TP-PL-TPS00021-01", True), ("TP-PL-TPS00021-02", False)):
            s.add(MtProdLot(lot_no=no, plant_seq=s.get(WoWorkorder, wo).plant_seq, plan_seq=plan, item_seq=s.get(WoWorkorder, wo).item_seq,
                            qty=1, is_default=dflt, status=code("3517", "생산중", session=s)))
    e = reject(db, "시작", pctx(w), {"wo_seq": wo})
    assert e.code == "confirm_required" and e.detail["kind"] == "lot" and len(e.detail["lots"]) == 2
    out = start(db, wo, w, prod_lot_seq=e.detail["lots"][1]["prod_lot_seq"])
    assert result(db, out["result_seq"])["lot_no"] == "TP-PL-TPS00021-02"


def test_term_wo_remembered(db, pop_worker, pop_terminal):  # 03 5.1 규칙 ①: 단말이 마지막으로 고른 작업지시
    freeze(at(9))
    w = pop_worker("TPS0031")
    t = pop_terminal("WC150-A")
    wo, _ = setup_wo(db, "TPS00031")
    start(db, wo, w, term=t.term_seq)
    with db() as s:
        assert s.get(PpTermWo, t.term_seq).wo_seq == wo
