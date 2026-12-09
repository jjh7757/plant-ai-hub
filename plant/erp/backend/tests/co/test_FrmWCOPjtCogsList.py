"""프로젝트매출원가조회 (ERP 06 5.23절, 7.7절, 8절)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcSlipRow
from erp.modules.pj.models import PjAuth, PjProject, PjType
from erp.modules.sy.models import SyUser

from .costkit import YM, acc, close_run, cogs_slip, project, system_ctx, unit_cost
from tests.ac.slipkit import acct, make_slip

P = "/api/v1/co/FrmWCOPjtCogsList"


def _q(c, a, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": YM, "ym_to": YM, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def _sales(s, no, d, amount, p, unit_seq, *, approved=True):
    """세금계산서(매출) 모양 전표: 외상매출금 / 제품매출(프로젝트·호기) / 부가세예수금."""
    slip = make_slip(s, no, d, [("10800", amount + amount // 10, 0, "C00001", p.pjt_seq), ("40100", 0, amount, None, p.pjt_seq),
                                ("25500", 0, amount // 10, None, None)], approved=approved)
    row = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq, AcSlipRow.acct_seq == acct(s, "40100").acct_seq)).one()
    row.unit_seq = unit_seq or None
    s.flush()
    return slip


def _data(db, no="TC-23001"):
    """7.7절 모양: 1호기를 12/15 납품, 매출 1,200 / 매출원가 = 재료 300 + 노무 40 + 경비 21.7(정수로 22). 2호기는 재공으로 남는다."""
    with system_ctx(), db() as s:
        a = acc(s)
        p, us = project(s, no)
        run = close_run(s)
        u1, u2 = us[0].unit_seq, us[1].unit_seq
        d = date(2026, 12, 15)
        unit_cost(s, run, p, u1, "재료비", begin=250, direct=40, alloc=10, cogs=300, deliv=d)
        unit_cost(s, run, p, u1, "노무비", begin=20, direct=15, alloc=5, cogs=40, deliv=d)
        unit_cost(s, run, p, u1, "경비", begin=10, direct=8, alloc=4, cogs=22, deliv=d)
        unit_cost(s, run, p, u2, "재료비", begin=100, direct=30, alloc=10)  # 매출원가 0: 나오지 않는다
        sales = _sales(s, "20261215-9201", d, 1200, p, u1)
        cogs = make_slip(s, "20261231-9201", date(2026, 12, 31), [("45500", 362, 0, None, p.pjt_seq), ("16900", 0, 362, None, p.pjt_seq)])
        cogs_slip(s, run, p, u1, cogs.slip_seq)
        return a, p.pjt_seq, u1, u2, cogs.slip_seq, cogs.slip_no, sales


def test_def(admin):  # 5.23 조회조건·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회"
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월(시작)", "원가연월(끝)", "프로젝트유형", "프로젝트"]
    sh = d["sheets"][0]
    assert sh["total_row"] and sh["dblclick_jump"] == "to_slip"
    assert [x["label"] for x in sh["columns"] if not x.get("hidden")] == [
        "원가연월", "프로젝트번호", "호기품명", "매출원가계상시점", "납품일", "매출액", "매출원가", "매출원가 재료비", "매출원가 노무비", "매출원가 경비",
        "매출총이익", "이익률", "매출원가 전표번호"]
    assert [j["id"] for j in d["jumps"]] == ["to_slip", "to_project"]


def test_rows_sales_gross_profit_and_slip(admin, db):  # 5.23·7.7: 납품한 호기의 매출액 − 매출원가 = 매출총이익
    a, pjt, u1, u2, slip_seq, slip_no, _ = _data(db)
    sh = _q(admin, a, pjt_seq=pjt)
    (r,) = sh["rows"]  # 2호기는 매출원가 0이라 줄이 없다
    assert (r["yyyymm"], r["pjt_no"], r["unit_seq"]) == (YM, "TC-23001", u1) and r["unit_name"].endswith("1호기")
    assert r["cogs_point_nm"] == "매출액 발생시"  # 프로젝트유형의 매출원가계상시점이 비어 있으면
    assert str(r["deliv_date"]) == "2026-12-15"
    assert (r["mat_amt"], r["labor_amt"], r["exp_amt"], r["cogs_amt"]) == (300, 40, 22, 362)
    assert r["sales_amt"] == 1200 and r["gross_amt"] == 838
    assert Decimal(str(r["profit_rate"])) == Decimal("69.83")  # 838 ÷ 1200
    assert r["slip_no"] == slip_no and r["slip_seq"] == slip_seq
    t = sh["total"]
    assert (t["pjt_no"], t["sales_amt"], t["cogs_amt"], t["gross_amt"]) == ("합계", 1200, 362, 838)


def test_sales_only_approved_same_month_same_unit(admin, db):  # 5.23 매출액: 05 승인 매출 전표, 그 달·그 호기
    a, pjt, u1, u2, *_ = _data(db)
    with system_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt)).one()
        _sales(s, "20261216-9202", date(2026, 12, 16), 500, p, u1, approved=False)  # 미승인
        _sales(s, "20261117-9202", date(2026, 11, 17), 700, p, u1)  # 다른 달
        _sales(s, "20261218-9202", date(2026, 12, 18), 900, p, u2)  # 다른 호기
    (r,) = _q(admin, a, pjt_seq=pjt)["rows"]
    assert r["sales_amt"] == 1200 and r["gross_amt"] == 838


def test_monthly_point_type_and_common_unit(admin, db):  # 7.7 `매월` 유형: 호기 없는 프로젝트가 매달 매출원가가 된다
    a, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, _us = project(s, "TC-23002", units=0)
        t = s.get(PjType, p2.type_seq)
        t.cogs_point_cd = code("7007", "매월")
        unit_cost(s, close_run(s), p2, 0, "재료비", begin=0, direct=168, cogs=168)
        slip = make_slip(s, "20261231-9203", date(2026, 12, 31), [("40400", 0, 240, None, p2.pjt_seq), ("10800", 240, 0, "C00001", p2.pjt_seq)])
        pjt2 = p2.pjt_seq
    (r,) = _q(admin, a, pjt_seq=pjt2)["rows"]
    assert r["unit_seq"] == 0 and r["unit_name"] == "(공통)" and r["cogs_point_nm"] == "매월"
    assert (r["cogs_amt"], r["sales_amt"], r["gross_amt"]) == (168, 240, 72) and r["slip_no"] is None  # 호기 없는 줄의 매출은 호기가 빈 행


def test_zero_sales_has_no_rate(admin, db):  # 5.23 이익률: 매출액이 0이면 비운다
    a, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, us = project(s, "TC-23003")
        unit_cost(s, close_run(s), p2, us[0].unit_seq, "재료비", direct=50, cogs=50)
        pjt2 = p2.pjt_seq
    (r,) = _q(admin, a, pjt_seq=pjt2)["rows"]
    assert r["sales_amt"] == 0 and r["gross_amt"] == -50 and r["profit_rate"] is None


def test_period_and_ordering(admin, db):  # 5.23 원가연월~
    a, pjt, u1, *_ = _data(db)
    with system_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt)).one()
        unit_cost(s, close_run(s, "202611"), p, u1, "재료비", direct=5, cogs=5, ym="202611")
    rows = _q(admin, a, ym_from="202611", pjt_seq=pjt)["rows"]
    assert [(r["yyyymm"], r["cogs_amt"]) for r in rows] == [("202611", 5), (YM, 362)]
    assert [r["yyyymm"] for r in _q(admin, a, pjt_seq=pjt)["rows"]] == [YM]


def test_completed_project_is_included_and_type_filter(admin, db):  # 5.23: 완료 프로젝트의 매출원가도 보인다
    a, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, us = project(s, "TC-23004", status="완료")
        unit_cost(s, close_run(s), p2, us[0].unit_seq, "재료비", direct=9, cogs=9)
        type2 = p2.type_seq
    assert [r["pjt_no"] for r in _q(admin, a, type_seq=type2)["rows"]] == ["TC-23004"]
    assert _q(admin, 999999)["rows"] == []


def test_project_data_authority_and_permissions(admin, db, make_user, login_as):  # 8절·02 8.3
    a, pjt, *_ = _data(db)
    uid = make_user("pm23", ["프로젝트"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
    c = login_as("pm23")
    assert [r["pjt_no"] for r in _q(c, a)["rows"]] == ["TC-23001"]
    make_user("nopm23", ["프로젝트"])
    assert _q(login_as("nopm23"), a)["rows"] == []  # 권한을 못 받은 프로젝트 PM은 아무것도 못 본다
    make_user("nogrp23", [])
    assert login_as("nogrp23").get(f"{P}/def").status_code == 403


def test_jumps(admin, db):
    a, pjt, u1, u2, slip_seq, slip_no, _ = _data(db)
    r = admin.post(f"{P}/jump/to_slip", json={"rows": [{"slip_seq": slip_seq}]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWACSlip", "key": {"slip_seq": slip_seq}}
    assert admin.post(f"{P}/jump/to_slip", json={"rows": [{"slip_seq": None}]}).status_code == 422
    assert admin.post(f"{P}/jump/to_project", json={"rows": [{"pjt_seq": pjt}]}).json()["key"]["pjt_seq"] == pjt
