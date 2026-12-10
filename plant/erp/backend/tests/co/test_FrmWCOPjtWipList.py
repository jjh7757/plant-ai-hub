"""프로젝트재공현황 (ERP 06 5.22절, 7.10절 결산 후 체크 1번, 8절)."""

from datetime import date

from erp.modules.pj.models import PjAuth
from erp.modules.sy.models import SyUser

from .costkit import YM, acc, close_run, project, system_ctx, unit_cost
from tests.ac.slipkit import make_slip

P = "/api/v1/co/FrmWCOPjtWipList"


def _q(c, a, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def _data(db, no="TC-22001", slip=True):
    """1호기 기말재공 = 재료 100 + 노무 20 + 경비 10 = 130, 2호기 = 재료 70, 3호기는 기말재공 0(나오지 않는다), 공통 잔여(호기 0) = 경비 5. 합 205."""
    with system_ctx(), db() as s:
        a = acc(s)
        p, us = project(s, no, units=3)
        r10, r12 = close_run(s, "202610"), close_run(s, YM)
        u1, u2, u3 = (u.unit_seq for u in us)
        us[0].deliv_plan_date = date(2027, 3, 31)
        unit_cost(s, r10, p, u1, "재료비", direct=10, end=10)  # 처음 원가 발생: 2026-10
        unit_cost(s, r12, p, u1, "재료비", begin=10, direct=90)
        unit_cost(s, r12, p, u1, "노무비", direct=20)
        unit_cost(s, r12, p, u1, "경비", direct=10)
        unit_cost(s, r12, p, u2, "재료비", direct=70)
        unit_cost(s, r12, p, u3, "재료비", begin=50, direct=0, cogs=50)  # 매출원가로 넘어가 기말 0
        unit_cost(s, r12, p, 0, "경비", alloc=5)
        if slip:
            make_slip(s, "20261231-9101", date(2026, 12, 31), [("16900", 205, 0, None, p.pjt_seq), ("59100", 0, 205, None, None)])
        return a, p.pjt_seq, u1, u2, u3


def test_def(admin):  # 5.22 조회조건·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회"
    assert [c["label"] for c in d["cond"]] == ["회계단위", "기준연월", "프로젝트유형", "프로젝트"]
    assert [c["required"] for c in d["cond"]] == [True, True, False, False]
    sh = d["sheets"][0]
    assert sh["total_row"]
    assert [x["label"] for x in sh["columns"] if not x.get("hidden")] == [
        "프로젝트번호", "호기품명", "납품예정일", "납품일", "기말재공금액", "그중 재료비", "그중 노무비", "그중 경비", "재공 경과월수", "재공품 계정 잔액"]


def test_rows_total_and_gl_match(admin, db):  # 5.22: 합계가 재공품 계정 잔액과 같다
    a, pjt, u1, u2, u3 = _data(db)
    sh = _q(admin, a)
    rows = {r["unit_seq"]: r for r in sh["rows"] if r["pjt_no"] == "TC-22001"}
    assert set(rows) == {u1, u2, 0}  # 기말재공 0인 3호기는 뺀다
    r1 = rows[u1]
    assert (r1["end_wip"], r1["mat_amt"], r1["labor_amt"], r1["exp_amt"]) == (130, 100, 20, 10)
    assert str(r1["deliv_plan_date"]) == "2027-03-31" and r1["deliv_date"] is None
    assert rows[u2]["end_wip"] == 70 and rows[0]["end_wip"] == 5 and rows[0]["unit_name"] == "(공통)"
    t = sh["total"]
    assert t["pjt_no"] == "합계" and t["end_wip"] == 205 and (t["mat_amt"], t["labor_amt"], t["exp_amt"]) == (170, 20, 15)
    assert t["gl_wip_amt"] == 205 and t["balanced"] is True


def test_total_differs_from_gl_is_flagged(admin, db):  # 5.22: 다르면 빨간색(balanced 거짓)
    a, *_ = _data(db, slip=False)
    with system_ctx(), db() as s:
        make_slip(s, "20261231-9102", date(2026, 12, 31), [("16900", 200, 0, None, None), ("59100", 0, 200, None, None)])
    t = _q(admin, a)["total"]
    assert t["end_wip"] == 205 and t["gl_wip_amt"] == 200 and t["balanced"] is False


def test_gl_counts_only_approved_slips_up_to_month_end(admin, db):  # 5.22: 승인 전표, 그 달 끝까지
    a, *_ = _data(db)
    with system_ctx(), db() as s:
        make_slip(s, "20261215-9103", date(2026, 12, 15), [("16900", 999, 0, None, None), ("59100", 0, 999, None, None)], approved=False)
        make_slip(s, "20270105-9103", date(2027, 1, 5), [("16900", 888, 0, None, None), ("59100", 0, 888, None, None)])
    t = _q(admin, a)["total"]
    assert t["gl_wip_amt"] == 205 and t["balanced"] is True


def test_wip_months(admin, db):  # 5.22 재공 경과월수: 기준연월 − 처음 원가가 생긴 달
    a, pjt, u1, u2, u3 = _data(db)
    rows = {r["unit_seq"]: r for r in _q(admin, a)["rows"] if r["pjt_no"] == "TC-22001"}
    assert rows[u1]["wip_months"] == 2 and rows[u2]["wip_months"] == 0 and rows[0]["wip_months"] == 0


def test_other_month_uses_that_months_ending(admin, db):  # 5.22 기준연월
    a, pjt, u1, u2, u3 = _data(db)
    sh = _q(admin, a, yyyymm="202610")
    r = [x for x in sh["rows"] if x["pjt_no"] == "TC-22001"]
    assert [(x["unit_seq"], x["end_wip"], x["wip_months"]) for x in r] == [(u1, 10, 0)]


def test_filter_makes_gl_comparison_meaningless(admin, db):  # 5.22: 좁히면 계정 잔액과 견줄 수 없다
    a, pjt, *_ = _data(db)
    sh = _q(admin, a, pjt_seq=pjt)
    assert sh["total"]["end_wip"] == 205 and sh["total"]["balanced"] is None
    assert _q(admin, 999999)["rows"] == []


def test_project_data_authority(admin, db, make_user, login_as):  # 8절·02 8.3
    a, pjt, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, us2 = project(s, "TC-22002")
        unit_cost(s, close_run(s), p2, us2[0].unit_seq, "재료비", direct=3)
        pjt2 = p2.pjt_seq
    uid = make_user("pm22", ["프로젝트"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
    c = login_as("pm22")
    sh = _q(c, a)
    assert {r["pjt_no"] for r in sh["rows"]} == {"TC-22001"} and sh["total"]["balanced"] is None  # 일부 프로젝트만 보면 전체 잔액과 견주지 않는다
    assert c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM, "pjt_seq": pjt2}}).status_code == 403


def test_jump_to_project(admin, db):
    a, pjt, *_ = _data(db)
    r = admin.post(f"{P}/jump/to_project", json={"rows": [{"pjt_seq": pjt}]})
    assert r.status_code == 200 and r.json()["key"]["pjt_seq"] == pjt


def test_gl_wip_amount_only_for_users_who_see_all_projects(admin, db, make_user, login_as):  # 02 8.3: 일부 프로젝트만 보는 사람에게 전체 잔액을 내지 않는다
    a, pjt, *_ = _data(db)
    assert _q(admin, a)["total"]["gl_wip_amt"] == 205
    uid = make_user("pm23", ["프로젝트"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
    assert _q(login_as("pm23"), a)["total"]["gl_wip_amt"] is None
