"""용접 완료 판정 `wo_weld_done`(04 7.12절)과 맞물림: 03 공정완료가 진짜 `wo_weld_done`으로 막히고 풀림, 02 재작업지시 취소가 진짜 `joint_cancel_repair`를 탐."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.pp import services as pp
from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdJoint, WdRepair, WdWeld, WdWeldmap
from mes.modules.wo.models import WoWorkorder

from ..pp.helpers import FOREMAN, at, freeze, make_leader, pctx, reject, save, set_env, setup_wo, worker_seq
from ..wo.helpers import make_plan, make_wo
from .helpers import actor, fake_inputs, fitup_body, make_joint, make_pass, make_wps, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


def test_states(db):  # 7.12 표: 일람표 작성 → 거짓, 대상 0 → wd.done_without_joints, pending 20개 + "외 n개"
    with db() as s:
        plan = make_plan(s, "T-PLAN-WD1")
        wo = make_wo(s, plan, "TWD0000001", "P50")
        r = wd.wo_weld_done(wo.wo_seq, session=s)
        assert r == {"done": False, "welded": 0, "total": 0, "pending_joints": [], "message": "이음 일람표 없음 — 용접관리에 등록 요청"}
        w = make_wps(s, "WPS-TWD-1")
        for n in range(1, 24):
            make_joint(s, w.rev, w.combos[0], f"TWD-CW-{n:03d}", wo=wo)
        r = wd.wo_weld_done(wo.wo_seq, session=s)
        assert r["done"] is False and r["welded"] == 0 and r["total"] == 23
        assert len(r["pending_joints"]) == 21 and r["pending_joints"][-1] == "외 3개" and r["message"].startswith("용접 안 된 이음 23개: TWD-CW-001")
        s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo.wo_seq)).one().status = code("4520", "작성", session=s)
        assert wd.wo_weld_done(wo.wo_seq, session=s)["message"] == "이음 일람표 확정 전"


def test_done_without_joints_setting(db):  # 3.2 wd.done_without_joints
    set_env(db, "wd.done_without_joints", "1")
    with db() as s:
        plan = make_plan(s, "T-PLAN-WD2")
        wo = make_wo(s, plan, "TWD0000002", "P50")
        assert wd.wo_weld_done(wo.wo_seq, session=s)["done"] is True


def test_welded_counts_and_open_pass(db):  # 7.12: R0 완료 이음을 센다(불합격으로 보수가 넘어간 이음도), 무효 제외, 진행 패스는 끝나지 않음
    with db() as s:
        plan = make_plan(s, "T-PLAN-WD3")
        wo = make_wo(s, plan, "TWD0000003", "P50")
        w = make_wps(s, "WPS-TWD-3")
        a = make_joint(s, w.rev, w.combos[0], "TWD3-CW-001", wo=wo, status="불합격", repair_rev=1)
        b = make_joint(s, w.rev, w.combos[0], "TWD3-CW-002", wo=wo)
        make_joint(s, w.rev, w.combos[0], "TWD3-CW-003", wo=wo, is_void=True)
        for j in (a, b):
            make_pass(s, j)
            s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq)).one().status = code("4522", "완료", session=s)
        r = wd.wo_weld_done(wo.wo_seq, session=s)
        assert (r["done"], r["welded"], r["total"]) == (True, 2, 2) and r["message"] == "이음 2개 용접 완료"
        make_pass(s, b, pass_no=2, status="진행")
        r = wd.wo_weld_done(wo.wo_seq, session=s)
        assert r["done"] is False and r["pending_joints"] == ["TWD3-CW-002"]


def test_rework_counts_repair_welds(db):  # 7.12 재작업지시: 그 보수의 wd_weld가 완료인 이음
    with db() as s:
        plan = make_plan(s, "T-PLAN-WD4")
        wo = make_wo(s, plan, "TWD0000004", "P50")
        rw = make_wo(s, plan, "TWD0000005", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq, work_kind=code("6011", "재작업", session=s))
        w = make_wps(s, "WPS-TWD-4")
        j = make_joint(s, w.rev, w.combos[0], "TWD4-CW-001", wo=wo, status="보수", repair_rev=1)
        s.add(WdRepair(joint_seq=j.joint_seq, repair_rev=1, rework_wo_seq=rw.wo_seq, repair_wps_rev_seq=j.wps_rev_seq, repair_combo_seq=j.combo_seq,
                       status=code("4510", "보수중", session=s), opened_at=datetime(2027, 1, 18)))
        s.flush()
        assert wd.wo_weld_done(rw.wo_seq, session=s)["message"] == "보수 용접 안 된 이음 1개: TWD4-CW-001(R1)"
        make_pass(s, j, repair_rev=1)
        s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == 1)).one().status = code("4522", "완료", session=s)
        assert wd.wo_weld_done(rw.wo_seq, session=s) == {"done": True, "welded": 1, "total": 1, "pending_joints": [], "message": "보수 이음 1개 용접 완료"}


@pytest.fixture()
def only_weld_panel(monkeypatch):
    """05 패널(QI_POINT 등)이 공정완료를 막지 않게 등록부에서 04 WD_WELD와 03 PP_CUT만 남긴다."""
    for cd in list(pp.PANELS):
        if cd not in ("WD_WELD", "PP_CUT"):
            monkeypatch.delitem(pp.PANELS, cd)


def test_interlock_03_proc_done(db, pop_worker, weld_env, only_weld_panel, monkeypatch):  # 맞물림: 03 7.6 공정완료 ← 진짜 wo_weld_done
    sc = weld_scene(db, pop_worker, "WD5", n_joints=1)
    fore = worker_seq(db, FOREMAN)
    make_leader(db, fore)
    r = start_weld_result(db, sc, workers=[{"worker_seq": sc.worker, "role": "용접사"}, {"worker_seq": fore, "role": "작업자"}])
    freeze(at(9))
    e = reject(db, "종료", pctx(fore), {"result_seq": r, "is_proc_done": True})
    assert e.code == "proc_done_blocked" and "WD_NOT_DONE" in e.detail["codes"]
    assert any("용접 안 된 이음 1개" in x for x in e.detail["reasons"])
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, layer="캡", interpass_c=100), a, session=s)
        ws.pass_end(p["pass_seq"], a, session=s)
        ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격"}, a, session=s)
    freeze(at(10))
    out = save(db, "종료", pctx(fore), {"result_seq": r, "is_proc_done": True})
    assert out["result_no"]
    with db() as s:
        assert pp.pp_result_get(r, session=s)["is_proc_done"] is True


def test_interlock_02_rework_cancel(db):  # 맞물림: 02 재작업지시 취소(7.3) → 진짜 joint_cancel_repair
    from mes.modules.wo import receive

    with db() as s:
        plan = make_plan(s, "T-PLAN-WD6")
        wo = make_wo(s, plan, "TWD0000006", "P50")
        rw = make_wo(s, plan, "TWD0000007", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq, work_kind=code("6011", "재작업", session=s))
        w = make_wps(s, "WPS-TWD-6")
        j = make_joint(s, w.rev, w.combos[0], "TWD6-CW-001", wo=wo, status="불합격")
        make_pass(s, j)
        s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq)).one().status = code("4522", "완료", session=s)
        res = wd.joint_start_repair(j.joint_seq, 1, "NCR-T-WD6", rw.wo_seq, session=s)
        out = receive._cancel_repair(s.get(WoWorkorder, rw.wo_seq), s)
        assert out == {"ok": True, "canceled": 1}
        assert s.get(WdRepair, res["repair_seq"]).cancel_reason == "재작업지시 취소" and s.get(WdJoint, j.joint_seq).repair_rev == 0
        res = wd.joint_start_repair(j.joint_seq, 1, "NCR-T-WD6", rw.wo_seq, session=s)
        s.get(WdRepair, res["repair_seq"]).exc_at = datetime(2027, 1, 19)
        out = receive._cancel_repair(s.get(WoWorkorder, rw.wo_seq), s)
        assert out["ok"] is False and out["code"] == "repair_started"  # 02는 이것으로 409 result_exists("보수 기록 있음")
