"""03 7.8절 정정·취소·시작취소·추가(누가 언제, 통지 순번, 공정완료 되돌림, 묶인 기록, 투입 되돌림), 7.10절 반장 확인과 정정."""

from __future__ import annotations

from datetime import date

import pytest

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp

from ..wo.helpers import principal
from .helpers import (FOREMAN, at, events, freeze, outbox, pctx, reject, result, save, setup_wo, start, status_name, worker_seq)

from .scr import quiet_panels  # noqa: E402,F401  04·05 패널이 공정완료를 막지 않게

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")


def _closed(db, emp, wo_no, *, proc_done=False, last=False, foreman=None):
    freeze(at(8))
    w = emp
    wo, plan = setup_wo(db, wo_no, proc="P70" if last else "P50", last=last)
    r = start(db, wo, w)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(foreman or w), {"result_seq": r, "is_proc_done": proc_done})
    return wo, r


def test_self_edit_same_day(db, pop_worker):  # 03 7.8 정정: 본인·같은 근무일·확인 전, 같은 실적번호로 순번 +1, 확인 풀림
    w = pop_worker("TPE0001")
    wo, r = _closed(db, w, "TPE00001")
    freeze(at(11))
    assert reject(db, "정정", pctx(w), {"result_seq": r, "end_at": at(9, 30)}).code == "need_reason"
    out = save(db, "정정", pctx(w), {"result_seq": r, "end_at": at(9, 30).isoformat(), "reason": "늦게 누름"})
    x = result(db, r)
    assert out["seq_no"] == 2 and x["end_at"] == at(9, 30) and x["work_min"] == 90
    rows = outbox(db, "IF-MES-03", x["result_no"], states=("대기", "취소"))
    assert [(o["seq_no"], o["state"]) for o in rows] == [(1, "취소"), (2, "대기")]  # 옛 건은 01이 취소, 새 건이 최신 전체
    assert [k for k, _ in events(db, r)][-1] == "정정"


def test_edit_needs_foreman(db, pop_worker):  # 03 7.8 누가 언제: 남의 실적·확인 뒤는 반장(PP.EDIT.CREW 또는 반장 확인)
    w, other = pop_worker("TPE0011"), pop_worker("TPE0012")
    wo, r = _closed(db, w, "TPE00011")
    freeze(at(11))
    e = reject(db, "정정", pctx(other), {"result_seq": r, "reason": "x"})
    assert e.code == "need_foreman" and e.detail == {"func_cd": "PP.EDIT.CREW", "ref": f"result:{r}"}
    fm = worker_seq(db, FOREMAN)
    with db() as s:
        rs.confirm_results([r], pctx(fm), session=s)
    assert result(db, r)["confirmed_by"] == fm
    assert reject(db, "정정", pctx(w), {"result_seq": r, "reason": "x"}).code == "need_foreman"  # 확인 뒤에는 본인도
    save(db, "정정", pctx(w, confirm_worker_seq=fm), {"result_seq": r, "reason": "반장 확인"})  # 반장 PIN 확인
    assert result(db, r)["confirmed_by"] is None  # 7.10: 정정되면 확인이 풀린다
    save(db, "정정", pctx(fm), {"result_seq": r, "reason": "반장 직접"})


def test_self_edit_window(db, pop_worker):  # 03 7.8 근무일 + pp.self_edit_days(0)를 지나면 반장
    w = pop_worker("TPE0021")
    wo, r = _closed(db, w, "TPE00021")
    freeze(at(9, day=20))
    assert reject(db, "정정", pctx(w), {"result_seq": r, "reason": "다음 날"}).code == "need_foreman"


