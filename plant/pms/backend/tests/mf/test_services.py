"""05 9.1절 제공 처리: 본문을 쓴 처리와 `@pending` 처리의 기본값 모양. `pjt_seq`는 02가 없어도 되는 임의 정수다."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms import pending as pending_mod
from pms.modules.mf import services as mf
from pms.modules.mf.models import (
    MfDelivItem, MfInsp, MfMat, MfMatAlert, MfMatLink, MfModule, MfNcr, MfUnit, MfUnitHist,
)

PJT = 7


@pytest.fixture()
def recalc(monkeypatch):
    """02 `recalc_forecast` 가짜: 부른 인자를 모은다. 02 바탕이 없으면 이 테스트는 건너뛴다."""
    pj = pytest.importorskip("pms.modules.pj.services")
    calls = []
    monkeypatch.setattr(pj, "recalc_forecast", lambda s, **kw: calls.append(kw) or {"changed_rows": 0, "units": []})
    return calls


def _units(*dates):
    return [{"unit_order": i, "unit_no": f"HRS-001-{i:02d}", "unit_name": f"HRSG {i}호기", "deliv_plan_date": d}
            for i, d in enumerate(dates, 1)]


def _items(unit_no="HRS-001-01"):
    return [
        {"serl": 1, "deliv_plan_date": date(2026, 12, 15), "item_no": unit_no, "item_name": "HRSG 1호기", "spec": "A", "unit_no": unit_no,
         "qty": 1, "non_sales_yn": False},
        {"serl": 2, "deliv_plan_date": date(2026, 11, 1), "item_no": "SP-1", "item_name": "예비품", "spec": None, "unit_no": unit_no,
         "qty": "2.5", "non_sales_yn": True, "qty_unit": "EA", "deliv_kind_name": "예비품"},
    ]


# ---------------------------------------------------------------- save_units (05 7.1절)


def test_7_1_create(db, recalc):
    """IF-PMS-02: 호기 모두 생성, 최초=현재 납품예정일, 미납품, 이력 CREATE, 호기 품목 행 표시, recalc 호출."""
    with db() as s:
        out = mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15), date(2027, 3, 31)),
                            deliv_items=_items(), sec_grade=2, data_origin=1, if_request_id="r-1")
        assert [u["erp_unit_no"] for u in out["units"]] == ["HRS-001-01", "HRS-001-02"] and all(u["created"] for u in out["units"])
        assert [c["change_kind"] for c in out["changes"]] == ["CREATE", "CREATE"]
        units = s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT).order_by(MfUnit.unit_order)).all()
        u1 = units[0]
        assert u1.orig_deliv_date == u1.deliv_plan_date == date(2026, 12, 15) and u1.ship_status == "N" and u1.last_rev == "00"
        assert u1.if_request_id == "r-1"
        hist = s.scalars(select(MfUnitHist).where(MfUnitHist.unit_seq == u1.unit_seq)).all()
        assert [(h.change_kind, h.if_no, h.pjt_rev) for h in hist] == [("CREATE", "IF-PMS-02", "00")]
        items = {i.erp_serl: i for i in s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == PJT))}
        assert items[1].is_unit_item and not items[2].is_unit_item          # 품번이 호기번호와 같은 행
        assert items[2].non_sales_yn and items[2].qty_unit == "EA" and float(items[2].qty) == 2.5
        assert items[2].unit_seq == u1.unit_seq and float(items[2].delivered_qty) == 0
        assert items[1].orig_deliv_date == date(2026, 12, 15)
        assert out["recalc"] is not None and recalc == [{"pjt_seq": PJT}]   # 호기가 늘었으니 02 recalc_forecast


def test_7_1_grade_origin_conversion(db, recalc):
    """ERP의 정수 등급 1~4·출처 1~3을 sy_code 1008·1009의 코드로."""
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2027, 1, 1)), sec_grade=3, data_origin=2)
        u = s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one()
        assert u.sec_grade == code("1008", "대외비") and u.data_origin == code("1009", "발주처 제공")
        # 받은 등급이 낮으면 지금 등급을 둔다(연동 계약 3절). 높으면 올린다
        mf.save_units(s, pjt_seq=PJT, rev="01", if_no="IF-PMS-03", units=_units(date(2027, 1, 1)), sec_grade=1, data_origin=1)
        assert s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one().sec_grade == code("1008", "대외비")
        mf.save_units(s, pjt_seq=PJT, rev="02", if_no="IF-PMS-03", units=_units(date(2027, 1, 1)), sec_grade=4, data_origin=1)
        u = s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one()
        assert u.sec_grade == code("1008", "통제기술") and u.data_origin == code("1009", "자사")
        with pytest.raises(ValueError):
            mf.save_units(s, pjt_seq=PJT, rev="03", if_no="IF-PMS-03", units=_units(date(2027, 1, 1)), sec_grade=9)


def test_7_1_same_again_overwrites(db, recalc):
    """같은 호기번호를 두 번 받으면 덮어쓴다: 호기는 늘지 않고 바뀐 것이 없으면 이력도 recalc도 없다."""
    with db() as s:
        args = dict(pjt_seq=PJT, if_no="IF-PMS-03", units=_units(date(2026, 12, 15)), deliv_items=_items())
        mf.save_units(s, rev="00", **{**args, "if_no": "IF-PMS-02"})
        recalc.clear()
        out = mf.save_units(s, rev="01", **args)
        assert out["changes"] == [] and out["recalc"] is None and recalc == []
        assert [u["created"] for u in out["units"]] == [False]
        assert len(s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).all()) == 1
        assert len(s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == PJT)).all()) == 2
        assert s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one().last_rev == "01"


def test_7_1_due_date_change_history_and_recalc(db, recalc, monkeypatch):
    """납품예정일 변경: 이력 DELIV_DATE 한 줄, 최초 납품예정일 그대로, 02 recalc_forecast, 이름·규격 변경도 이력, MF-05 알림."""
    sent = []
    monkeypatch.setattr(mf, "nt_put", lambda *a, **kw: sent.append((a, kw)) or [99])
    monkeypatch.setattr(mf, "_pm_of", lambda s, pjt_seq: {"pm_user_seq": 5, "pjt_no": "HRS-001", "pjt_name": "청솔 HRSG"})
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15)))
        recalc.clear()
        moved = _units(date(2027, 1, 20))
        moved[0].update(unit_name="HRSG 1호기(변경)", spec="B")
        out = mf.save_units(s, pjt_seq=PJT, rev="01", if_no="IF-PMS-03", units=moved)
        u = s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one()
        assert u.deliv_plan_date == date(2027, 1, 20) and u.orig_deliv_date == date(2026, 12, 15)
        kinds = {c["change_kind"]: c for c in out["changes"]}
        assert set(kinds) == {"DELIV_DATE", "NAME", "SPEC"}
        assert (kinds["DELIV_DATE"]["before"], kinds["DELIV_DATE"]["after"]) == ("2026-12-15", "2027-01-20")
        hist = s.scalars(select(MfUnitHist).where(MfUnitHist.unit_seq == u.unit_seq, MfUnitHist.change_kind == "DELIV_DATE")).one()
        assert (hist.before_val, hist.after_val, hist.pjt_rev, hist.if_no) == ("2026-12-15", "2027-01-20", "01", "IF-PMS-03")
        assert recalc == [{"pjt_seq": PJT}]                                 # 납품예정일이 바뀌면 안에서 recalc_forecast
        assert out["notified"] == [99] and sent[0][0][0] == "MF-05" and sent[0][0][1] == [5]   # 알림 MF-05는 PM에게


def test_7_1_shipped_unit_date_change_no_recalc(db, recalc):
    """납품한 호기의 납품예정일은 기록만 하고 기준 납기·recalc는 건드리지 않는다."""
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15)))
        u = s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).one()
        u.ship_status, u.deliv_date, u.base_due_date = "Y", date(2026, 12, 15), date(2026, 12, 15)
        s.flush()
        recalc.clear()
        out = mf.save_units(s, pjt_seq=PJT, rev="01", if_no="IF-PMS-03", units=_units(date(2027, 2, 1)))
        assert [c["change_kind"] for c in out["changes"]] == ["DELIV_DATE"]
        assert u.base_due_date == date(2026, 12, 15) and recalc == []


def test_7_1_unit_added_keeps_others(db, recalc):
    """호기 추가: 새 호기만 만들고 받은 목록에 없는 기존 호기는 그대로 둔다. recalc는 호기가 늘었으니 부른다."""
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15), date(2027, 3, 31)))
        recalc.clear()
        third = [_units(date(2026, 12, 15), date(2027, 3, 31), date(2027, 6, 30))[2]]
        out = mf.save_units(s, pjt_seq=PJT, rev="01", if_no="IF-PMS-03", units=third)
        assert [(u["erp_unit_no"], u["created"]) for u in out["units"]] == [("HRS-001-03", True)]
        assert [c["change_kind"] for c in out["changes"]] == ["CREATE"]
        assert len(s.scalars(select(MfUnit).where(MfUnit.pjt_seq == PJT)).all()) == 3
        assert recalc == [{"pjt_seq": PJT}]


def test_7_1_deliv_items_gone_and_untouched(db, recalc):
    """납품품목: 받은 목록에 없는 행은 is_gone, 기납품수량 유지. deliv_items=None이면 건드리지 않는다. 호기번호 없는 행은 호기 없음."""
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15)), deliv_items=_items())
        row = s.scalars(select(MfDelivItem).where(MfDelivItem.erp_serl == 2, MfDelivItem.pjt_seq == PJT)).one()
        row.delivered_qty = 1
        s.flush()
        mf.save_units(s, pjt_seq=PJT, rev="01", if_no="IF-PMS-03", units=_units(date(2026, 12, 15)))  # 납품품목 안 보냄
        assert not any(i.is_gone for i in s.scalars(select(MfDelivItem)))
        keep = [{**_items()[0], "unit_no": None}]
        out = mf.save_units(s, pjt_seq=PJT, rev="02", if_no="IF-PMS-03", units=_units(date(2026, 12, 15)), deliv_items=keep)
        assert out["gone_cnt"] == 1
        items = {i.erp_serl: i for i in s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == PJT))}
        assert items[2].is_gone and float(items[2].delivered_qty) == 1     # 지우지 않고 PMS가 센 값을 유지
        assert not items[1].is_gone and items[1].unit_seq is None and not items[1].is_unit_item


def test_7_1_missing_unit_no(db, recalc):
    with db() as s:
        with pytest.raises(ValueError):
            mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=[{"unit_name": "x"}])


# ---------------------------------------------------------------- list_units (9.1절)


def test_list_units(db, recalc):
    with db() as s:
        mf.save_units(s, pjt_seq=PJT, rev="00", if_no="IF-PMS-02", units=_units(date(2026, 12, 15), date(2027, 3, 31)))
        mf.save_units(s, pjt_seq=8, rev="00", if_no="IF-PMS-02", units=_units(date(2027, 1, 1)))
        rows = mf.list_units(s, pjt_seq=PJT)
        assert [r["erp_unit_no"] for r in rows] == ["HRS-001-01", "HRS-001-02"]
        r = rows[0]
        assert set(r) >= {"unit_seq", "pjt_seq", "erp_unit_no", "unit_no", "unit_order", "unit_name", "spec", "due_date",
                          "deliv_plan_date", "orig_deliv_date", "ship_status", "shipped", "deliv_date", "due_judge_cd", "due_judge"}
        assert r["due_date"] == date(2026, 12, 15) and r["ship_status"] == "N" and r["shipped"] is False and r["due_judge"] is None
        assert len(mf.list_units(s, pjt_seqs=[PJT, 8])) == 3
        assert mf.list_units(s) == [] and mf.list_units(s, pjt_seqs=[]) == []


# ---------------------------------------------------------------- count_refs (7.2절 표)


def test_7_2_count_refs(db):
    grade, origin = code("1008", "사내"), code("1009", "자사")
    with db() as s:
        u = MfUnit(pjt_seq=PJT, erp_unit_no="U1", sec_grade=grade, data_origin=origin)
        s.add(u)
        s.flush()
        s.add_all([
            MfNcr(pjt_seq=PJT, ncr_no="N1", task_key="kA", sec_grade=grade, data_origin=origin),
            MfNcr(pjt_seq=PJT, ncr_no="N2", task_key="kA", is_open=False, sec_grade=grade, data_origin=origin),
            MfInsp(pjt_seq=PJT, insp_no="I1", task_key="kB"),
            MfModule(pjt_seq=PJT, task_seq=11, task_key="kC", unit_seq=u.unit_seq, module_no="MOD-01"),
            MfModule(pjt_seq=PJT, task_seq=12, task_key="kD", unit_seq=u.unit_seq, module_no="MOD-02", is_deleted=True),
        ])
        m = MfMat(pjt_seq=PJT, erp_bom_serl=1, erp_unit_no="", sec_grade=grade)
        s.add(m)
        s.flush()
        s.add(MfMatLink(mat_seq=m.mat_seq, proc_task_key="kB", use_task_key="kC"))
        s.flush()
        out = mf.count_refs(s, task_keys=["kA", "kB", "kC", "kD", "kZ"])
        assert out["kA"] == {"task_key": "kA", "task_seq": None, "ncr_cnt": 2, "insp_cnt": 0, "mat_link_cnt": 0, "is_module": 0, "removable": False}
        assert out["kB"]["insp_cnt"] == 1 and out["kB"]["mat_link_cnt"] == 1 and out["kB"]["removable"] is False
        assert out["kC"]["is_module"] == 1 and out["kC"]["mat_link_cnt"] == 1 and out["kC"]["removable"] is True  # 모듈·자재 연결은 지울 수 있다
        assert out["kD"]["is_module"] == 0                                    # 지움 표시 행은 모듈로 세지 않는다
        assert out["kZ"]["removable"] is True and out["kZ"]["ncr_cnt"] == 0   # 넘긴 키는 모두 들어 있다
        # task_seq로도 받는다(모듈 행으로 키를 찾는다). 키는 넘긴 값
        by_seq = mf.count_refs(s, task_seqs=[11, 999])
        assert by_seq[11]["task_key"] == "kC" and by_seq[11]["is_module"] == 1 and by_seq[999]["removable"] is True


# ---------------------------------------------------------------- open_ncr_count · mat_summary


def test_open_ncr_count(db):
    grade, origin = code("1008", "사내"), code("1009", "자사")
    with db() as s:
        u1 = MfUnit(pjt_seq=PJT, erp_unit_no="U1", sec_grade=grade, data_origin=origin)
        u2 = MfUnit(pjt_seq=PJT, erp_unit_no="U2", sec_grade=grade, data_origin=origin)
        s.add_all([u1, u2])
        s.flush()
        mk = lambda no, **kw: MfNcr(pjt_seq=kw.pop("pjt", PJT), ncr_no=no, sec_grade=grade, data_origin=origin, **kw)
        s.add_all([mk("N1", unit_seq=u1.unit_seq, task_key="t1", module_seq=3), mk("N2", unit_seq=u1.unit_seq),
                   mk("N3", unit_seq=u2.unit_seq, is_open=False), mk("N4", pjt=9)])
        s.flush()
        assert mf.open_ncr_count(s, pjt_seq=PJT) == {"group_by": "project", "counts": {PJT: 2}, "total": 2}
        assert mf.open_ncr_count(s, pjt_seqs=[PJT, 9])["counts"] == {PJT: 2, 9: 1}
        by_unit = mf.open_ncr_count(s, pjt_seq=PJT, group_by="unit")
        assert by_unit["counts"] == {u1.unit_seq: 2} and by_unit["total"] == 2
        by_task = mf.open_ncr_count(s, pjt_seq=PJT, group_by="task")
        assert by_task["counts"] == {"t1": 1} and by_task["total"] == 2       # 작업 없는 NCR은 total에만
        assert mf.open_ncr_count(s, pjt_seq=PJT, group_by="module")["counts"] == {3: 1}
        assert mf.open_ncr_count(s, pjt_seqs=[]) == {"group_by": "project", "counts": {}, "total": 0}
        with pytest.raises(ValueError):
            mf.open_ncr_count(s, pjt_seq=PJT, group_by="x")


def test_mat_summary(db):
    grade = code("1008", "사내")
    with db() as s:
        def mat(serl, **kw):
            m = MfMat(pjt_seq=PJT, erp_bom_serl=serl, erp_unit_no="", sec_grade=grade, need_qty=10, **kw)
            s.add(m)
            s.flush()
            return m

        a = mat(1, in_qty=10, erp_delay_days=0, alert_level=0)
        b = mat(2, in_qty=2, erp_delay_days=12, alert_level=2)
        c = mat(3, in_qty=0, erp_delay_days=3, alert_level=1)
        d = mat(4, in_qty=0, erp_delay_days=40, alert_level=9)
        g = mat(5, in_qty=0, erp_delay_days=99, alert_level=2, is_gone=True)   # 없어진 행은 세지 않는다
        s.add_all([MfMatLink(mat_seq=a.mat_seq, proc_task_key="p1"), MfMatLink(mat_seq=b.mat_seq, use_task_key="u1"),
                   MfMatLink(mat_seq=c.mat_seq), MfMatLink(mat_seq=g.mat_seq, proc_task_key="p9")])
        s.add(MfMatAlert(mat_seq=b.mat_seq, alert_kind_cd=code("5007", "제작 영향"), opened_at=date(2027, 1, 1), cur_days=9))
        s.add(MfMatAlert(mat_seq=b.mat_seq, alert_kind_cd=code("5007", "제작 영향"), opened_at=date(2026, 12, 1), cur_days=30,
                         closed_at=date(2026, 12, 5)))   # 닫힌 경고는 세지 않는다
        s.flush()
        assert mf.mat_summary(s, pjt_seq=PJT) == {"linked_cnt": 2, "in_done_cnt": 1, "max_erp_delay_days": 40, "max_impact_days": 9, "alert_cnt": 2}
        assert mf.mat_summary(s, pjt_seq=999) == {"linked_cnt": 0, "in_done_cnt": 0, "max_erp_delay_days": 0, "max_impact_days": 0, "alert_cnt": 0}


# ---------------------------------------------------------------- @pending 처리: 기본값이 독스트링의 모양인지


PENDING_DEFAULTS = {
    "register_module": ({"pjt_seq": 1, "task_seq": 1, "task_key": "k", "unit_seq": None}, {"ok": True, "module_seq": None, "module_no": None, "reason": None, "message": None}),
    "release_module": ({"task_key": "k"}, {"released": False}),
    "on_tasks_deleted": ({"task_keys": ["k"]}, {"unlinked_cnt": 0, "notified_cnt": 0}),
    "module_counts": ({"pjt_seq": 1}, {"done_cnt": 0, "total_cnt": 0, "text": "—"}),
    "search_modules": ({"query": "x", "user_seq": 1}, []),
    "task_blockers": ({"task_keys": ["k"]}, {}),
    "list_ncr": ({"pjt_seq": 1}, []),
    "list_mat": ({"pjt_seq": 1}, []),
    "unit_due_status": ({"pjt_seqs": [1]}, {"units": [], "projects": []}),
    "otd_rate": ({"date_from": date(2026, 2, 1), "date_to": date(2027, 1, 18)},
                 {"target_cnt": 0, "ok_cnt": 0, "late_cnt": 0, "unshipped_late_cnt": 0, "rate": None, "target_rate": 85, "months": []}),
    "mf_receive_pq": ({"body": {}}, {"result": "ok", "processed": 0, "errors": []}),
    "mf_receive_delivery": ({"body": {}}, {"result": "ok", "processed": 0, "errors": []}),
    "mf_extract_mat_alert": ({"base_date": date(2027, 1, 18)}, []),
    "mf_extract_due_soon": ({"base_date": date(2027, 1, 18)}, []),
}


@pytest.mark.parametrize("name", sorted(PENDING_DEFAULTS))
def test_pending_defaults(db, name):
    kwargs, expect = PENDING_DEFAULTS[name]
    fn = getattr(mf, name)
    assert getattr(fn, "__pending__", False)
    with db() as s:
        assert fn(s, **kwargs) == expect
    assert pending_mod.CALLS[f"pms.modules.mf.services.{name}"] >= 1


def test_pending_defaults_are_fresh_objects(db):
    with db() as s:
        a = mf.task_blockers(s, task_keys=["k"])
        a["x"] = 1
        assert mf.task_blockers(s, task_keys=["k"]) == {}   # 부를 때마다 새 값


def test_pending_set_is_exactly_the_unfinished(db):
    """본문을 쓴 처리는 @pending이 아니다."""
    done = {"save_units", "list_units", "count_refs", "open_ncr_count", "mat_summary"}
    mine = {k.rsplit(".", 1)[1] for k in pending_mod.PENDING if k.startswith("pms.modules.mf.services.")}
    assert mine == set(PENDING_DEFAULTS) and not (mine & done)
