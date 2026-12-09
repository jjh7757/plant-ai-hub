"""03 7.7절 실적 종료 저장(`pp_save_result('종료')`), 7.1절 수량 규칙, 4.4절 진행 → 공정완료, 7.17절 생산 Lot 완성, 시연 사례 0003."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from mes.modules.md.models import MdDefectType
from mes.modules.mt.models import MtProdLot
from mes.modules.pp import services as pp

from .helpers import (FOREMAN, at, events, freeze, outbox, pctx, reject, result, save, set_output_kind, setup_wo, start, status_name,
                      worker_seq)

from .scr import quiet_panels  # noqa: E402,F401  04·05 패널이 공정완료를 막지 않게

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")


@pytest.fixture()
def clean_panels():
    saved = dict(pp.PANELS)
    yield
    pp.PANELS.clear()
    pp.PANELS.update(saved)


def _defect(db) -> str:
    with db() as s:
        return s.scalars(select(MdDefectType)).first().defect_type_cd


def test_close_zero_qty(db, pop_worker):  # 03 7.7 순서 1·4·5·8·9·11, 7.1 수량 0 실적
    freeze(at(8))
    w = pop_worker("TPR0001")
    wo, _ = setup_wo(db, "TPR00001")
    r = start(db, wo, w)["result_seq"]
    freeze(at(11, 30))
    out = save(db, "종료", pctx(w), {"result_seq": r})
    assert out["seq_no"] == 1
    x = result(db, r)
    assert x["status_name"] == "종료" and x["close_kind_name"] == "정상" and x["closed_by"] == w and x["end_at"] == at(11, 30)
    assert (x["prod_qty"], x["good_qty"], x["bad_qty"], x["is_proc_done"]) == (0, 0, 0, False) and x["work_min"] == 210
    assert x["workers"][0]["to_at"] == at(11, 30)
    assert status_name(db, wo) == "진행"
    assert [k for k, _ in events(db, r)] == ["시작", "종료"]
    assert len(outbox(db, "IF-MES-03", x["result_no"])) == 1 and len(outbox(db, "IF-MES-04", x["result_no"])) == 1
    e = reject(db, "종료", pctx(w), {"result_seq": r})
    assert e.code == "not_open"  # 순서 1: 다른 단말이 먼저 종료


def test_end_time_window(db, pop_worker):  # 03 7.7 순서 3, 5.7: 시작 이후·지금 이전·지금 − 30분 이후
    freeze(at(8))
    w = pop_worker("TPR0002")
    wo, _ = setup_wo(db, "TPR00002")
    r = start(db, wo, w)["result_seq"]
    freeze(at(10))
    for bad in (at(9, 20), at(10, 5), at(7, 59)):
        assert reject(db, "종료", pctx(w), {"result_seq": r, "end_at": bad.isoformat()}).code == "time_invalid"
    save(db, "종료", pctx(w), {"result_seq": r, "end_at": "2027-01-19T09:40:00"})
    assert result(db, r)["end_at"] == at(9, 40)


def test_stopped_wo_rejects_close(db, pop_worker):  # 03 7.7 순서 2, 8.4: 중단된 작업지시의 실적 저장
    from mes.modules.wo.models import WoWorkorder

    freeze(at(9))
    w = pop_worker("TPR0003")
    wo, _ = setup_wo(db, "TPR00003")
    r = start(db, wo, w)["result_seq"]
    with db() as s:
        s.get(WoWorkorder, wo).is_stopped = True
    assert reject(db, "종료", pctx(w), {"result_seq": r}).code == "stopped"


def test_single_qty_locked(db, pop_worker):  # 03 7.1·5.7 산출유형 단품: 공정완료 없이 수량을 넣을 수 없다
    freeze(at(9))
    w = pop_worker("TPR0004")
    wo, _ = setup_wo(db, "TPR00004")
    r = start(db, wo, w)["result_seq"]
    assert reject(db, "종료", pctx(w), {"result_seq": r, "good_qty": "1"}).code == "bad_qty"


def test_proc_done_good_and_lot(db, pop_worker):  # 03 7.7 순서 6·10, 4.4 진행 → 공정완료, 7.17 마지막 공정 → 완성·생산입고 대상
    freeze(at(13))
    fm = pop_worker("TPR0011", groups=("FOREMAN",))
    wo, plan = setup_wo(db, "TPR00011", proc="P70", last=True)
    r = start(db, wo, fm)["result_seq"]
    freeze(at(15))
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    x = result(db, r)
    assert (x["good_qty"], x["prod_qty"], x["is_proc_done"]) == (1, 1, True)
    assert status_name(db, wo) == "공정완료"
    with db() as s:
        lot = s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan)).one()
        assert lot.done_result_seq == r and lot.done_at == at(15) and lot.in_target_seq_no == 1
        from plant_common.codes import code_name

        assert code_name(lot.status) == "완성"
    t = outbox(db, "IF-MES-05", x["result_no"])
    assert len(t) == 1 and t[0]["path"].endswith("prod-in-targets") and t[0]["body"]["target_kind"] == "대상"
    assert [k for k, _ in events(db, r)][-2:] == ["종료", "공정완료"]


def test_rework_and_not_last_no_target(db, pop_worker):  # 03 7.17: 재작업지시·마지막 공정이 아니면 생산입고 대상 없음
    freeze(at(9))
    fm = pop_worker("TPR0012", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPR00012", proc="P70", last=True, work_kind="재작업")
    wo2, _ = setup_wo(db, "TPR00013", proc="P50")
    for w in (wo, wo2):
        r = start(db, w, fm)["result_seq"]
        save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    assert outbox(db, "IF-MES-05", "WR") == []


def test_bad_needs_defect_and_scraps_lot(db, pop_worker):  # 03 7.1 불량의 뜻, 5.7 [불량등록] 불량유형 필수, 7.17 폐기
    freeze(at(9))
    fm = pop_worker("TPR0021", groups=("FOREMAN",))
    wo, plan = setup_wo(db, "TPR00021", proc="P70", last=True)
    r = start(db, wo, fm)["result_seq"]
    e = reject(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "bad_qty": "1"})
    assert e.code == "bad_qty" and "불량유형" in e.message
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "bad_qty": "1", "defect_type_cd": _defect(db)})
    x = result(db, r)
    assert (x["good_qty"], x["bad_qty"], x["prod_qty"]) == (0, 1, 1) and x["defect_type_seq"]
    with db() as s:
        from plant_common.codes import code_name

        assert code_name(s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan)).one().status) == "폐기"
    assert outbox(db, "IF-MES-05", x["result_no"]) == []


def test_fifo_output_kind(db, pop_worker):  # 03 7.1 산출유형 선입선출: 실적마다 양품·불량, 누계 ≤ 지시수량
    set_output_kind(db, "선입선출")
    freeze(at(9))
    w = pop_worker("TPR0031")
    wo, _ = setup_wo(db, "TPR00031", qty="5")
    r1 = start(db, wo, w)["result_seq"]
    save(db, "종료", pctx(w), {"result_seq": r1, "good_qty": "3"})
    r2 = start(db, wo, w)["result_seq"]
    assert reject(db, "종료", pctx(w), {"result_seq": r2, "good_qty": "3"}).code == "bad_qty"
    save(db, "종료", pctx(w), {"result_seq": r2, "good_qty": "2"})
    assert result(db, r2)["good_qty"] == 2 and status_name(db, wo) == "진행"


def test_panel_on_close_blocks(db, pop_worker, clean_panels):  # 03 7.7 순서 7, 5.2: on_close의 block이면 거절(아무것도 남지 않음)
    freeze(at(9))
    w = pop_worker("TPR0041")
    wo, _ = setup_wo(db, "TPR00041")

    class Fake:
        state = staticmethod(lambda ctx: {"can_save": True, "can_proc_done": True})
        on_close = staticmethod(lambda ctx: {"block": True, "messages": ["진행 중 패스를 마치십시오"]})
        linked_count = staticmethod(lambda r: 0)

    pp.PANELS.pop("WD_WELD", None)
    pp.pop_panel("WD_WELD", "작업조건", "04")(Fake)
    r = start(db, wo, w)["result_seq"]
    e = reject(db, "종료", pctx(w), {"result_seq": r})
    assert e.code == "panel_blocked" and e.message == "진행 중 패스를 마치십시오"
    assert result(db, r)["status_name"] == "작업중" and outbox(db, "IF-MES-03", "WR") == []


def test_demo_0003_weld_case(db, pop_worker, pop_login, weld_done):  # 03 7.22 시연 0003: 하루 실적 수량 0 + 공수 → 마지막 날 반장 공정완료
    fm, ext = worker_seq(db, FOREMAN), worker_seq(db, "X250031")
    wo, _ = setup_wo(db, "TP0003WELD", proc="P50", start=date(2027, 1, 14))
    freeze(at(8, 5, day=14))
    r1 = start(db, wo, fm, workers=[{"worker_seq": fm, "role": "용접사"}])["result_seq"]
    freeze(at(12, day=14))
    save(db, "종료", pctx(fm), {"result_seq": r1})
    weld_done({"done": False, "welded": 59, "total": 60, "pending_joints": ["HPEV-CW-060"], "message": "용접 안 된 이음 1개"})
    freeze(at(13, day=16))
    r2 = start(db, wo, fm, workers=[{"worker_seq": fm, "role": "용접사"}, {"worker_seq": ext, "role": "보조"}])["result_seq"]
    freeze(at(17, day=16))
    from mes.modules.pp import result_services as rs

    with db() as s:
        rs.worker_remove(r2, ext, pctx(fm), reason="퇴근", session=s)
    freeze(at(17, 20, day=16))
    assert reject(db, "종료", pctx(fm), {"result_seq": r2, "is_proc_done": True}).code == "proc_done_blocked"
    weld_done({"done": True, "welded": 60, "total": 60, "pending_joints": [], "message": ""})
    save(db, "종료", pctx(fm), {"result_seq": r2, "is_proc_done": True})
    assert status_name(db, wo) == "공정완료"
    x1, x2 = result(db, r1), result(db, r2)
    assert (x1["good_qty"], x1["work_min"], x1["labor_hr"]) == (0, 235, Decimal("3.91667"))
    body = outbox(db, "IF-MES-03", x2["result_no"])[0]["body"]
    assert body == {"result_no": x2["result_no"], "seq_no": 1, "is_canceled": False, "wo_no": "TP0003WELD", "proc_cd": "P50", "wc_cd": "WC150",
                    "work_date": "2027-01-16", "prod_qty": "1", "good_qty": "1", "bad_qty": "0", "defect_type_cd": None,
                    "lot_no": "TP-PL-TP0003WELD-01", "rep_emp_no": FOREMAN, "start_at": "2027-01-16T13:00:00", "end_at": "2027-01-16T17:20:00",
                    "work_min": 260, "worker_cnt": 2, "labor_hr": "8.33333", "is_proc_done": True, "close_kind": "정상"}
    labor = {o["body"]["emp_no"]: o["body"] for o in outbox(db, "IF-MES-04", x2["result_no"])}
    assert (labor[FOREMAN]["work_min"], labor[FOREMAN]["labor_hr"]) == (260, "4.33333")
    assert (labor["X250031"]["work_min"], labor["X250031"]["labor_hr"], labor["X250031"]["result_seq_no"]) == (240, "4", 1)
    assert outbox(db, "IF-MES-05", x2["result_no"]) == []  # 0003은 마지막 공정이 아니다


def test_single_proc_done_qty_fixed_by_server(db, pop_worker):  # 03 7.1 단품 공정완료: 양품 = 지시수량(앞 누계 뺀 값), 폐기면 불량(양품 0). 넘침·모자람은 서버가 거절
    freeze(at(9))
    fm = pop_worker("TPR0031", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPR00031")
    r = start(db, wo, fm)["result_seq"]
    over = reject(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "good_qty": "2"})
    assert over.code == "bad_qty" and "단품" in over.message
    assert reject(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "good_qty": "0"}).code == "bad_qty"  # 모자람
    assert reject(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "good_qty": "1", "bad_qty": "1",
                                          "defect_type_cd": _defect(db)}).code == "bad_qty"  # 양품과 불량을 함께
    assert reject(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "bad_qty": "2",
                                          "defect_type_cd": _defect(db)}).code == "bad_qty"  # 폐기 불량이 지시수량을 넘음
    assert result(db, r)["status_name"] == "작업중"
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "good_qty": "1"})  # 지시수량 그대로는 된다
    x = result(db, r)
    assert (x["good_qty"], x["bad_qty"], x["prod_qty"]) == (1, 0, 1)


def test_single_scrap_with_bad_one(db, pop_worker):  # 03 7.1 불량의 뜻: 폐기된 단품은 양품 0 + 불량 1 + 불량유형
    freeze(at(9))
    fm = pop_worker("TPR0032", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPR00032")
    r = start(db, wo, fm)["result_seq"]
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True, "good_qty": "0", "bad_qty": "1", "defect_type_cd": _defect(db)})
    x = result(db, r)
    assert (x["good_qty"], x["bad_qty"], x["prod_qty"]) == (0, 1, 1)
