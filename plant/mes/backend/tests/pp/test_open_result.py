"""03 7.19절 패널과 열린 실적(`pp_open_result`), 5.2절 슬롯 규격(등록되지 않은 패널은 준비 중, 틀이 먼저 막는 것), 9.9 `pp_day_summary`."""

from __future__ import annotations

from decimal import Decimal

import pytest

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp

from .helpers import at, crew_seq, freeze, pctx, save, setup_wo, start

pytestmark = pytest.mark.usefixtures("no_hold")


def test_open_result_order(db, pop_worker, pop_terminal):  # 03 7.19 ① 작업자가 든 것 ② 단말에서 시작한 것 ③ None, 먼저 시작한 것
    t1, t2 = pop_terminal("WC150-A"), pop_terminal("WC150-A")
    a, b, c = pop_worker("TPO0001"), pop_worker("TPO0002"), pop_worker("TPO0003")
    freeze(at(9))
    wo, _ = setup_wo(db, "TPO00001")
    ra = start(db, wo, a, term=t1.term_seq)["result_seq"]
    freeze(at(9, 10))
    rb = start(db, wo, b, term=t2.term_seq)["result_seq"]
    with db() as s:
        assert pp.pp_open_result(wo, b, t1.term_seq, session=s)["result_seq"] == rb  # ① 작업자 먼저
        assert pp.pp_open_result(wo, c, t2.term_seq, session=s)["result_seq"] == rb  # ② 단말
        assert pp.pp_open_result(wo, c, None, session=s) is None  # ③
        o = pp.pp_open_result(wo, a, None, session=s)
        assert o == {"result_seq": ra, "result_no": o["result_no"], "start_at": at(9), "paused": False, "stop_seq": None}
        with pytest.raises(pp.PpReject) as e:
            pp.pp_require_open(wo, c, None, session=s)
        assert e.value.code == "no_open_result"
    save(db, "종료", pctx(a), {"result_seq": ra})
    with db() as s:
        assert pp.pp_open_result(wo, a, t1.term_seq, session=s) is None  # 종료된 실적은 아니다


def test_panel_states_frame_block(db, pop_worker):  # 03 5.2 틀이 먼저 막는 것: 열린 실적 없음·정지 중이면 can_save = False
    saved = dict(pp.PANELS)
    try:
        class Fake:
            state = staticmethod(lambda ctx: {"can_save": True, "can_proc_done": True, "progress": {"done": 1, "total": 2, "label": "이음"}})
            on_close = staticmethod(lambda ctx: None)
            linked_count = staticmethod(lambda r: 0)

        pp.PANELS.pop("WD_WELD", None)
        pp.PANELS.pop("QI_POINT", None)  # 05가 등록한 패널을 빼 "등록 안 된 패널코드"를 만든다
        pp.pop_panel("WD_WELD", "작업조건", "04")(Fake)
        freeze(at(9))
        wo, _ = setup_wo(db, "TPO00011")
        with db() as s:
            ctx = rs.panel_ctx(s, wo, worker_seq=None, term_seq=None, crew_seq=None, result=None)
            st = {p["panel_cd"]: p for p in rs.panel_states(s, wo, ctx, frame_block="PP_NO_OPEN")}
        assert st["WD_WELD"]["state"]["can_save"] is False and st["WD_WELD"]["state"]["frame_block"] == "PP_NO_OPEN"
        assert st["QI_POINT"]["registered"] is False and "준비 중" in st["QI_POINT"]["notice"]  # 등록 안 된 패널코드(7.19)
    finally:
        pp.PANELS.clear()
        pp.PANELS.update(saved)


def test_pp_cut_registered(app):  # 03 5.2·5.11: P10 ⑥ 패널 PP_CUT은 03이 등록한다
    spec = pp.get_panel("PP_CUT")
    assert spec is not None and spec.slot == "작업조건" and spec.owner_doc == "03"


def test_day_summary(db, pop_worker):  # 03 9.9 pp_day_summary: 실적 수·공수·정지·열린 작업·호출·공정완료
    freeze(at(8))
    a, b = pop_worker("TPO0021"), pop_worker("TPO0022")
    wo, _ = setup_wo(db, "TPO00021")
    r = start(db, wo, a)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(a), {"result_seq": r})
    start(db, wo, b)
    freeze(at(11))
    with db() as s:
        sm = pp.pp_day_summary(crew_seq(db), at(11).date(), session=s)
    assert sm["result_cnt"] == 2 and sm["open_cnt"] == 1 and sm["labor_hr"] == Decimal("3.00000") and sm["proc_done_cnt"] == 0


def test_panel_registry_check_logs_unregistered(app, db, monkeypatch, caplog):  # 03 7.19 등록 확인: 서버가 뜰 때 미등록 패널코드를 시스템 기록에 남기고, 서버는 뜬다
    import logging

    assert pp.check_panel_registry(app.state.system.database) is not None  # 실제 시연 설정으로도 오류 없이 돈다
    monkeypatch.delitem(pp.PANELS, "PP_CUT")
    with caplog.at_level(logging.WARNING, logger="mes.pp"):
        missing = pp.check_panel_registry(app.state.system.database)
    assert "PP_CUT" in {m["panel_cd"] for m in missing}
    assert any("PP_CUT" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
    with db() as s:  # 세션을 직접 넘겨도 같다
        assert {m["panel_cd"] for m in pp.check_panel_registry(session=s)} == {m["panel_cd"] for m in missing}


def test_panel_registry_check_runs_at_create_app(tmp_path, caplog, monkeypatch):  # create_app 끝에서 부른다. DB가 비어 있어도(첫 기동) 서버는 뜬다
    from plant_common.db import Database

    from mes.main import create_app

    from ..conftest import _settings

    calls = []
    monkeypatch.setattr(pp, "check_panel_registry", lambda database=None, **kw: calls.append(database) or [])
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach")
    database = Database("sqlite://")
    create_app(settings, database)
    assert calls == [database]
    monkeypatch.undo()
    assert pp.check_panel_registry(database) == []  # 테이블이 없어도 예외 없이 빈 목록
    database.dispose()
