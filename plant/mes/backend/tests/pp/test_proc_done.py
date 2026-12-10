"""03 7.6절 공정완료 판정 일곱 조건(기능, 02 상태, 다른 열린 작업, 공정완료 실적 하나, 수량, 패널, 04 용접)과 8.4절 공정완료 막기."""

from __future__ import annotations

import pytest

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp

from .helpers import FOREMAN, at, freeze, pctx, reject, save, setup_wo, start, status_name, worker_seq

from .scr import quiet_panels  # noqa: E402,F401  04·05 패널이 공정완료를 막지 않게

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")


@pytest.fixture()
def clean_panels():
    saved = dict(pp.PANELS)
    yield
    pp.PANELS.clear()
    pp.PANELS.update(saved)


def _check(db, wo, res=None, who=None, **qty):
    with db() as s:
        return rs.pp_can_proc_done(wo, res, pctx(who), qty=qty or None, session=s)


def test_func_required(db, pop_worker):  # 03 7.6 순서 1, 8.2: 공정완료는 반장·검사원(PP.PROC_DONE)
    freeze(at(9))
    w = pop_worker("TPD0001")
    wo, _ = setup_wo(db, "TPD00001")
    r = start(db, wo, w)["result_seq"]
    c = _check(db, wo, r, w)
    assert not c["ok"] and "PP_NO_FUNC" in c["codes"] and "관리자호출" in c["reasons"][0]
    e = reject(db, "종료", pctx(w), {"result_seq": r, "is_proc_done": True})
    assert e.code == "proc_done_blocked"
    fm = worker_seq(db, FOREMAN)
    assert _check(db, wo, r, fm)["ok"]


def test_other_open_and_already_done(db, pop_worker):  # 03 7.6 순서 3·4: 다른 열린 작업, 공정완료 실적은 하나
    freeze(at(9))
    fm = pop_worker("TPD0011", groups=("FOREMAN",))
    other = pop_worker("TPD0012")
    wo, _ = setup_wo(db, "TPD00011", qty="1")
    r1 = start(db, wo, fm)["result_seq"]
    r2 = start(db, wo, other)["result_seq"]
    c = _check(db, wo, r1, fm)
    assert "PP_OTHER_OPEN" in c["codes"] and "먼저 종료하세요" in c["reasons"][0]
    save(db, "종료", pctx(other), {"result_seq": r2})
    assert _check(db, wo, r1, fm)["ok"]
    save(db, "종료", pctx(fm), {"result_seq": r1, "is_proc_done": True})
    assert status_name(db, wo) == "공정완료"
    c = _check(db, wo, r2, fm)
    assert "PP_ALREADY_DONE" in c["codes"] and "PP_WO_PROC_DONE" in c["codes"]
    assert "PP_WO_PROC_DONE" not in _check(db, wo, r1, fm)["codes"]  # 그 공정완료 실적 자신(정정)은 된다


def test_qty_rule(db, pop_worker):  # 03 7.6 순서 5, 7.1: 양품 누계 ≥ 지시수량, 또는 불량 + 불량유형
    freeze(at(9))
    fm = pop_worker("TPD0021", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPD00021", qty="2")
    r = start(db, wo, fm)["result_seq"]
    c = _check(db, wo, r, fm)
    assert c["ok"] and c["good_qty"] == 2  # 단품 기본값 = 지시수량 − 앞 실적 양품
    c = _check(db, wo, r, fm, good_qty="1")
    assert not c["ok"] and "PP_QTY" in c["codes"]
    c = _check(db, wo, r, fm, good_qty="0", bad_qty="2")
    assert not c["ok"] and "불량유형" in c["reasons"][0]
    c = _check(db, wo, r, fm, good_qty="0", bad_qty="2", defect_type_seq=1)
    assert c["ok"]


def test_panel_can_proc_done(db, pop_worker, clean_panels):  # 03 7.6 순서 6, 5.2: ⑥·⑦ 패널의 can_proc_done을 모은다
    freeze(at(9))
    fm = pop_worker("TPD0031", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPD00031")
    r = start(db, wo, fm)["result_seq"]
    pp.PANELS.pop("QI_POINT", None)
    c = _check(db, wo, r, fm)
    assert c["ok"] and any("준비 중" in x and "QI_POINT" in x for x in c["warnings"])  # 등록 안 된 패널은 막지 않고 경고
    seen = {}

    class Fake:
        @staticmethod
        def state(ctx):
            seen["ctx"] = ctx
            return {"can_save": True, "can_proc_done": False, "block_codes": ["QI_RT_OPEN"], "messages": ["RT 미판정 이음 30개"],
                    "progress": None, "pending_input": False, "selection": None}

        on_close = staticmethod(lambda ctx: None)
        linked_count = staticmethod(lambda r: 0)

    pp.pop_panel("QI_POINT", "품질검사", "05")(Fake)
    c = _check(db, wo, r, fm)
    assert not c["ok"] and "RT 미판정 이음 30개" in c["reasons"] and "QI_RT_OPEN" in c["codes"]
    ctx = seen["ctx"]  # 틀이 패널에 주는 것(5.2절)
    assert ctx["wo"]["wo_seq"] == wo and ctx["result"]["result_seq"] == r and ctx["result"]["paused"] is False
    assert {"plant_seq", "crew_seq", "term_seq", "worker_seq", "work_date", "shift_kind", "now"} <= set(ctx)


def test_weld_done_required(db, pop_worker, weld_done):  # 03 7.6 순서 7: 용접 공정(P50)은 04 wo_weld_done
    freeze(at(9))
    fm = pop_worker("TPD0041", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPD00041", proc="P50")
    r = start(db, wo, fm)["result_seq"]
    weld_done({"done": False, "welded": 41, "total": 60, "pending_joints": ["HPEV-CW-042"], "message": "용접 안 된 이음 19개"})
    c = _check(db, wo, r, fm)
    assert not c["ok"] and "용접 안 된 이음 19개" in c["reasons"] and "WD_NOT_DONE" in c["codes"] and c["weld"]["total"] == 60
    wo2, _ = setup_wo(db, "TPD00042", proc="P20")  # 용접 공정이 아니면 부르지 않는다
    assert _check(db, wo2, None, fm)["weld"] is None


def test_weld_not_implemented_warns(db, pop_worker, monkeypatch):  # 03 7.6: 04가 미구현이면 막지 않고 경고(조용히 통과시키지 않는다)
    from mes.modules.wd import services as wd_s

    def nie(wo_seq, *, session=None):
        raise NotImplementedError("04 wo_weld_done: 아직 구현 전")

    monkeypatch.setattr(wd_s, "wo_weld_done", nie)
    freeze(at(9))
    fm = pop_worker("TPD0051", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPD00051", proc="P50")
    r = start(db, wo, fm)["result_seq"]
    c = _check(db, wo, r, fm)
    assert c["ok"] and any("용접 완료 판정 미구현(04)" in x for x in c["warnings"])
    out = save(db, "종료", pctx(fm), {"result_seq": r, "is_proc_done": True})
    assert any("미구현(04)" in x for x in out["warnings"])


def test_stopped_wo_blocks(db, pop_worker):  # 03 7.6 순서 2: 02의 사유(중단)
    from mes.modules.wo.models import WoWorkorder

    freeze(at(9))
    fm = pop_worker("TPD0061", groups=("FOREMAN",))
    wo, _ = setup_wo(db, "TPD00061")
    r = start(db, wo, fm)["result_seq"]
    with db() as s:
        s.get(WoWorkorder, wo).is_stopped = True
    c = _check(db, wo, r, fm)
    assert "PP_WO_STOPPED" in c["codes"]
