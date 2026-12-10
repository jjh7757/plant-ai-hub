"""IF-MES-01 받는 처리 — 생산 묶음(공정·공정흐름·품목별공정흐름·워크센터·제품별공정별워크센터·BOM) (MES 01 7.8절)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import (
    MdBom, MdItem, MdItemProcWc, MdItemRouting, MdProc, MdRouting, MdRoutingStep, MdWorkcenter,
)

from .helpers import make_crew
from .recv_util import TS, TS2, cv, get, held, plant_row, run_dispatch, send

TS3 = "2026-12-09T12:00:00"


def _proc(cd="TPR1", **kw):
    row = {"proc_cd": cd, "proc_name": "시험공정", "proc_abbr": "시험", "is_proc_insp": False, "is_last_default": False,
           "sort_no": 10, "remark": "설명", "use_yn": True, "changed_at": TS}
    row.update(kw)
    return row


def _routing(rev="01", steps=None, **kw):
    row = {"routing_cd": "TWR", "routing_name": "시험 흐름", "routing_rev": rev, "rev_name": "초판", "use_yn": True,
           "steps": steps if steps is not None else [
               {"step_no": 10, "proc_cd": "TPR1", "is_last": False, "remark": None},
               {"step_no": 20, "proc_cd": "TPR2", "is_last": True, "remark": "끝"}], "changed_at": TS}
    row.update(kw)
    return row


def _item(no="TW-P-1"):
    return {"item_no": no, "item_name": "품목", "spec": "", "asset_name": "", "class_s": None, "base_unit_cd": "EA",
            "proc_type": cv("1107", "사내제작"), "is_lot": False, "material": "", "item_status": cv("1105", "사용"),
            "sec_grade": 2, "data_origin": 1, "changed_at": TS}


def _wc(cd="TWC9", plant="TP7", **kw):
    row = {"wc_cd": cd, "wc_name": "시험WC", "wc_kind": cv("6010", "사내생산"), "biz_unit_cd": plant,
           "prod_dept_cd": "D630", "os_cust_cd": None, "field_wh_cd": None, "day_capa_min": 480, "use_yn": True,
           "changed_at": TS}
    row.update(kw)
    return row


def _prep(erp_call, procs=("TPR1", "TPR2")):
    send(erp_call, "biz-units", plant_row("TP7"))
    for p in procs:
        assert send(erp_call, "processes", _proc(p)).status_code == 200


# ---------------------------------------------------------------- 공정

def test_processes_normal_null_and_delete(erp_call, db):  # 6.6 md_proc, 연동 요청 6번
    r = send(erp_call, "processes", _proc("TPR1", proc_abbr=None, remark=None, sort_no=None))
    assert r.status_code == 200
    p = get(db, MdProc, MdProc.proc_cd == "TPR1")
    assert (p.proc_abbr, p.remark, p.sort_no) == ("", "", 0)
    send(erp_call, "processes", {"proc_cd": "TPR1", "deleted": True, "changed_at": TS2})
    assert get(db, MdProc, MdProc.proc_cd == "TPR1").use_yn is False  # 7.8 삭제


# ---------------------------------------------------------------- 공정흐름유형

def test_routings_normal_steps(erp_call, db):  # 6.6 md_routing·md_routing_step
    _prep(erp_call)
    r = send(erp_call, "routings", _routing())
    assert r.status_code == 200 and r.json()["processed"] == 1
    rt = get(db, MdRouting, MdRouting.routing_cd == "TWR", MdRouting.routing_rev == "01")
    with db() as s:
        steps = list(s.scalars(select(MdRoutingStep).where(MdRoutingStep.routing_seq == rt.routing_seq).order_by(MdRoutingStep.step_no)))
        assert [(x.step_no, x.is_last, x.erp_deleted) for x in steps] == [(10, False, False), (20, True, False)]


def test_routings_parent_proc_missing_hold_release(erp_call, db):  # 7.8 부모 없음: 공정이 없으면 그 행 보류, 공정이 오면 풀림
    send(erp_call, "biz-units", plant_row("TP7"))
    send(erp_call, "processes", _proc("TPR1"))
    r = send(erp_call, "routings", _routing())
    assert r.json()["held"] == 1
    assert get(db, MdRouting, MdRouting.routing_cd == "TWR") is None
    assert len(held(db, "기준정보 대기 공정 TPR2")) == 1
    send(erp_call, "processes", _proc("TPR2"))
    run_dispatch()
    assert get(db, MdRouting, MdRouting.routing_cd == "TWR") is not None


def test_routings_list_replace_and_open_wo_warning(erp_call, db, monkeypatch):  # 7.8 통째로 받는 묶음 + 진행 중 작업지시 경고
    _prep(erp_call)
    send(erp_call, "routings", _routing())
    import mes.modules.wo.services as wo

    monkeypatch.setattr(wo, "wo_open_count_by_routing", lambda seq, **kw: 3)
    only10 = _routing(steps=[{"step_no": 10, "proc_cd": "TPR1", "is_last": True, "remark": None}], changed_at=TS2)
    r = send(erp_call, "routings", only10)
    assert any(w.startswith("공정흐름 순서 변경 TWR 01") and "3건" in w for w in r.json()["warnings"])
    rt = get(db, MdRouting, MdRouting.routing_cd == "TWR")
    with db() as s:
        st = {x.step_no: x for x in s.scalars(select(MdRoutingStep).where(MdRoutingStep.routing_seq == rt.routing_seq))}
        assert st[10].erp_deleted is False and st[10].is_last is True and st[20].erp_deleted is True  # 빠진 순서는 erp_deleted
    send(erp_call, "routings", _routing(changed_at=TS3))  # 다시 오면 살아난다
    with db() as s:
        assert s.get(MdRoutingStep, (rt.routing_seq, 20)).erp_deleted is False


def test_routings_same_changed_at_overwrites_and_no_warning_without_open_wo(erp_call, db):  # 연동 요청 7번 + 경고 조건
    _prep(erp_call)
    send(erp_call, "routings", _routing())
    r = send(erp_call, "routings", _routing(steps=[{"step_no": 10, "proc_cd": "TPR1", "is_last": True, "remark": None}]))
    assert r.json()["processed"] == 1 and r.json()["warnings"] == []  # 같은 changed_at이라도 덮어쓴다
    rt = get(db, MdRouting, MdRouting.routing_cd == "TWR")
    with db() as s:
        assert s.get(MdRoutingStep, (rt.routing_seq, 20)).erp_deleted is True


def test_routings_deleted(erp_call, db):
    _prep(erp_call)
    send(erp_call, "routings", _routing())
    send(erp_call, "routings", {"routing_cd": "TWR", "routing_rev": "01", "deleted": True, "changed_at": TS2})
    assert get(db, MdRouting, MdRouting.routing_cd == "TWR").use_yn is False


# ---------------------------------------------------------------- 품목별공정흐름유형

def _ir(item="TW-P-1", default=True, **kw):
    row = {"item_no": item, "routing_cd": "TWR", "routing_rev": "01", "is_default": default, "changed_at": TS}
    row.update(kw)
    return row


def test_item_routings_normal_and_holds(erp_call, db):  # 7.8 부모: 품목, 공정흐름유형
    _prep(erp_call)
    r = send(erp_call, "item-routings", _ir())
    assert r.json()["held"] == 1 and len(held(db, "기준정보 대기 품목 TW-P-1")) == 1
    send(erp_call, "items", _item())
    run_dispatch()  # 품목은 왔지만 공정흐름유형이 아직 없다 → 다시 보류
    assert len(held(db, "기준정보 대기 공정흐름유형 TWR 01")) == 1
    send(erp_call, "routings", _routing())
    run_dispatch()
    with db() as s:
        it = s.scalars(select(MdItem).where(MdItem.item_no == "TW-P-1")).one()
        x = s.scalars(select(MdItemRouting).where(MdItemRouting.item_seq == it.item_seq)).one()
        assert x.is_default is True and x.erp_deleted is False


def test_item_routings_one_default_and_delete(erp_call, db):  # 6.6 품목당 기본은 하나, 연결 행 삭제는 erp_deleted
    _prep(erp_call)
    send(erp_call, "items", _item())
    send(erp_call, "routings", _routing("01"))
    send(erp_call, "routings", _routing("02"))
    send(erp_call, "item-routings", _ir(default=True))
    send(erp_call, "item-routings", _ir(default=True, routing_rev="02", changed_at=TS2))
    with db() as s:
        it = s.scalars(select(MdItem).where(MdItem.item_no == "TW-P-1")).one()
        rows = {s.get(MdRouting, x.routing_seq).routing_rev: x for x in s.scalars(select(MdItemRouting).where(MdItemRouting.item_seq == it.item_seq))}
        assert rows["01"].is_default is False and rows["02"].is_default is True
    send(erp_call, "item-routings", {"item_no": "TW-P-1", "routing_cd": "TWR", "routing_rev": "02", "deleted": True,
                                     "changed_at": TS3})
    with db() as s:
        assert s.scalars(select(MdItemRouting).where(MdItemRouting.is_default == True, MdItemRouting.erp_deleted == True)).first()  # noqa: E712


# ---------------------------------------------------------------- 워크센터

def test_workcenters_normal_warnings_null(erp_call, db):  # 7.8: 작업반 미등록 경고, 연동 요청 9번 선택 외래 코드
    send(erp_call, "biz-units", plant_row("TP7"))
    r = send(erp_call, "workcenters", _wc(day_capa_min=None, prod_dept_cd=None, os_cust_cd="TC-X", field_wh_cd="TWH-X"))
    ws = r.json()["warnings"]
    assert "작업반 미등록 TWC9" in ws and any("외주거래처 없음 TC-X" in w for w in ws) and any("현장창고 없음 TWH-X" in w for w in ws)
    wc = get(db, MdWorkcenter, MdWorkcenter.wc_cd == "TWC9")
    assert (wc.day_capa_min, wc.prod_dept_cd, wc.os_cust_seq, wc.field_wh_seq) == (0, "", None, None)
    assert wc.wc_kind == code("6010", "사내생산")


def test_workcenters_no_crew_warning_cleared_when_crew_exists(erp_call, db, make_plant):  # 7.8: 작업반이 있으면 경고 없음
    pseq = make_plant("TP7")
    send(erp_call, "biz-units", plant_row("TP7"))
    send(erp_call, "workcenters", _wc())
    wc = get(db, MdWorkcenter, MdWorkcenter.wc_cd == "TWC9")
    make_crew(db, wc.plant_seq, wc.wc_seq, "TWC9-A")
    r = send(erp_call, "workcenters", _wc(changed_at=TS2))
    assert "작업반 미등록 TWC9" not in r.json()["warnings"]


def test_workcenters_plant_missing_hold(erp_call, db):  # 7.8 부모: 공장
    r = send(erp_call, "workcenters", _wc(plant="TP5"))
    assert r.json()["held"] == 1 and len(held(db, "기준정보 대기 사업단위 TP5")) == 1
    send(erp_call, "biz-units", plant_row("TP5"))
    run_dispatch()
    assert get(db, MdWorkcenter, MdWorkcenter.wc_cd == "TWC9") is not None


# ---------------------------------------------------------------- 제품별공정별워크센터

def _ipw(wc="TWC9", step=10, default=True, **kw):
    row = {"item_no": "TW-P-1", "routing_cd": "TWR", "routing_rev": "01", "step_no": step, "wc_cd": wc,
           "is_default": default, "proc_item_name": None, "proc_item_no": None, "std_time_min": None, "changed_at": TS}
    row.update(kw)
    return row


def test_item_proc_wcs_normal_hold_and_default(erp_call, db):  # 7.8 제품별공정별워크센터: 부모 셋, 공정마다 기본 하나
    _prep(erp_call)
    send(erp_call, "items", _item())
    send(erp_call, "routings", _routing())
    r = send(erp_call, "item-proc-wcs", _ipw())
    assert r.json()["held"] == 1 and len(held(db, "기준정보 대기 워크센터 TWC9")) == 1
    send(erp_call, "workcenters", _wc("TWC9"))
    send(erp_call, "workcenters", _wc("TWC8"))
    run_dispatch()
    send(erp_call, "item-proc-wcs", _ipw("TWC8", default=True, changed_at=TS2))
    with db() as s:
        rows = list(s.scalars(select(MdItemProcWc)))
        mine = [x for x in rows if s.get(MdWorkcenter, x.wc_seq).wc_cd in ("TWC8", "TWC9")]
        by = {s.get(MdWorkcenter, x.wc_seq).wc_cd: x for x in mine}
        assert by["TWC9"].is_default is False and by["TWC8"].is_default is True
        assert (by["TWC8"].proc_item_name, by["TWC8"].proc_item_no, by["TWC8"].std_time_min) == ("", "", 0)
    send(erp_call, "item-proc-wcs", {k: _ipw("TWC8")[k] for k in ("item_no", "routing_cd", "routing_rev", "step_no", "wc_cd")}
         | {"deleted": True, "changed_at": TS3})
    with db() as s:
        assert [x for x in s.scalars(select(MdItemProcWc)) if x.erp_deleted]


# ---------------------------------------------------------------- BOM (연동 요청 5번: 행 모양은 IF-MES-01-본문.md 3절)

def _bom(**kw):
    row = {"parent_item_no": "TW-P-1", "bom_rev": "01", "serl": 1, "child_item_no": "TW-P-2", "unit_cd": "EA",
           "qty_numer": "2", "qty_denom": "1", "valid_from": "2026-01-01", "valid_to": None, "remark": None,
           "changed_at": TS}
    row.update(kw)
    return row


def test_boms_normal_hold_delete(erp_call, db):
    send(erp_call, "items", _item("TW-P-1"))
    r = send(erp_call, "boms", _bom())
    assert r.json()["held"] == 1 and len(held(db, "기준정보 대기 품목 TW-P-2")) == 1  # 자품목이 없다
    send(erp_call, "items", _item("TW-P-2"))
    run_dispatch()
    with db() as s:
        p = s.scalars(select(MdItem).where(MdItem.item_no == "TW-P-1")).one()
        b = s.scalars(select(MdBom).where(MdBom.parent_item_seq == p.item_seq)).one()
        assert (b.qty_numer, b.qty_denom, b.valid_to) == (Decimal("2"), Decimal("1"), date(9999, 12, 31))
    r = send(erp_call, "boms", _bom(qty_denom="0", changed_at=TS2))
    assert r.status_code == 422
    send(erp_call, "boms", {"parent_item_no": "TW-P-1", "bom_rev": "01", "serl": 1, "deleted": True, "changed_at": TS3})
    with db() as s:
        assert s.scalars(select(MdBom)).first().erp_deleted is True
