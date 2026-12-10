"""프로젝트별원가조회 (ERP 06 5.21절, 7.5절, 8절)."""

from sqlalchemy import select

from erp.modules.pj.models import PjAuth, PjBudgetAcct
from erp.modules.sy.models import SyUser

from .costkit import YM, acc, close_run, pjt_cost, project, system_ctx, unit_cost

P = "/api/v1/co/FrmWCOPjtCostList"


def _q(c, a, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": YM, "ym_to": YM, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def _data(db, no="TC-21001"):
    """호기 둘. 1호기: 전월재공 120(재료 100·노무 20), 투입 75, 매출원가 150, 기말 45 / 2호기: 전월재공 200, 투입 40, 기말 240."""
    with system_ctx(), db() as s:
        a = acc(s)
        p, us = project(s, no)
        r11, r12 = close_run(s, "202611"), close_run(s, YM)
        u1, u2 = us[0].unit_seq, us[1].unit_seq
        unit_cost(s, r11, p, u2, "재료비", begin=0, direct=150, alloc=50)  # 전월 결과(기말 200)
        unit_cost(s, r12, p, u1, "재료비", begin=100, direct=40, alloc=10, cogs=150)
        unit_cost(s, r12, p, u1, "노무비", begin=20, direct=10, alloc=5)
        unit_cost(s, r12, p, u1, "경비", begin=0, direct=4, alloc=6)
        unit_cost(s, r12, p, u2, "재료비", begin=200, direct=30, alloc=10)
        # 6.15: 아래 시트 자료. 외주가공비는 경비 안의 한 계정
        pjt_cost(s, r12, p, u1, "재료비", "원재료비(제조)", "자재출고", 40, budget_acct_seq=_ba(s, "직접재료비"))
        pjt_cost(s, r12, p, u1, "경비", "(제)외주가공비(제조)", "직접전표", 7, budget_acct_seq=_ba(s, "외주가공비"))
        pjt_cost(s, r12, p, u2, "경비", "(제)외주가공비(제조)", "직접전표", 3, budget_acct_seq=_ba(s, "외주가공비"))
        pjt_cost(s, r12, p, None, "경비", "(제)지급수수료(제조)", "호기배부", -20)  # 공통에서 빠지는 음수 행
        pjt_cost(s, r12, p, u1, "경비", "(제)지급수수료(제조)", "호기배부", 12)
        pjt_cost(s, r12, p, u2, "경비", "(제)지급수수료(제조)", "호기배부", 8)
        pjt_cost(s, None, p, u1, "경비", "(제)외주가공비(제조)", "직접전표", 99, prov=True)  # 일일 잠정 집계는 뺀다
        pjt_cost(s, r11, p, u2, "재료비", "원재료비(제조)", "자재출고", 150, ym="202611", budget_acct_seq=_ba(s, "직접재료비"))
        return a, p.pjt_seq, p.pjt_no, u1, u2


def _ba(s, name):
    return s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == name)).one().budget_acct_seq


def test_def(admin):  # 5.21 조회조건·위 시트 열·아래 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회"
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월(시작)", "원가연월(끝)", "프로젝트유형", "프로젝트", "책임부서", "책임자", "PM",
                                               "호기별로보기", "완료 프로젝트 포함"]
    c = {x["name"]: x for x in d["cond"]}
    assert c["acc_unit_seq"]["required"] and c["ym_from"]["required"] and c["ym_to"]["required"]
    top, low = d["sheets"]
    assert top["select_query"] and top["total_row"] and not top["editable"]
    assert [x["label"] for x in top["columns"] if not x.get("hidden")] == [
        "프로젝트번호", "프로젝트명", "호기품명", "전월재공금액", "당월투입금액", "당월투입 재료비", "당월투입 노무비", "당월투입 경비",
        "당월투입 그중 외주가공비", "그중 호기직접", "그중 공통배부", "매출원가", "기말재공금액", "누계투입금액"]
    assert all(x["amount"] for x in top["columns"] if x["type"] == "amount")
    assert [x["label"] for x in low["columns"] if not x.get("hidden")] == ["예산과목", "원가계정과목", "원가요소", "원천", "당월금액", "누계금액"]
    assert [j["id"] for j in d["jumps"]] == ["to_project"]


def test_required_conditions(admin):
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_project_rows_and_verification(admin, db):  # 5.21 위 시트, 검증식: 전월재공 + 당월투입 − 매출원가 = 기말재공
    a, pjt, no, u1, u2 = _data(db)
    sh = _q(admin, a, pjt_seq=pjt)
    (row,) = sh["rows"]
    assert row["pjt_no"] == no and row["unit_name"] is None and row["unit_seq"] == -1
    assert (row["begin_wip"], row["input_amt"], row["cogs_amt"], row["end_wip"]) == (320, 115, 150, 285)
    assert (row["mat_amt"], row["labor_amt"], row["exp_amt"]) == (90, 15, 10)  # 재료 50 + 40, 노무 15, 경비 10
    assert (row["direct_amt"], row["alloc_amt"]) == (84, 31)
    assert row["cum_amt"] == 75 + 240  # 누계 = 끝 달까지 (1호기 75, 2호기 200 + 40)
    assert row["outsrc_amt"] == 10  # 외주가공비 원가계정만, 잠정 집계(99)는 뺀다
    assert row["balanced"] is True and 320 + 115 - 150 == 285
    t = sh["total"]
    assert t["pjt_no"] == "합계" and t["end_wip"] == 285 and t["balanced"] is True


