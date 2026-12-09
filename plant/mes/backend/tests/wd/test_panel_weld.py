"""패널 규격의 구현 `WD_WELD`(04 7.13절, 03 5.2절): `state`·`on_close`·`linked_count`와 03 틀과의 맞물림."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.pp import services as pp
from mes.modules.pp.result_services import panel_ctx
from mes.modules.pp.models import PpResult
from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdWeldmap, WdWeldPass
from mes.modules.wo.services import wo_get

from ..pp.helpers import at, freeze, pctx, reject, save
from .helpers import actor, fake_inputs, fitup_body, insp_item_seq, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


def _state(db, sc, result_seq=None, **extra):
    with db() as s:
        res = s.get(PpResult, result_seq) if result_seq else None
        ctx = panel_ctx(s, sc.wo, worker_seq=sc.worker, term_seq=None, crew_seq=sc.crew, result=res)
        ctx.update(extra)
        return pp.get_panel("WD_WELD").state(ctx)


def test_registered(app):  # 7.13: @pop_panel('WD_WELD', '작업조건', '04')
    spec = pp.get_panel("WD_WELD")
    assert spec is not None and spec.slot == "작업조건" and spec.owner_doc == "04"


def test_state_and_selection(db, pop_worker, weld_env, monkeypatch):  # 7.13 state: can_save, can_proc_done, progress, pending_input, selection
    sc = weld_scene(db, pop_worker, "P1", n_joints=2)
    st = _state(db, sc)
    assert st["can_save"] is True and st["can_proc_done"] is False and st["progress"] == {"done": 0, "total": 2, "label": "이음"}
    assert "WD_NOT_DONE" in st["block_codes"] and st["selection"] is None and st["pending_input"] is False
    r = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[1], fitup_body(sc, 1), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[1], pass_body(sc, 1), a, session=s)
    st = _state(db, sc, r)
    assert st["pending_input"] is True
    sel = st["selection"]  # 고른 이음 = 이 실적이 마지막으로 기록한 이음
    assert sel["targets"][0]["target_no"] == sc.joint_nos[1] and sel["targets"][0]["target_kind"] == "이음" and sel["insp_seq"] is None
    assert _state(db, sc, r, joint_seq=sc.joints[0])["selection"]["targets"][0]["joint_seq"] == sc.joints[0]
    with db() as s:
        ws.pass_end(p["pass_seq"], a, session=s)
        ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격", "confirm_no_cap": True}, a, session=s)
        wd.joint_set_inspected(sc.joints[1], {"insp_seq": 77, "insp_no": "QI-T-P1", "insp_item_seq": insp_item_seq(s, "RT")}, "불합격", session=s)
    st = _state(db, sc, r)
    assert st["selection"]["insp_seq"] == 77 and st["selection"]["targets"][0]["stamps"] == ["W-PP1"]
    assert st["progress"]["done"] == 1


def test_state_blocks(db, pop_worker, weld_env):  # 7.13 can_save 거짓: WD_WELDMAP_NOT_CONFIRMED·WD_NO_JOINTS
    sc = weld_scene(db, pop_worker, "P2", n_joints=1, issue=False)
    with db() as s:
        s.get(WdWeldmap, sc.map_seq).status = code("4520", "작성", session=s)
    st = _state(db, sc)
    assert st["can_save"] is False and "WD_WELDMAP_NOT_CONFIRMED" in st["block_codes"] and "이음 일람표 확정 전" in st["messages"]
    from ..pp.helpers import setup_wo

    wo2 = setup_wo(db, "TWPP20009")[0]
    sc.wo = wo2
    st = _state(db, sc)
    assert st["can_save"] is False and "WD_WELDMAP_NOT_CONFIRMED" in st["block_codes"]


def test_on_close_and_linked_count(db, pop_worker, weld_env, monkeypatch):  # 7.13 on_close(정상 → 완료·경고), linked_count, 03 7.8 취소 막음
    sc = weld_scene(db, pop_worker, "P3", n_joints=1)
    r = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, tack={"preheat_c": 18, "cons_issue_seq": sc.issue_seq}), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
        assert pp.get_panel("WD_WELD").linked_count(r) == 3  # 취부 + 가용접 + 진행 패스
    e = reject(db, "시작취소", pctx(sc.worker), {"result_seq": r, "reason": "시험"})
    assert e.code == "linked_records"
    freeze(at(9, 30))
    out = save(db, "종료", pctx(sc.worker), {"result_seq": r})
    assert any("패스 끝을 실적 종료 시각으로 닫음 1개" in w for w in out["warnings"])
    with db() as s:
        x = s.get(WdWeldPass, p["pass_seq"])
        assert code_name(x.status) == "완료" and x.end_at == datetime(2027, 1, 19, 9, 30)


def test_on_close_forced_is_incomplete(db, pop_worker, weld_env, monkeypatch):  # 7.13: 자동·강제 종료면 미완
    sc = weld_scene(db, pop_worker, "P4", n_joints=1)
    r = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
    freeze(at(9, 30))
    with db() as s:
        assert pp.pp_force_close(sc.wo, at(9, 30), "시험 강제", session=s) == 1
    with db() as s:
        assert code_name(s.get(WdWeldPass, p["pass_seq"]).status) == "미완"
