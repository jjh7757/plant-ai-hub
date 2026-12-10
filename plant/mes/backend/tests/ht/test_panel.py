"""HT_PWHT 패널 객체(04 7.13절, 5.7절, 03 5.2절 규약): state·on_close·linked_count."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from mes.modules.pp.models import PpPanelMap
from mes.modules.pp.services import PANELS, get_panel
from mes.modules.ht import charge_services as cs
from mes.modules.wo.services import wo_get

from .helpers import fake_open, plan_charge, ready_for_judge, scene, load_all

T0 = datetime(2027, 1, 18, 9, 30)


def _ctx(s, wo, **kw):
    return {"plant_seq": wo.plant_seq, "crew_seq": wo.crew_seq, "term_seq": 1, "worker_seq": 1, "wo": wo_get(wo.wo_seq, session=s), "result": None, **kw}


def test_registered_and_mapped_to_p60(db):  # 7.13 `@pop_panel('HT_PWHT','작업조건','04')`, 3.6 P60 → HT_PWHT
    import mes.modules.ht.pop.pwht  # noqa: F401

    spec = get_panel("HT_PWHT")
    assert spec is not None and spec.slot == "작업조건" and spec.owner_doc == "04" and "HT_PWHT" in PANELS
    with db() as s:
        assert "HT_PWHT" in [m.panel_cd for m in s.scalars(select(PpPanelMap))]


def test_state_without_charge(db):  # 7.13 can_save 거짓 + HT_NO_CHARGE, 5.7 "차지가 없을 때" 안내
    with db() as s:
        sc = scene(s, "N1")
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert st["can_save"] is False and st["can_proc_done"] is False and st["block_codes"] == ["HT_NO_CHARGE"]
        assert "용접관리에 차지 계획을 요청하세요" in st["messages"][0] and st["selection"] is None and st["pending_input"] is False


def test_state_with_charge_progress_selection(db, monkeypatch):  # 7.13 can_save 참(계획~출로), progress {출로 행, 행, "출로"}, selection 차지
    with db() as s:
        sc = scene(s, "N2")
        ch = plan_charge(s, sc, tcs=2)
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert st["can_save"] is True and st["progress"] == {"done": 0, "total": 1, "label": "출로"} and st["can_proc_done"] is False
        t = st["selection"]["targets"][0]
        assert t["target_kind"] == "차지" and t["charge_no"] == ch.charge_no and t["erp_wo_no"] == sc.ht.erp_wo_no and st["selection"]["insp_seq"] is None
        assert st["charge"]["charge_no"] == ch.charge_no and [c["charge_no"] for c in st["charges"]] == [ch.charge_no]


def test_state_gauge_invalid_code(db):  # 7.13 block_codes HT_GAUGE_INVALID
    with db() as s:
        sc = scene(s, "N3", valid=False)
        plan_charge(s, sc)
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert "HT_GAUGE_INVALID" in st["block_codes"] and "장입할 수 없습니다" in " ".join(st["messages"]) and st["gauges_ok"] is False


def test_proc_done_only_after_pass(db, monkeypatch):  # 7.13·03 7.6 can_proc_done: 모든 행 출로 + 차지 합격. 그 전은 HT_JUDGE_PENDING, 막는 문구
    with db() as s:
        sc = scene(s, "N4")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9301})
        ready_for_judge(s, sc, ch, by_user=7)
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert st["can_proc_done"] is False and "HT_JUDGE_PENDING" in st["block_codes"] and f"PWHT 차지 {ch.charge_no} 판정 대기" in st["proc_done_message"]
        assert st["can_save"] is False
        cs.charge_judge(ch.charge_seq, "합격", by_user=8, session=s)
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert st["can_proc_done"] is True and st["progress"]["done"] == 1


def test_failed_charge_blocks_until_new_charge_passes(db, monkeypatch):  # 7.14 불합격 → 같은 작업지시의 새 차지. 기준은 가장 최근 차지
    with db() as s:
        sc = scene(s, "N5")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9302})
        ready_for_judge(s, sc, ch, by_user=7, lo=570)
        cs.charge_judge(ch.charge_seq, "불합격", by_user=8, session=s)
        st = get_panel("HT_PWHT").state(_ctx(s, sc.ht))
        assert st["can_proc_done"] is False and "불합격" in st["proc_done_message"]
        again = plan_charge(s, sc, tcs=2)
        assert get_panel("HT_PWHT").state(_ctx(s, sc.ht))["charge"]["charge_no"] == again.charge_no  # 열린 차지가 먼저


def test_on_close_blocks_proc_done_until_pass(db, monkeypatch):  # 7.6·5.7 ⑤: 공정완료 실적 종료는 차지 합격 전에는 막고 합격 뒤에는 지난다
    with db() as s:
        sc = scene(s, "C1")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9303})
        panel = get_panel("HT_PWHT")
        ctx = _ctx(s, sc.ht, proc_done=True)
        r = panel.on_close(ctx)
        assert r["block"] is True and "장입" not in r["messages"][0] and ch.charge_no in r["messages"][0]
        ready_for_judge(s, sc, ch, by_user=7)
        assert panel.on_close(ctx)["block"] is True
        cs.charge_judge(ch.charge_seq, "합격", by_user=8, session=s)
        assert panel.on_close(ctx) is None
        assert panel.on_close(_ctx(s, sc.ht, result={"is_proc_done": True})) is None
        none = scene(s, "C1b")
        assert panel.on_close(_ctx(s, none.ht, proc_done=True))["block"] is True  # 차지 없음


def test_on_close_warns_when_heat_not_started(db, monkeypatch):  # 7.13 on_close: 장입만 하고 가열 시작이 없으면 경고 "가열 시작 미기록", 막지 않는다
    with db() as s:
        sc = scene(s, "C2")
        ch = plan_charge(s, sc, tcs=2)
        panel = get_panel("HT_PWHT")
        assert panel.on_close(_ctx(s, sc.ht)) is None  # 계획만
        fake_open(monkeypatch, {sc.ht.wo_seq: 9304})
        load_all(s, ch)
        r = panel.on_close(_ctx(s, sc.ht))
        assert r == {"block": False, "messages": [], "warnings": ["가열 시작 미기록"]}


def test_linked_count(db, monkeypatch):  # 7.13 linked_count: 그 실적의 장입·출로 행 수 + 차지 기록 수
    with db() as s:
        sc = scene(s, "C3")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9305})
        panel = get_panel("HT_PWHT")
        assert panel.linked_count(9305) == 0
        load_all(s, ch)
        assert panel.linked_count(9305) == 2  # 장입 행 1 + 기록 1
        cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        assert panel.linked_count(9305) == 3