def test_by_unit(admin, db):  # 5.21 ☐호기별로보기: 호기마다 한 줄
    a, pjt, no, u1, u2 = _data(db)
    rows = {r["unit_seq"]: r for r in _q(admin, a, pjt_seq=pjt, by_unit=True)["rows"]}
    assert set(rows) == {u1, u2}
    r1, r2 = rows[u1], rows[u2]
    assert r1["unit_name"].endswith("1호기") and (r1["begin_wip"], r1["input_amt"], r1["cogs_amt"], r1["end_wip"]) == (120, 75, 150, 45)
    assert (r1["direct_amt"], r1["alloc_amt"], r1["outsrc_amt"], r1["cum_amt"]) == (54, 21, 7, 75)
    assert (r2["begin_wip"], r2["input_amt"], r2["cogs_amt"], r2["end_wip"], r2["outsrc_amt"], r2["cum_amt"]) == (200, 40, 0, 240, 3, 240)


def test_period_uses_first_and_last_month(admin, db):  # 5.21 기간: 전월재공은 기간 첫 달, 기말재공은 마지막 달, 투입·매출원가는 기간 합
    a, pjt, no, u1, u2 = _data(db)
    rows = {r["unit_seq"]: r for r in _q(admin, a, pjt_seq=pjt, by_unit=True, ym_from="202611")["rows"]}
    r2 = rows[u2]
    assert (r2["begin_wip"], r2["input_amt"], r2["end_wip"]) == (0, 200 + 40, 240)  # 11월 begin 0, 투입 200 + 40
    assert r2["cum_amt"] == 240 and r2["balanced"] is True


def test_broken_verification_is_flagged(admin, db):  # 5.21 검증식이 틀린 행
    a, pjt, no, u1, u2 = _data(db)
    with system_ctx(), db() as s:
        from erp.modules.co.models import CoUnitCost
        r = s.scalars(select(CoUnitCost).where(CoUnitCost.pjt_seq == pjt, CoUnitCost.unit_seq == u2, CoUnitCost.yyyymm == YM)).one()
        r.end_wip = 1
    sh = _q(admin, a, pjt_seq=pjt, by_unit=True)
    by = {r["unit_seq"]: r for r in sh["rows"]}
    assert by[u2]["balanced"] is False and by[u1]["balanced"] is True and sh["total"]["balanced"] is False


def test_detail_sheet(admin, db):  # 5.21 아래 시트: 예산과목·원가계정·원가요소·원천별 당월·누계
    a, pjt, no, u1, u2 = _data(db)

    def detail(unit):
        r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": YM, "ym_to": YM}, "key": {"pjt_seq": pjt, "unit_seq": unit},
                                           "from": "sheet1"})
        assert r.status_code == 200, r.text
        sh = r.json()["sheets"]
        assert "sheet1" not in sh
        return sh["detail"]

    whole = detail(-1)  # 프로젝트 전체: 호기배부의 짝(-20, 12, 8)은 합이 0이라 줄이 없다
    got = {(x["cost_acct_nm"], x["src_kind_nm"]): x for x in whole["rows"]}
    assert ("(제)지급수수료(제조)", "호기배부") not in got
    mat = got[("원재료비(제조)", "자재출고")]
    assert (mat["budget_acct_nm"], mat["cost_elem_nm"], mat["cur_amt"], mat["cum_amt"]) == ("직접재료비", "재료비", 40, 190)  # 누계에 11월 150
    out = got[("(제)외주가공비(제조)", "직접전표")]
    assert (out["cur_amt"], out["cum_amt"], out["budget_acct_nm"]) == (10, 10, "외주가공비")
    assert whole["total"]["cur_amt"] == 50  # 잠정 집계 99는 뺀다

    common = detail(0)  # 호기 없는 공통: 음수 행
    assert [(x["src_kind_nm"], x["cur_amt"]) for x in common["rows"]] == [("호기배부", -20)]
    assert common["rows"][0]["budget_acct_nm"] == "기타금액"  # 예산구조에 없는 원가계정

    one = detail(u1)  # 1호기
    assert {(x["cost_acct_nm"], x["cur_amt"]) for x in one["rows"]} == {("원재료비(제조)", 40), ("(제)외주가공비(제조)", 7), ("(제)지급수수료(제조)", 12)}


