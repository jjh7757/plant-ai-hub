"""IF-MES-02 작업지시 받는 처리(02 7.1~7.3절, 9.3절). 본문은 ERP의 실제 모양(`helpers.erp_body`). 03·04는 monkeypatch 가짜."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.ifm.models import IfOutbox
from mes.modules.ifm.services import state_cd
from mes.modules.pp import services as pp_s
from mes.modules.wo.models import WoAssign, WoPlan, WoRecvLog, WoStatusHist

from .helpers import erp_body, make_assign, nt_items, recv, send_wo, set_dispatched, status_of, wo_by_no, worker_of


def _logs(s, wo_no):
    return list(s.scalars(select(WoRecvLog).where(WoRecvLog.erp_wo_no == wo_no).order_by(WoRecvLog.recv_seq)))


def _hist(s, w):
    return [code_name(h.event_kind) for h in s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)
                                                      .order_by(WoStatusHist.hist_seq))]


def _no_results(monkeypatch, exists_for: set[int] = frozenset(), last="WR-T-1"):
    def fake(wo_seq, *, session=None):
        ex = wo_seq in exists_for
        return {"exists": ex, "count": int(ex), "has_proc_done": False, "last_result_no": last if ex else None,
                "last_work_date": None}

    monkeypatch.setattr(pp_s, "result_exists", fake)


# ---------------------------------------------------------------- 7.1 받는 순서, 7.2 새 작업지시


def test_create_new_workorder_and_plan(erp_call, db):  # 02 7.1 ⑦⑨⑩, 7.2 없음+작성 → 접수
    r = recv(erp_call, "T00000001")
    body = r.json()
    assert body["result"] == "ok" and body["processed"] == 1 and body["held"] == 0 and body["errors"] == []
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert code_name(w.status) == "접수" and code_name(w.erp_status) == "작성" and w.is_stopped is False
        assert w.step_no == 10 and w.rework_step is None and code_name(w.work_kind) == "생산계획"
        assert w.wo_qty == Decimal("1") and w.unit_cd == "EA" and w.erp_work_date == date(2027, 1, 20)
        assert w.sec_grade == code("1511", "대외비") and w.data_origin == code("1512", "자사") and w.last_seq_no == 1
        p = s.get(WoPlan, w.plan_seq)
        assert p.erp_plan_no == "T-PLN-0001" and p.wbs_no == "4.5.3" and p.unit_due_date == date(2027, 6, 30)
        assert p.cust_name == "청솔에너지(주)" and p.drawing_no == "D-HRS260302-HPEV-001" and p.sec_grade == w.sec_grade
        lg = _logs(s, "T00000001")[0]
        assert lg.recv_kinds == "작성" and code_name(lg.result) == "반영" and lg.http_status == 200
        assert "생산계획 T-PLN-0001 새로 만듦" in lg.message and lg.wo_seq == w.wo_seq
        assert _hist(s, w) == ["수신작성"]
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)).one()
        assert h.src_kind == "수신" and h.from_status is None and h.to_status == w.status
        assert [i.merge_key for i in nt_items(s, "WO-RECEIVED")] and nt_items(s, "WO-RECEIVED")[0].merge_key == "PLAN:T-PLN-0001"


def test_second_workorder_same_plan_warns_different_values(erp_call, db):  # 02 7.1 ⑦: 같은 계획의 다른 값이면 경고, 덮어씀
    recv(erp_call, "T00000001")
    r = recv(erp_call, "T00000002", proc_cd="P70", step_no=20, is_last_proc=True, wc_cd="WC170", drawing_no="D-T-OTHER",
             sec_grade=4)
    assert "생산계획 값 다름 도면번호" in r.json()["warnings"]
    with db() as s:
        p = s.get(WoPlan, wo_by_no(s, "T00000002").plan_seq)
        assert p.drawing_no == "D-T-OTHER" and p.sec_grade == code("1511", "통제기술")  # 등급은 그 계획 작업지시들 중 가장 높은 것
        assert len(list(s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == "T-PLN-0001")))) == 1


@pytest.mark.parametrize("change,msg", [
    ({"step_no": None}, "step_no"), ({"status": "보류"}, "status"), ({"wo_qty": "abc"}, "wo_qty"),
    ({"work_date": "2027/01/20"}, "work_date"), ({"work_kind": "6011999"}, "work_kind"), ({"sec_grade": 9}, "sec_grade"),
    ({"is_stopped": "maybe"}, "is_stopped"), ({"plan_no": ""}, "plan_no"),
])
def test_invalid_body_422_and_rejection_log(erp_call, db, change, msg):  # 02 7.1 ①, 6.5 거부 기록은 따로 짧은 트랜잭션
    body = erp_body("T00000009")
    body.update(change)
    r = send_wo(erp_call, body)
    assert r.status_code == 422 and r.json()["code"] == "invalid_body" and msg in r.json()["message"]
    with db() as s:
        assert wo_by_no(s, "T00000009") is None
        lg = _logs(s, "T00000009")
        assert len(lg) == 1 and code_name(lg[0].result) == "거부" and lg[0].http_status == 422 and lg[0].err_code == "invalid_body"


def test_rework_without_step_is_valid_but_waits_for_if_mes_08(erp_call, db):  # 02 7.1 ①(재작업은 순서 없음) ④ 재작업 먼저 옴
    r = send_wo(erp_call, erp_body("T00000091", work_kind="재작업", step_no=None))
    assert r.status_code == 200 and r.json()["held"] == 1
    with db() as s:
        assert wo_by_no(s, "T00000091") is None
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02", IfOutbox.if_key == "T00000091")).one()
        assert ob.state == state_cd("보류") and ob.hold_reason == "작업지시 없음 T00000091"
        assert code_name(_logs(s, "T00000091")[0].result) == "보류"


def test_seq_filter_skips_old_notice(erp_call, db):  # 02 7.1 ⑤ if_seq_ok
    recv(erp_call, "T00000001", 2, wo_qty="2")
    r = recv(erp_call, "T00000001", 1, wo_qty="5")
    assert r.json()["skipped"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert wo_by_no(s, "T00000001").wo_qty == Decimal("2")
        lg = _logs(s, "T00000001")[-1]
        assert code_name(lg.result) == "무시" and "이미 처리한 통지 순번 1" in lg.message


@pytest.mark.parametrize("change,reason", [
    ({"biz_unit_cd": "TPX9"}, "기준정보 대기 사업단위 TPX9"), ({"item_no": "TW-WO-NOITEM"}, "기준정보 대기 품목 TW-WO-NOITEM"),
    ({"proc_cd": "TP99"}, "기준정보 대기 공정 TP99"), ({"routing_cd": "TRT"}, "기준정보 대기 공정흐름유형 TRT 01"),
    ({"wc_cd": "TWC99"}, "기준정보 대기 워크센터 TWC99"),
])
def test_master_missing_is_held_with_reason(erp_call, db, change, reason):  # 02 7.1 ② 처음 없는 것에서 보류, 200 held
    r = send_wo(erp_call, erp_body("T00000003", **change))
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert wo_by_no(s, "T00000003") is None
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_key == "T00000003")).one()
        assert ob.hold_reason == reason and ob.state == state_cd("보류")
        lg = _logs(s, "T00000003")[0]
        assert code_name(lg.result) == "보류" and lg.message == reason


def test_held_then_released_when_master_arrives(erp_call, db):  # 02 7.1 ②: 01 md_receive가 같은 사유로 풀고 다시 처리
    from tests.md.recv_util import run_dispatch, send

    r = send_wo(erp_call, erp_body("T00000004", item_no="TW-WO-IT1"))
    assert r.json()["held"] == 1
    item = {"item_no": "TW-WO-IT1", "item_name": "시험 품목", "spec": "규격", "asset_name": "반제품", "class_s": None,
            "base_unit_cd": "EA", "proc_type": {"code": code("1107", "사내제작"), "name": "사내제작"}, "is_lot": True, "material": None, "drawing_no": None, "drawing_url": None,
            "item_status": {"code": code("1105", "사용"), "name": "사용"}, "pjt_no": None, "pjt_item_kind": {"code": code("1114", "재료자원품목"), "name": "재료자원품목"}, "unit_order": 0,
            "sec_grade": 3, "data_origin": 1, "changed_at": "2026-12-09T10:20:30"}
    ri = send(erp_call, "items", item)
    assert ri.status_code == 200, ri.text
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02", IfOutbox.if_key == "T00000004")).one()
        assert ob.state == state_cd("대기")
    run_dispatch()
    with db() as s:
        assert status_of(s, "T00000004") == "접수"
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02", IfOutbox.if_key == "T00000004")).one()
        assert ob.state == state_cd("성공")
        assert [code_name(x.result) for x in _logs(s, "T00000004")] == ["보류", "반영"]  # 보류 기록 + 재처리 반영 기록


def test_routing_step_mismatch_warns(erp_call, db):  # 02 7.1 ③
    r = recv(erp_call, "T00000005", step_no=30)
    assert "공정흐름 순서 불일치 CWELD 01 순서 30" in r.json()["warnings"]
    with db() as s:
        assert code_name(_logs(s, "T00000005")[0].result) == "경고"


# ---------------------------------------------------------------- 7.2 값 비교와 상태 반영


def test_value_change_after_dispatch(erp_call, db):  # 02 7.2: 값 칸 → 변경, 배분 값은 건드리지 않음, WO-CHANGED
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"))
    r = recv(erp_call, "T00000001", 2, wo_qty="2", due_date="2027-02-01", pjt_name="이름 바뀜")
    assert r.status_code == 200
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert w.wo_qty == Decimal("2") and w.due_date == date(2027, 2, 1) and code_name(w.status) == "배분"
        assert w.plan_start == date(2027, 1, 20)  # 배분 값 그대로
        lg = _logs(s, "T00000001")[-1]
        assert lg.recv_kinds == "변경" and "지시수량 1 → 2" in lg.changed_cols and "프로젝트명" in lg.changed_cols
        assert s.get(WoPlan, w.plan_seq).pjt_name == "이름 바뀜"
        assert _hist(s, w)[-1] == "수신변경"
        assert len(nt_items(s, "WO-CHANGED")) >= 1


def test_same_values_is_same(erp_call, db):  # 02 7.2 바뀐 칸 없음 → 같음, 이력 없음
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2)
    with db() as s:
        assert _logs(s, "T00000001")[-1].recv_kinds == "같음"
        assert _hist(s, wo_by_no(s, "T00000001")) == ["수신작성"]


@pytest.mark.parametrize("change,label", [
    ({"item_no": "HRS-260302-001-02-HPSH"}, "품번"), ({"proc_cd": "P70", "step_no": 20, "is_last_proc": True}, "공정"),
    ({"step_no": 20}, "순서"), ({"plan_no": "T-PLN-0999"}, "생산계획번호"), ({"work_kind": "재작업"}, "작업구분"),
])
def test_key_changed_422(erp_call, db, change, label):  # 02 7.2 키 칸이 다르면 422 key_changed
    recv(erp_call, "T00000001")
    r = send_wo(erp_call, erp_body("T00000001", 2, **change))
    assert r.status_code == 422 and r.json()["code"] == "key_changed" and label in r.json()["message"]
    with db() as s:
        lg = _logs(s, "T00000001")[-1]
        assert code_name(lg.result) == "거부" and lg.err_code == "key_changed" and lg.http_status == 422


def test_grade_lowered_warns(erp_call, db):  # 02 7.1 ⑧
    recv(erp_call, "T00000001", sec_grade=3)
    r = recv(erp_call, "T00000001", 2, sec_grade=2)
    assert any("등급 낮아짐 T00000001 대외비 → 사내" in x for x in r.json()["warnings"])


def test_complete_then_uncomplete_states(erp_call, db, monkeypatch):  # 02 7.2 완료 / 완료되돌림(접수·배분·진행)
    _no_results(monkeypatch)
    recv(erp_call, "T00000001")
    r = recv(erp_call, "T00000001", 2, status="완료")
    assert "공정완료 전 완료 수신(접수)" in r.json()["warnings"]
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert code_name(w.status) == "완료" and code_name(w.erp_status) == "완료" and w.done_at is not None
    recv(erp_call, "T00000001", 3, status="작성")  # 실적·배분 없음 → 접수
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert code_name(w.status) == "접수" and w.done_at is None and _hist(s, w)[-2:] == ["수신완료", "수신완료되돌림"]
        set_dispatched(s, w, status="완료")
        w.erp_status = code("6012", "완료")
    recv(erp_call, "T00000001", 4, status="작성")  # 배분 칸 있음 → 배분
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert status_of(s, "T00000001") == "배분"
        w.status, w.erp_status = code("2501", "완료"), code("6012", "완료")
        _no_results(monkeypatch, {w.wo_seq})
    recv(erp_call, "T00000001", 5, status="작성")  # 실적 있음 → 진행(공정완료로 가지 않음)
    with db() as s:
        assert status_of(s, "T00000001") == "진행"
        assert _logs(s, "T00000001")[-1].recv_kinds == "완료되돌림"
        assert len(nt_items(s, "WO-CHANGED")) >= 1


def test_proc_done_then_complete_no_warning(erp_call, db):  # 02 7.2 공정완료 → 완료는 경고 없음
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), status="공정완료")
    r = recv(erp_call, "T00000001", 2, status="완료")
    assert r.json()["warnings"] == []
    with db() as s:
        assert status_of(s, "T00000001") == "완료"


def test_new_done_and_new_cancel(erp_call, db):  # 02 7.2 없음+완료 → 작성,완료 / 없음+취소 → 무시
    r = recv(erp_call, "T00000006", status="완료")
    assert "처음 받은 작업지시가 완료" in r.json()["warnings"]
    r2 = recv(erp_call, "T00000007", status="취소")
    assert any("없는 작업지시의 취소" in x for x in r2.json()["warnings"])
    with db() as s:
        assert status_of(s, "T00000006") == "완료" and _logs(s, "T00000006")[0].recv_kinds == "작성,완료"
        assert wo_by_no(s, "T00000007") is None
        lg = _logs(s, "T00000007")[0]
        assert lg.recv_kinds == "취소" and code_name(lg.result) == "무시"


# ---------------------------------------------------------------- 7.3 중단·취소


def test_stop_on_progress_force_closes(erp_call, db, monkeypatch):  # 02 7.3 중단: 진행이면 같은 트랜잭션에서 03 pp_force_close
    calls = []
    monkeypatch.setattr(pp_s, "pp_force_close", lambda wo_seq, at, reason, session=None: calls.append((wo_seq, reason)) or 1)
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), status="진행")
    recv(erp_call, "T00000001", 2, is_stopped=True)
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert w.is_stopped is True and w.stopped_at is not None and code_name(w.status) == "진행"
        assert calls == [(w.wo_seq, "중단 수신")]
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq).order_by(WoStatusHist.hist_seq.desc())).first()
        assert code_name(h.event_kind) == "수신중단" and h.stop_before is False and h.stop_after is True
        assert "강제 종료" in h.reason and _logs(s, "T00000001")[-1].recv_kinds == "중단"
        assert len(nt_items(s, "WO-STOPPED")) >= 1
    recv(erp_call, "T00000001", 3, is_stopped=False)
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert w.is_stopped is False and w.stopped_at is None and _hist(s, w)[-1] == "수신중단취소"
        assert len(calls) == 1


@pytest.mark.parametrize("st", ["접수", "배분"])
def test_stop_before_progress_does_not_force_close(erp_call, db, monkeypatch, st):  # 02 7.3: 접수·배분의 중단은 열린 작업이 없어 pp_force_close를 부르지 않는다
    calls = []
    monkeypatch.setattr(pp_s, "pp_force_close", lambda wo_seq, at, reason, session=None: calls.append(wo_seq) or 1)
    recv(erp_call, "T00000001")
    if st == "배분":
        with db() as s:
            set_dispatched(s, wo_by_no(s, "T00000001"))
    r = recv(erp_call, "T00000001", 2, is_stopped=True)
    assert calls == [] and not r.json()["warnings"]
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert w.is_stopped is True and w.stopped_at is not None and code_name(w.status) == st  # 상태는 그대로
        assert _logs(s, "T00000001")[-1].recv_kinds == "중단" and len(nt_items(s, "WO-STOPPED")) >= 1


def test_stop_cleared_keeps_status_and_skips_force_close(erp_call, db, monkeypatch):  # 02 7.3 중단 꺼짐: is_stopped=0, stopped_at 비움, 상태 그대로, 강제 종료 없음
    calls = []
    monkeypatch.setattr(pp_s, "pp_force_close", lambda wo_seq, at, reason, session=None: calls.append(wo_seq) or 1)
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"))
    recv(erp_call, "T00000001", 2, is_stopped=True)
    with db() as s:
        n_stopped = len(nt_items(s, "WO-STOPPED"))
    r = recv(erp_call, "T00000001", 3, is_stopped=False)
    assert calls == [] and not r.json()["warnings"]
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert w.is_stopped is False and w.stopped_at is None and code_name(w.status) == "배분"
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq).order_by(WoStatusHist.hist_seq.desc())).first()
        assert code_name(h.event_kind) == "수신중단취소" and h.stop_before is True and h.stop_after is False
        assert _logs(s, "T00000001")[-1].recv_kinds == "중단취소"
        assert len(nt_items(s, "WO-STOPPED")) > n_stopped  # 중단취소도 WO-STOPPED로 알린다
        msgs = [i.message for i in nt_items(s, "WO-STOPPED") if i.ref_seq == w.wo_seq]  # 02 7.12 줄 틀 {action}
        assert msgs[0].endswith("ERP 중단 — 시작·실적 불가") and msgs[-1].endswith("ERP 중단취소 — 다시 시작할 수 있음")


def test_stop_when_03_missing_warns(erp_call, db, monkeypatch):  # 02 7.3: 03 pp_force_close가 NotImplementedError면 죽지 않고 경고
    def not_impl(*a, **k):
        raise NotImplementedError

    monkeypatch.setattr(pp_s, "pp_force_close", not_impl)
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), status="진행")
    r = recv(erp_call, "T00000001", 2, is_stopped=True)
    assert "열린 작업 강제 종료 미구현(03)" in r.json()["warnings"]


def test_stop_and_change_together(erp_call, db):  # 02 2503: 한 통지에서 여럿(변경,중단)
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2, is_stopped=True, wo_qty="3")
    with db() as s:
        assert _logs(s, "T00000001")[-1].recv_kinds == "변경,중단"


def test_cancel_dispatched_releases_assigns(erp_call, db, monkeypatch, make_worker):  # 02 7.3 취소: 배분이어도 실적 없으면 받음
    _no_results(monkeypatch)
    wk = make_worker("TWO-C1")
    recv(erp_call, "T00000001")
    with db() as s:
        w = set_dispatched(s, wo_by_no(s, "T00000001"))
        make_assign(s, w, wk)
    r = recv(erp_call, "T00000001", 2, status="취소")
    assert r.status_code == 200
    with db() as s:
        w = wo_by_no(s, "T00000001")
        assert code_name(w.status) == "취소" and w.erp_status is None and w.canceled_at is not None
        assert w.crew_seq is not None  # 배분 칸은 기록으로 남긴다
        a = s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq)).one()
        assert code_name(a.assign_status) == "해제" and a.release_reason == "작업지시 취소"
        assert _hist(s, w)[-1] == "수신취소" and len(nt_items(s, "WO-CANCELED")) >= 1


def test_cancel_rejected_when_plan_has_result(erp_call, db, monkeypatch):  # 02 7.3: 같은 생산계획의 작업지시에 실적 → 409
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000002", proc_cd="P70", step_no=20, is_last_proc=True, wc_cd="WC170")
    with db() as s:
        sib = wo_by_no(s, "T00000002")
    _no_results(monkeypatch, {sib.wo_seq}, last="WR-T-77")
    r = send_wo(erp_call, erp_body("T00000001", 2, status="취소"))
    assert r.status_code == 409 and r.json()["code"] == "result_exists" and "T00000002 WR-T-77" in r.json()["message"]
    with db() as s:
        assert status_of(s, "T00000001") == "접수"  # 반영 없음
        lg = _logs(s, "T00000001")[-1]
        assert code_name(lg.result) == "거부" and lg.http_status == 409 and lg.recv_kinds == "취소"
        assert len(nt_items(s, "WO-CANCEL-REJECTED")) == 1


@pytest.mark.parametrize("st", ["진행", "공정완료", "완료"])
def test_cancel_rejected_after_progress(erp_call, db, st):  # 02 7.3: 진행·공정완료·완료는 언제나 409
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), status=st)
    r = send_wo(erp_call, erp_body("T00000001", 2, status="취소"))
    assert r.status_code == 409 and r.json()["code"] == "result_exists"


def test_canceled_workorder_rejects_any_notice(erp_call, db):  # 02 4.7 취소는 끝 상태 → 422 canceled_wo
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2, status="취소")
    r = send_wo(erp_call, erp_body("T00000001", 3))
    assert r.status_code == 422 and r.json()["code"] == "canceled_wo"


@pytest.mark.parametrize("st", ["배분", "진행", "공정완료", "완료"])
def test_changed_notice_from_dispatched_up(erp_call, db, st):  # 02 7.2·7.12 WO-CHANGED: 상태가 배분 이상(완료 포함)이면 값 변경을 알린다
    recv(erp_call, "T00000001")
    with db() as s:
        set_dispatched(s, wo_by_no(s, "T00000001"), status=st)
    recv(erp_call, "T00000001", 2, wo_qty="3")
    with db() as s:
        items = nt_items(s, "WO-CHANGED")
        assert items and all(i.message.startswith("T00000001 ERP 변경") for i in items)


def test_no_changed_notice_before_dispatch(erp_call, db):  # 접수 상태의 변경은 알리지 않는다
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2, wo_qty="3")
    with db() as s:
        assert nt_items(s, "WO-CHANGED") == []


def test_canceled_workorder_old_seq_is_skipped_first(erp_call, db):  # 02 7.1 ⑤(순번 거르기)가 7.2 취소 거절보다 먼저(12절)
    recv(erp_call, "T00000001")
    recv(erp_call, "T00000001", 2, status="취소")
    r = send_wo(erp_call, erp_body("T00000001", 1))  # 이미 처리한 순번보다 작음 → 무시
    assert r.status_code == 200 and r.json()["skipped"] == 1
    r = send_wo(erp_call, erp_body("T00000001", 5))
    assert r.status_code == 422 and r.json()["code"] == "canceled_wo"


def test_erp_reads_held_flag(erp_call):  # 02 9.3 / ERP `_on_response`: 2xx + held → ERP는 `전송`으로 둔다
    r = send_wo(erp_call, erp_body("T00000008", item_no="TW-NOPE"))
    assert r.status_code == 200 and bool(r.json()["held"]) is True
    r2 = recv(erp_call, "T00000010")
    assert not r2.json()["held"]


def test_worker_helper_exists(db):  # 시험 도우미 확인(시연 작업자)
    with db() as s:
        assert worker_of(s, "190027")