def test_edit_workers_removed_get_zero(db, pop_worker):  # 03 7.8 공수: 정정으로 빠진 사람은 같은 키로 0
    a, b = pop_worker("TPE0031"), pop_worker("TPE0032")
    freeze(at(8))
    wo, _ = setup_wo(db, "TPE00031")
    r = start(db, wo, a, workers=[{"worker_seq": a}, {"worker_seq": b}])["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(a), {"result_seq": r})
    no = result(db, r)["result_no"]
    save(db, "정정", pctx(a), {"result_seq": r, "reason": "b는 오지 않음", "workers": [{"worker_seq": a, "is_rep": True}]})
    rows = {o["body"]["emp_no"]: o["body"] for o in outbox(db, "IF-MES-04", no)}
    assert rows["TPE0032"]["work_min"] == 0 and rows["TPE0032"]["labor_hr"] == "0" and rows["TPE0031"]["result_seq_no"] == 2
    assert result(db, r)["worker_cnt"] == 1


def test_edit_overlap_rejected_on_pop(db, pop_worker):  # 03 7.8 시각 겹침: POP에서는 막는다
    a = pop_worker("TPE0041")
    wo, r1 = _closed(db, a, "TPE00041")
    freeze(at(10, 30))
    r2 = start(db, wo, a)["result_seq"]
    freeze(at(11))
    save(db, "종료", pctx(a), {"result_seq": r2})
    e = reject(db, "정정", pctx(a), {"result_seq": r2, "start_at": at(9, 30).isoformat(), "reason": "앞당김"})
    assert e.code == "worker_busy" and e.detail["overlaps"]


def test_proc_done_off_and_cancel(db, pop_worker):  # 03 7.8 공정완료를 끔 → 공정완료 → 진행, 대상취소, Lot 생산중
    fm = pop_worker("TPE0051", groups=("FOREMAN",))
    wo, r = _closed(db, fm, "TPE00051", proc_done=True, last=True)
    assert status_name(db, wo) == "공정완료"
    no = result(db, r)["result_no"]
    save(db, "정정", pctx(fm, confirm_worker_seq=worker_seq(db, FOREMAN)), {"result_seq": r, "is_proc_done": False, "reason": "RT 남음"})
    assert status_name(db, wo) == "진행" and result(db, r)["good_qty"] == 0
    t = outbox(db, "IF-MES-05", no, states=("대기", "취소"))
    assert [o["body"]["target_kind"] for o in t] == ["대상", "대상취소"]
    kinds = [k for k, _ in events(db, r)]
    assert "공정완료취소" in kinds


def test_cancel_closed_result(db, pop_worker):  # 03 7.8 취소: 반장, 취소 통지(순번 +1, 취소 여부), 0건이면 진행 → 배분
    w = pop_worker("TPE0061")
    wo, r = _closed(db, w, "TPE00061")
    freeze(at(11))
    assert reject(db, "취소", pctx(w), {"result_seq": r, "reason": "x"}).code == "need_foreman"
    fm = worker_seq(db, FOREMAN)
    assert reject(db, "취소", pctx(fm), {"result_seq": r}).code == "need_reason"
    save(db, "취소", pctx(fm), {"result_seq": r, "reason": "잘못 시작"})
    x = result(db, r)
    assert x["status_name"] == "취소" and x["seq_no"] == 2 and x["cancel_reason"] == "잘못 시작"
    body = outbox(db, "IF-MES-03", x["result_no"])[-1]["body"]
    assert body["is_canceled"] is True and body["seq_no"] == 2
    assert status_name(db, wo) == "배분"
    assert outbox(db, "IF-MES-04", x["result_no"], states=("대기",)) and len(outbox(db, "IF-MES-04", x["result_no"])) == 1  # 04는 다시 보내지 않음


def test_cancel_proc_done_result(db, pop_worker):  # 03 7.8 취소: 공정완료 실적이면 공정완료 → 진행(→ 실적 0건이면 배분)
    fm = pop_worker("TPE0062", groups=("FOREMAN",))
    wo, r = _closed(db, fm, "TPE00062", proc_done=True)
    save(db, "취소", pctx(fm, confirm_worker_seq=worker_seq(db, FOREMAN)), {"result_seq": r, "reason": "x"})
    assert status_name(db, wo) == "배분"


def test_cancel_blocked_by_linked(db, pop_worker, monkeypatch):  # 03 7.8 묶인 기록: 패널 linked_count ≥ 1이면 막는다(8.4)
    w = pop_worker("TPE0071")
    wo, r = _closed(db, w, "TPE00071")
    saved = dict(pp.PANELS)
    try:
        class Fake:
            state = staticmethod(lambda ctx: {})
            on_close = staticmethod(lambda ctx: None)
            linked_count = staticmethod(lambda result_seq: 3 if result_seq == r else 0)

        pp.PANELS.pop("WD_WELD", None)
        pp.pop_panel("WD_WELD", "작업조건", "04")(Fake)
        e = reject(db, "취소", pctx(worker_seq(db, FOREMAN)), {"result_seq": r, "reason": "x"})
        assert e.code == "linked_records" and e.detail["linked"][0]["count"] == 3
    finally:
        pp.PANELS.clear()
        pp.PANELS.update(saved)


def test_start_cancel(db, pop_worker):  # 03 7.8 시작취소: 30분 안 본인, 그 뒤 반장, 순번 0(보내지 않음), 0건이면 배분
    w = pop_worker("TPE0081")
    freeze(at(8))
    wo, _ = setup_wo(db, "TPE00081")
    r = start(db, wo, w)["result_seq"]
    freeze(at(8, 20))
    out = save(db, "시작취소", pctx(w), {"result_seq": r})
    assert out["seq_no"] == 0 and result(db, r)["status_name"] == "취소" and status_name(db, wo) == "배분"
    assert outbox(db, "IF-MES-03", result(db, r)["result_no"]) == []
    r2 = start(db, wo, w)["result_seq"]
    freeze(at(9))
    assert reject(db, "시작취소", pctx(w), {"result_seq": r2}).code == "need_foreman"
    save(db, "시작취소", pctx(worker_seq(db, FOREMAN)), {"result_seq": r2})
    assert result(db, r2)["result_no"] != result(db, r)["result_no"]  # 번호를 다시 쓰지 않는다


def test_add_from_screen(db, pop_worker):  # 03 7.8 추가(03-03): 바로 종료, 경로 관리화면, 배분 → 진행, 송신은 종료와 같다
    w = pop_worker("TPE0091")
    freeze(at(18))
    wo, _ = setup_wo(db, "TPE00091")
    with db() as s:
        p = principal(s)  # 설치 관리자
        out = pp.pp_save_result("추가", {"src_kind": "관리화면", "principal": p}, {
            "wo_seq": wo, "start_at": at(13).isoformat(), "end_at": at(15).isoformat(), "workers": [{"worker_seq": w}], "reason": "단말 고장"},
            session=s)
    x = result(db, out["result_seq"])
    assert x["status_name"] == "종료" and x["src_kind"] == "관리화면" and x["term_seq"] is None and x["work_min"] == 120
    assert x["work_date"] == date(2027, 1, 19) and status_name(db, wo) == "진행" and out["seq_no"] == 1
    e = reject(db, "추가", {"src_kind": "관리화면", "principal": None, "worker_seq": w}, {"wo_seq": wo, "reason": "x"})
    assert e.code == "forbidden"  # 작업자에게 PP.EDIT.ADMIN이 없다


def test_done_wo_only_prodctl_on_screen(db, pop_worker):  # 03 7.8 작업지시가 완료인 실적: POP은 막고, 관리 화면 생산관리만 확인 창 뒤
    from plant_common.codes import code

    from mes.modules.wo.models import WoWorkorder

    w = pop_worker("TPE0101")
    wo, r = _closed(db, w, "TPE00101")
    with db() as s:
        s.get(WoWorkorder, wo).status = code("2501", "완료", session=s)
    assert reject(db, "정정", pctx(worker_seq(db, FOREMAN)), {"result_seq": r, "reason": "x"}).code == "forbidden"
    with db() as s:
        p = principal(s)
    e = reject(db, "정정", {"src_kind": "관리화면", "principal": p}, {"result_seq": r, "reason": "x"})
    assert e.code == "confirm_required" and e.detail["kind"] == "done"
    save(db, "정정", {"src_kind": "관리화면", "principal": p}, {"result_seq": r, "reason": "x", "confirm_done": True})


def test_confirm_and_undo(db, pop_worker):  # 03 7.10 반장 확인·확인 취소, 작업이력 반장확인, 자기 작업반만
    w = pop_worker("TPE0111")
    wo, r = _closed(db, w, "TPE00111")
    fm = worker_seq(db, FOREMAN)
    with db() as s:
        assert rs.confirm_results([r], pctx(fm), session=s)["count"] == 1
        assert rs.confirm_results([r], pctx(fm), session=s)["count"] == 0
        rs.confirm_results([r], pctx(fm), undo=True, session=s)
    assert result(db, r)["confirmed_at"] is None
    other_fm = pop_worker("TPE0112", groups=("FOREMAN",))
    with db() as s:
        with pytest.raises(rs.PpReject) as e:
            rs.confirm_results([r], pctx(other_fm), session=s)
    assert e.value.code == "forbidden"
    assert [k for k, _ in events(db)].count("반장확인") == 1


def test_edit_keeps_proc_done_rechecks_qty(db, pop_worker):  # 03 7.8·7.6 #5·7.1: 이미 공정완료인 실적의 수량을 고치면 정정 뒤 값으로 다시 본다
    fm = pop_worker("TPE0121", groups=("FOREMAN",))
    wo, r = _closed(db, fm, "TPE00121", proc_done=True, last=True)
    ok = pctx(fm, confirm_worker_seq=worker_seq(db, FOREMAN))
    e = reject(db, "정정", ok, {"result_seq": r, "good_qty": "0", "reason": "잘못 고침"})  # 단품: 양품은 지시수량 기준
    assert e.code == "bad_qty"
    assert result(db, r)["good_qty"] == 1 and status_name(db, wo) == "공정완료"
    e = reject(db, "정정", ok, {"result_seq": r, "good_qty": "2", "reason": "넘침"})
    assert e.code == "bad_qty" and result(db, r)["prod_qty"] == 1
    save(db, "정정", ok, {"result_seq": r, "end_at": at(9, 30).isoformat(), "reason": "시각만"})  # 수량이 안 바뀐 정정은 그대로 된다
    assert result(db, r)["is_proc_done"] is True


def test_edit_fifo_proc_done_qty_below_plan_rejected(db, pop_worker):  # 03 7.6 #5: 선입선출에서 양품이 모자라면 공정완료를 유지할 수 없다
    from .helpers import set_output_kind

    set_output_kind(db, "선입선출")
    fm = pop_worker("TPE0122", groups=("FOREMAN",))
    freeze(at(8))
    wo, _ = setup_wo(db, "TPE00122", qty="5")
    r = start(db, wo, fm)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r, "good_qty": "5", "is_proc_done": True})
    ok = pctx(fm, confirm_worker_seq=worker_seq(db, FOREMAN))
    e = reject(db, "정정", ok, {"result_seq": r, "good_qty": "3", "reason": "수량 정정"})
    assert e.code == "proc_done_blocked" and "모자랍니다" in e.message and status_name(db, wo) == "공정완료"
    save(db, "정정", ok, {"result_seq": r, "good_qty": "3", "is_proc_done": False, "reason": "공정완료를 끄고 수량 정정"})
    x = result(db, r)
    assert x["good_qty"] == 3 and x["is_proc_done"] is False and status_name(db, wo) == "진행"