def test_filters_done_type_and_account_unit(admin, db):  # 5.21 ☐완료 프로젝트 포함, 프로젝트유형, 회계단위
    a, pjt, no, u1, u2 = _data(db)
    with system_ctx(), db() as s:
        p2, us2 = project(s, "TC-21002", status="완료")
        unit_cost(s, close_run(s), p2, us2[0].unit_seq, "재료비", begin=10, direct=5)
        type2 = p2.type_seq
        pjt2 = p2.pjt_seq
    nos = {r["pjt_no"] for r in _q(admin, a)["rows"]}
    assert "TC-21001" in nos and "TC-21002" not in nos  # 완료 프로젝트는 기본으로 뺀다
    assert "TC-21002" in {r["pjt_no"] for r in _q(admin, a, include_done=True)["rows"]}
    assert {r["pjt_no"] for r in _q(admin, a, include_done=True, type_seq=type2)["rows"]} == {"TC-21002"}
    assert _q(admin, a, pjt_seq=pjt2)["rows"] == []
    assert [r["pjt_no"] for r in _q(admin, a, pjt_seq=pjt2, include_done=True)["rows"]] == ["TC-21002"]
    assert _q(admin, 999999)["rows"] == []  # 다른 회계단위


def test_filter_by_resp_pm(admin, db):  # 5.21 책임부서·책임자·PM
    a, pjt, no, u1, u2 = _data(db)
    with system_ctx(), db() as s:
        from erp.modules.hr.models import HrEmp
        emp = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None)).order_by(HrEmp.emp_no)).first()
        from erp.modules.pj.models import PjProject
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt)).one()
        p.resp_emp_seq, p.resp_dept_seq, p.pm_emp_seq = emp.emp_seq, emp.dept_seq, emp.emp_seq
        e, d = emp.emp_seq, emp.dept_seq
    assert [r["pjt_no"] for r in _q(admin, a, resp_emp_seq=e)["rows"]] == ["TC-21001"]
    assert [r["pjt_no"] for r in _q(admin, a, pm_emp_seq=e, resp_dept_seq=d)["rows"]] == ["TC-21001"]
    assert _q(admin, a, pm_emp_seq=e + 100000)["rows"] == []


def test_project_data_authority(admin, db, make_user, login_as):  # 8절·02 8.3: 프로젝트 PM은 이 화면을 읽되 자기 프로젝트만 본다
    a, pjt, no, u1, u2 = _data(db)
    with system_ctx(), db() as s:
        p2, us2 = project(s, "TC-21003")
        unit_cost(s, close_run(s), p2, us2[0].unit_seq, "재료비", begin=1, direct=2)
        pjt2 = p2.pjt_seq
    uid = make_user("pm21", ["프로젝트"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
    c = login_as("pm21")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] is True
    assert [r["pjt_no"] for r in _q(c, a)["rows"]] == ["TC-21001"]  # 권한 없는 TC-21003은 안 나온다
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": YM, "ym_to": YM, "pjt_seq": pjt2}})
    assert r.status_code == 403
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": YM, "ym_to": YM}, "key": {"pjt_seq": pjt2, "unit_seq": -1}})
    assert r.status_code == 403  # 아래 시트도 같다
    j = c.post(f"{P}/jump/to_project", json={"rows": [{"pjt_seq": pjt2}]})
    assert j.status_code == 403


def test_no_access_without_group(make_user, login_as, db):  # 8절: 읽기 권한이 없으면 열 수 없다
    make_user("nogrp21", [])
    c = login_as("nogrp21")
    assert c.get(f"{P}/def").status_code == 403


def test_jump_to_project(admin, db):
    a, pjt, no, u1, u2 = _data(db)
    r = admin.post(f"{P}/jump/to_project", json={"rows": [{"pjt_seq": pjt}]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPJProject" and r.json()["key"]["pjt_seq"] == pjt
    assert admin.post(f"{P}/jump/to_project", json={"rows": []}).status_code == 422


def test_invalid_period(admin, db):
    a, *_ = _data(db)
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": "202612", "ym_to": "202611"}})
    assert r.status_code == 422


def test_outsourcing_column_follows_flag_not_name(admin, db):  # 5.21 그중 외주가공비는 원가계정의 구분 칸(is_outsource)이 정한다. 이름을 바꿔도 같다
    from erp.modules.co.models import CoCostAcct

    a, pjt, no, u1, u2 = _data(db, "TC-21009")
    with db() as s:
        ca = s.scalars(select(CoCostAcct).where(CoCostAcct.cost_acct_name == "(제)외주가공비(제조)")).one()
        assert ca.is_outsource is True  # seed가 채운다
        ca.cost_acct_name = "(제)임가공비(제조)"
        other = s.scalars(select(CoCostAcct).where(CoCostAcct.cost_acct_name == "(제)지급수수료(제조)")).one()
        assert other.is_outsource is False
        s.commit()
    (row,) = _q(admin, a, pjt_seq=pjt)["rows"]
    assert row["outsrc_amt"] == 10
    with db() as s:
        s.scalars(select(CoCostAcct).where(CoCostAcct.cost_acct_name == "(제)임가공비(제조)")).one().is_outsource = False
        s.commit()
    (row,) = _q(admin, a, pjt_seq=pjt)["rows"]
    assert row["outsrc_amt"] == 0
