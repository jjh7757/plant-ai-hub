"""프로젝트마감 (ERP 02 5.1절 S14, 3.8절). 화면이 쓰는 `pj_close`를 `pj.services.is_period_closed`가 읽는지, 06의 원가마감과의 관계를 본다."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict

from erp.modules.co.models import CoClose
from erp.modules.pj import master_services, services
from erp.modules.pj.models import PjClose
from erp.modules.sy.models import SyDataChangeLog

from .masterkit import biz_unit, ctx_system, make_project

P = "/api/v1/pj/FrmWPJClose"


@pytest.fixture()
def p1(db):
    with db() as s:
        b = biz_unit(s, "P1")
        return {"seq": b.biz_unit_seq, "acc": b.acc_unit_seq}


def _q(c, biz, year=2026):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": biz, "year": year}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _set(c, biz, year, ym, **flags):
    row = next(r for r in _q(c, biz, year) if r["close_ym"] == ym)
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**row, "_state": "U", **flags}]}})


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트마감" and d["buttons"] == ["query", "save"] and d["head"] is None
    assert {c["name"] for c in d["cond"] if c["required"]} == {"biz_unit_seq", "year"}
    sh = d["sheets"][0]
    assert not sh["row_add"] and not sh["row_delete"]
    assert [c["label"] for c in sh["columns"] if not c["hidden"]] == ["연월", "마감", "공수마감", "마감일시", "마감자"]
    assert admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": 1}}).status_code == 422


def test_twelve_rows_default_open(admin, p1):
    rows = _q(admin, p1["seq"])
    assert [r["close_ym"] for r in rows] == [f"2026{m:02d}" for m in range(1, 13)]
    assert not any(r["is_closed"] or r["is_mh_closed"] for r in rows) and all(r["closed_at"] is None for r in rows)


def test_close_and_mh_close_are_read_by_is_period_closed(admin, p1, db):  # 3.8절·7.10절
    assert _set(admin, p1["seq"], 2026, "202603", is_closed=True).status_code == 200
    row = next(r for r in _q(admin, p1["seq"]) if r["close_ym"] == "202603")
    assert row["is_closed"] and not row["is_mh_closed"] and row["closed_at"] and row["closed_by_nm"] == "admin"
    with db() as s:
        b = p1["seq"]
        assert services.is_period_closed(s, b, date(2026, 3, 15)) and services.is_period_closed(s, b, "202603")
        assert not services.is_period_closed(s, b, date(2026, 4, 1)) and not services.is_period_closed(s, b, date(2026, 3, 15), mh=True)
        assert not services.is_period_closed(s, p1["seq"] + 1, date(2026, 3, 15))  # 다른 사업단위
    # 공수마감은 마감과 따로다
    assert _set(admin, p1["seq"], 2026, "202604", is_mh_closed=True).status_code == 200
    with db() as s:
        assert services.is_period_closed(s, p1["seq"], date(2026, 4, 2), mh=True) and not services.is_period_closed(s, p1["seq"], date(2026, 4, 2))


def test_closed_month_blocks_validate_project_ref(admin, p1, db):  # 마감한 달의 날짜로는 실적 화면에 입력할 수 없다
    with ctx_system(), db() as s:
        p = make_project(s, "T-CL-1", biz_unit_seq=p1["seq"])
        s.commit()
        seq = p.pjt_seq
    _set(admin, p1["seq"], 2026, "202605", is_closed=True)
    with db() as s:
        with pytest.raises(Conflict, match="프로젝트마감"):
            services.validate_project_ref(s, seq, ref_date=date(2026, 5, 20), check_close=True)
        services.validate_project_ref(s, seq, ref_date=date(2026, 6, 1), check_close=True)
    _set(admin, p1["seq"], 2026, "202605", is_closed=False)
    with db() as s:
        services.validate_project_ref(s, seq, ref_date=date(2026, 5, 20), check_close=True)


def test_no_change_and_unclose(admin, p1):
    assert _set(admin, p1["seq"], 2026, "202607", is_closed=False).json()["message"] == "바뀐 내용이 없습니다."
    assert _set(admin, p1["seq"], 2026, "202607", is_closed=True).status_code == 200
    assert _set(admin, p1["seq"], 2026, "202607", is_closed=False).status_code == 200  # 같은 화면에서 체크를 끄면 푼다
    assert not next(r for r in _q(admin, p1["seq"]) if r["close_ym"] == "202607")["is_closed"]


# ---- S14 규칙: 06의 제조원가마감이 끝난 달은 풀 수 없다
def test_cannot_unclose_when_cost_closed(admin, p1, db):
    assert p1["acc"], "시연 seed의 P1은 회계단위가 있다"
    _set(admin, p1["seq"], 2026, "202608", is_closed=True)
    _set(admin, p1["seq"], 2026, "202609", is_closed=True)
    with ctx_system(), db() as s:
        s.add(CoClose(acc_unit_seq=p1["acc"], yyyymm="202608", close_kind=code("8004", "PJT"), is_closed=True, closed_at=clock.now()))
        s.commit()
    r = _set(admin, p1["seq"], 2026, "202608", is_closed=False)
    assert r.status_code == 409 and "원가마감" in r.json()["message"]
    assert next(r for r in _q(admin, p1["seq"]) if r["close_ym"] == "202608")["is_closed"]
    assert _set(admin, p1["seq"], 2026, "202609", is_closed=False).status_code == 200  # 원가마감이 없는 달은 푼다
    # 공수마감은 원가마감과 상관없다
    assert _set(admin, p1["seq"], 2026, "202608", is_mh_closed=True).status_code == 200
    assert _set(admin, p1["seq"], 2026, "202608", is_mh_closed=False).status_code == 200
    # 원가마감 취소(원가마감 행이 꺼짐) 뒤에는 풀 수 있다
    with ctx_system(), db() as s:
        s.get(CoClose, (p1["acc"], "202608", code("8004", "PJT"))).is_closed = False
        s.commit()
    assert _set(admin, p1["seq"], 2026, "202608", is_closed=False).status_code == 200


def test_closing_needs_no_cost_close_and_ignores_unit_without_acc_unit(db):
    with db() as s:
        assert master_services.cost_closed(s, biz_unit(s, "S1").biz_unit_seq, "202601") in (True, False)  # 오류 없이 돈다


def test_mh_close_hook(admin, p1):
    calls = []

    def hook(s, biz, ym, closed):
        calls.append((biz, ym, closed))

    master_services.register_mh_close_hook(hook)
    master_services.register_mh_close_hook(hook)  # 두 번 걸어도 한 번만
    try:
        _set(admin, p1["seq"], 2026, "202610", is_closed=True)
        assert calls == []  # 마감만 바꾸면 부르지 않는다
        _set(admin, p1["seq"], 2026, "202610", is_mh_closed=True)
        _set(admin, p1["seq"], 2026, "202610", is_mh_closed=False)
        assert calls == [(p1["seq"], "202610", True), (p1["seq"], "202610", False)]
    finally:
        master_services.MH_CLOSE_HOOKS.remove(hook)


def test_rejects_bad_rows_and_delete(admin, p1):
    bad = {"_state": "U", "biz_unit_seq": p1["seq"], "close_ym": "202613", "is_closed": True}
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [bad]}}).status_code == 422
    row = _q(admin, p1["seq"])[0]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**row, "_state": "D"}]}}).status_code == 422


def test_one_row_per_unit_and_month_and_log(admin, p1, db):
    _set(admin, p1["seq"], 2026, "202611", is_closed=True)
    _set(admin, p1["seq"], 2026, "202611", is_mh_closed=True)
    with db() as s:
        rows = list(s.scalars(select(PjClose).where(PjClose.biz_unit_seq == p1["seq"], PjClose.close_ym == "202611")))
        assert len(rows) == 1 and rows[0].is_closed and rows[0].is_mh_closed
        kinds = [x.work_kind for x in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "pj_close"))]
        assert kinds.count("추가") >= 1 and "수정" in kinds  # 변경 이력


def test_permissions(make_user, login_as):
    make_user("pjpmo5", ["프로젝트"])  # 8.1절: 프로젝트마감은 PMO·PM에게 읽기만
    make_user("pjcost3", ["원가"])  # 원가만 읽고쓰기
    a = login_as("pjpmo5").get(f"{P}/def").json()["auth"]
    assert a["can_read"] and not a["can_rw"]
    assert login_as("pjcost3").get(f"{P}/def").json()["auth"]["can_rw"]
    assert login_as("pjpmo5").post(f"{P}/save", json={"head": None, "sheets": {"sheet1": []}}).status_code == 403
