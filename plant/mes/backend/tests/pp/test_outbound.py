"""03 7.18절 송신 쌓기와 9.3~9.6절 항목: IF-MES-03(순번)·04(실적 순번)·06((실적, 자재, Lot)마다 합, 0 수량)·05 생산입고 대상, 송신 순서 03 → 04 → 06 → 05."""

from __future__ import annotations

import json

import pytest

from mes.modules.ifm.services import dispatch_due
from mes.modules.mt import input_services as mi
from mes.modules.mt.services import mt_input_add

from ..mt.util import receive_tag
from .helpers import FOREMAN, at, freeze, outbox, pctx, result, save, setup_wo, start, worker_seq

from .scr import quiet_panels  # noqa: E402,F401  04·05 패널이 공정완료를 막지 않게

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")

PJT = dict(pjt_no="HRS-260302-001", unit_no="2")  # 시험 출고 통지(mt/util)와 같은 프로젝트·호기


def _prep(db, wo_no, *, last=True):
    freeze(at(8))
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, wo_no, proc="P70" if last else "P50", last=last, **PJT)
    _i1, t1, n1 = receive_tag(db, f"TO{wo_no[-6:]}1", qty="10", lot="TL-OB-LOT1", worker=fm)
    _i2, t2, n2 = receive_tag(db, f"TO{wo_no[-6:]}2", qty="4", lot="TL-OB-LOT2", worker=fm)
    r = start(db, wo, fm)["result_seq"]
    return fm, wo, r, (t1, n1), (t2, n2)


def _input(db, r, src, qty, w):
    with db() as s:
        return mt_input_add(r, src, qty, {"worker_seq": w}, session=s)


def test_payloads_and_merge(db):  # 03 7.18 종료: 03 순번 1, 04 사람마다(실적 순번), 06 (자재, LotNo)마다 합, 05 대상
    fm, wo, r, (t1, n1), (t2, n2) = _prep(db, "TPB000001")
    _input(db, r, {"tag_seq": t1}, "3", fm)
    _input(db, r, {"tag_seq": t1}, "2", fm)
    _input(db, r, {"tag_seq": t2}, "4", fm)
    assert outbox(db, "IF-MES-06", "WR") == []  # 작업중이면 종료 때 함께
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    no = result(db, r)["result_no"]
    ins = {o["body"]["lot_no"]: o for o in outbox(db, "IF-MES-06", no)}
    a = ins["TL-OB-LOT1"]
    assert a["if_key"] == f"{no}|RM-TB-213T22-3840|TL-OB-LOT1" and a["seq_no"] == 1
    assert {k: a["body"][k] for k in ("result_no", "wo_no", "item_no", "input_qty", "unit_cd", "heat_no", "ref_text", "seq_no")} == {
        "result_no": no, "wo_no": "TPB000001", "item_no": "RM-TB-213T22-3840", "input_qty": "5", "unit_cd": "M", "heat_no": "T-HEAT-A1",
        "ref_text": n1, "seq_no": 1}
    assert ins["TL-OB-LOT2"]["body"]["input_qty"] == "4"
    lab = outbox(db, "IF-MES-04", no)[0]
    assert lab["if_key"] == f"{no}|{FOREMAN}" and set(lab["body"]) == {"result_no", "wo_no", "emp_no", "work_min", "worker_cnt", "labor_hr",
                                                                      "result_seq_no"}
    tgt = outbox(db, "IF-MES-05", no)[0]
    assert tgt["body"] == {"result_no": no, "seq_no": 1, "target_kind": "대상", "wo_no": "TPB000001", "item_no": tgt["body"]["item_no"],
                           "good_qty": "1", "lot_no": "TP-PL-TPB000001-01", "pjt_no": "HRS-260302-001", "unit_no": "2",
                           "proc_done_at": "2027-01-19T10:00:00"}


def test_input_after_close_and_cancel_zero(db):  # 03 7.16·7.18: 종료된 실적에 투입 → 바로 06, 투입 취소 → 같은 키로 남은 합(0)
    fm, wo, r, (t1, _n1), _ = _prep(db, "TPB000002", last=False)
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r})
    no = result(db, r)["result_no"]
    assert outbox(db, "IF-MES-06", no) == []  # 투입이 없으면 보내지 않는다
    seq = _input(db, r, {"tag_seq": t1}, "2", fm)
    assert [o["body"]["input_qty"] for o in outbox(db, "IF-MES-06", no)] == ["2"]
    with db() as s:
        mi.input_cancel(seq, "잘못 투입", {"worker_seq": fm}, session=s)
    rows = outbox(db, "IF-MES-06", no, states=("대기", "취소"))
    assert [(o["seq_no"], o["body"]["input_qty"], o["state"]) for o in rows] == [(1, "2", "취소"), (2, "0", "대기")]


def test_cancel_sends_only_03(db):  # 03 7.18 취소: 03 순번 +1·취소 여부, 04·06은 다시 보내지 않는다(ERP가 되돌림), 05는 대상취소
    fm, wo, r, (t1, _n1), _ = _prep(db, "TPB000003")
    _input(db, r, {"tag_seq": t1}, "1", fm)
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    no = result(db, r)["result_no"]
    n04, n06 = len(outbox(db, "IF-MES-04", no)), len(outbox(db, "IF-MES-06", no))
    save(db, "취소", pctx(fm), {"result_seq": r, "reason": "시험"})
    assert len(outbox(db, "IF-MES-04", no)) == n04 and len(outbox(db, "IF-MES-06", no)) == n06
    assert outbox(db, "IF-MES-03", no)[-1]["body"]["is_canceled"] is True
    assert outbox(db, "IF-MES-05", no)[-1]["body"]["target_kind"] == "대상취소"


def test_send_order(db, erp_mock):  # 03 7.18, 01 7.13: 한 실행 안의 송신 순서 03 → 04 → 06 → 05
    seen = erp_mock()
    fm, wo, r, (t1, _n1), _ = _prep(db, "TPB000004")
    _input(db, r, {"tag_seq": t1}, "1", fm)
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    dispatch_due()
    paths = [q.url.path.rsplit("/", 1)[-1] for q in seen if "/mes/" in q.url.path and "material-ids" not in q.url.path]
    assert paths == ["work-results", "labor", "material-inputs", "prod-in-targets"]
    body = json.loads(seen[[q.url.path.endswith("work-results") for q in seen].index(True)].content)
    assert body["result_no"] == result(db, r)["result_no"] and body["seq_no"] == 1
    assert outbox(db, "IF-MES-03", body["result_no"], states=("성공",))