def test_done_wo_cancel_and_edit_rules(db, pop_worker):  # 03 7.8: 작업지시가 완료인 실적의 정정·취소는 생산관리만, 확인 창 뒤 상태는 두고 통지만(02 done_by_erp)
    from plant_common.codes import code

    from mes.modules.wo.models import WoWorkorder

    fm = pop_worker("TPE0131", groups=("FOREMAN",))
    wo, r = _closed(db, fm, "TPE00131", proc_done=True)
    with db() as s:
        s.get(WoWorkorder, wo).status = code("2501", "완료", session=s)
        p = principal(s)
    no = result(db, r)["result_no"]
    ok = pctx(fm, confirm_worker_seq=worker_seq(db, FOREMAN))
    assert reject(db, "취소", ok, {"result_seq": r, "reason": "x"}).code == "forbidden"  # POP은 막는다
    admin = {"src_kind": "관리화면", "principal": p}
    e = reject(db, "취소", admin, {"result_seq": r, "reason": "x"})
    assert e.code == "confirm_required" and e.detail["kind"] == "done"
    out = save(db, "정정", admin, {"result_seq": r, "is_proc_done": False, "reason": "RT 재검", "confirm_done": True})
    assert any("ERP 완료" in w for w in out["warnings"]) and status_name(db, wo) == "완료"  # 상태는 두고 통지만
    assert result(db, r)["is_proc_done"] is False
    save(db, "취소", admin, {"result_seq": r, "reason": "중복", "confirm_done": True})
    assert status_name(db, wo) == "완료" and result(db, r)["status_name"] == "취소"
    assert [o["seq_no"] for o in outbox(db, "IF-MES-03", no, states=("대기", "취소"))][-1] >= 3


def test_start_cancel_blocked_by_input(db, pop_worker):  # 03 7.8 시작취소: 투입이 있으면 막는다(linked_records), 투입을 취소하면 된다
    from mes.modules.mt import input_services as mi
    from mes.modules.mt.services import mt_input_add

    from ..mt.util import receive_tag

    fm = worker_seq(db, FOREMAN)
    freeze(at(8))
    wo, _ = setup_wo(db, "TPE00141", pjt_no="HRS-260302-001", unit_no="2")
    r = start(db, wo, fm)["result_seq"]
    _i, t, _n = receive_tag(db, "TOE0000141", qty="5", worker=fm)
    with db() as s:
        seq = mt_input_add(r, {"tag_seq": t}, "1", {"worker_seq": fm}, session=s)
    freeze(at(8, 10))
    e = reject(db, "시작취소", pctx(fm), {"result_seq": r})
    assert e.code == "linked_records" and any(d["panel_cd"] == "MT_INPUT" for d in e.detail["linked"])
    assert result(db, r)["status_name"] == "작업중"
    with db() as s:
        mi.input_cancel(seq, "잘못 읽음", {"worker_seq": fm}, session=s)
    save(db, "시작취소", pctx(fm), {"result_seq": r})
    assert result(db, r)["status_name"] == "취소"


def test_add_follows_start_checks(db, pop_worker, monkeypatch):  # 03 7.8 추가: 7.2절의 3(wo_can_start 전체, 공정완료 작업지시는 수량 0만)·4(재직 밖은 넣지 않음)
    from datetime import date

    from plant_common.codes import code

    from mes.modules.md.models import MdWorker
    from mes.modules.qi import services as qi_s

    w, gone = pop_worker("TPE0151"), pop_worker("TPE0152")
    with db() as s:
        s.get(MdWorker, gone).contract_to = date(2027, 1, 1)  # 계약기간이 끝난 사람
    freeze(at(18))
    wo, _ = setup_wo(db, "TPE00151")
    with db() as s:
        p = principal(s)
    adm = {"src_kind": "관리화면", "principal": p}
    body = {"wo_seq": wo, "start_at": at(13).isoformat(), "end_at": at(15).isoformat(), "reason": "단말 고장"}
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": True, "points": [], "message": "H포인트 대기"})
    e = reject(db, "추가", adm, {**body, "workers": [{"worker_seq": w}]})  # 02 hold_wait: 시작과 같이 막는다
    assert e.code == "cannot_start" and e.detail["code"] == "hold_wait"
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    assert reject(db, "추가", adm, {**body, "workers": [{"worker_seq": gone}]}).code == "no_worker"
    out = save(db, "추가", adm, {**body, "workers": [{"worker_seq": w}, {"worker_seq": gone}]})
    assert any("재직·계약기간 밖" in m for m in out["warnings"]) and result(db, out["result_seq"])["worker_cnt"] == 1
    # 공정완료 작업지시: wo_can_start의 proc_done은 통과, 수량은 0만
    with db() as s:
        from mes.modules.wo.models import WoWorkorder

        s.get(WoWorkorder, wo).status = code("2501", "공정완료", session=s)
    assert reject(db, "추가", adm, {**body, "workers": [{"worker_seq": w}], "good_qty": "1"}).code == "bad_qty"
    save(db, "추가", adm, {**body, "workers": [{"worker_seq": w}]})
