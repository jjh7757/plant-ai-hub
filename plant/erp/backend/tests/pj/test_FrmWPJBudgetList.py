"""프로젝트실행예산조회 (ERP 02 5.4절 S28)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.hr.models import HrEmp
from erp.modules.pj.models import PjAuth, PjProject

from .budgetkit import LIST, P, accts, confirm_direct, head_of, row, save_budget, with_bu
from .projectkit import make_confirmed_project


@pytest.fixture()
def A(db):
    return accts(db)


def mk(admin, db, A, n: int, rows):
    pj = with_bu(db, make_confirmed_project(admin, db, units=1, price="1000000"))
    k = save_budget(admin, pj, rows)["key"]
    return pj, k


def query(c, **cond):
    r = c.post(f"{LIST}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def mine(sheet, *pjts):
    nos = {p.pjt_no for p in pjts}
    return [r for r in sheet["rows"] if r["pjt_no"] in nos]


def test_definition_matches_design(admin):  # 5.4 S28 조건·시트
    d = admin.get(f"{LIST}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == ["사업단위", "프로젝트유형", "작성부서", "프로젝트", "프로젝트번호", "완료프로젝트 포함", "중단프로젝트 포함", "차수조회"]
    sh = d["sheets"][0]
    assert [c["label"] for c in sh["columns"] if not c.get("hidden")] == ["프로젝트", "차수", "확정여부", "결재상태", "합계금액"]
    assert sh["total_row"] is True and sh["dblclick_jump"] == "to_budget" and sh["editable"] is False
    assert d["jumps"][0]["target"] == "FrmWPJBudget"


def test_rows_and_two_level_account_columns(admin, db, A):  # 2단 머리는 `예산분류 예산과목` 열로 늘어놓는다
    p1, k1 = mk(admin, db, A, 1, [row(A["직접재료비"], 1800), row(A["직접노무비"], 200)])
    p2, k2 = mk(admin, db, A, 2, [row(A["운반비"], 30)])
    confirm_direct(db, k1["budget_seq"])
    sh = query(admin, pjt_no=p1.pjt_no)
    labels = [c["label"] for c in sh["columns"] if not c.get("hidden")]
    assert labels[:5] == ["프로젝트", "차수", "확정여부", "결재상태", "합계금액"]
    assert "재료비 직접재료비" in labels and "노무비 직접노무비" in labels and "경비 운반비" in labels
    assert labels.index("재료비 직접재료비") < labels.index("노무비 직접노무비") < labels.index("경비 운반비")  # 예산구조 순서
    cols = {c["label"]: c["name"] for c in sh["columns"]}
    r = mine(sh, p1)[0]
    assert r["rev"] == 0 and r["is_confirmed"] is True and r["appr_status_nm"] == "상신전" and r["total_amt"] == 2000
    assert r["pjt_cd"] == p1.pjt_no and r["budget_seq"] == k1["budget_seq"]
    assert r[cols["재료비 직접재료비"]] == 1800 and r[cols["노무비 직접노무비"]] == 200 and r[cols["경비 운반비"]] is None
    both = query(admin)
    assert len(mine(both, p1, p2)) == 2
    assert both["total"]["total_amt"] >= 2030 and both["total"][cols["재료비 직접재료비"]] >= 1800  # 첫 행(합계)


def test_filters_and_all_revisions(admin, db, A):  # 조건: 차수조회, 완료·중단 포함
    p1, k1 = mk(admin, db, A, 1, [row(A["직접재료비"], 100)])
    p2, _ = mk(admin, db, A, 2, [row(A["직접재료비"], 5)])
    confirm_direct(db, k1["budget_seq"])
    q = admin.get(f"{P}/def")  # 새 차수를 만든다(차수조회 시험용)
    assert q.status_code == 200
    from .test_FrmWPJBudget import rev_new

    new = rev_new(admin, k1, "증액").json()["open"]["key"]
    last = query(admin, pjt_no=p1.pjt_no)
    assert [(r["rev"], r["budget_seq"]) for r in last["rows"]] == [(1, new["budget_seq"])]  # 기본은 최종 차수만
    allrev = query(admin, pjt_no=p1.pjt_no, all_rev=True)
    assert [r["rev"] for r in allrev["rows"]] == [0, 1] and [r["is_confirmed"] for r in allrev["rows"]] == [True, False]
    with db() as s:
        for p, st in ((p1, "완료"), (p2, "중단")):
            s.scalars(select(PjProject).where(PjProject.pjt_seq == p.pjt_seq, PjProject.is_current == True)).one().status_cd = code("7003", st)  # noqa: E712
    assert not mine(query(admin), p1, p2)
    assert [r["pjt_no"] for r in mine(query(admin, include_done=True), p1, p2)] == [p1.pjt_no]
    assert [r["pjt_no"] for r in mine(query(admin, include_stop=True), p1, p2)] == [p2.pjt_no]
    assert len(mine(query(admin, include_done=True, include_stop=True), p1, p2)) == 2
    assert query(admin, include_done=True, pjt_seq=p1.pjt_seq)["rows"][0]["pjt_no"] == p1.pjt_no  # 프로젝트 조건


def test_filter_by_type_dept_and_wildcard(admin, db, A):
    p1, _ = mk(admin, db, A, 1, [row(A["운반비"], 1)])
    with db() as s:
        t = s.scalars(select(PjProject.type_seq).where(PjProject.pjt_seq == p1.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
    assert [r["pjt_no"] for r in mine(query(admin, type_seq=t), p1)] == [p1.pjt_no]
    assert not mine(query(admin, type_seq=t + 999), p1)
    assert [r["pjt_no"] for r in mine(query(admin, pjt_no=p1.pjt_no[:8] + "%"), p1)] == [p1.pjt_no]
    assert not mine(query(admin, write_dept_seq=999999), p1)


def test_jump_opens_budget_by_key(admin, db, A):  # 행 더블클릭 → S27
    p1, k1 = mk(admin, db, A, 1, [row(A["운반비"], 1)])
    r = admin.post(f"{LIST}/jump/to_budget", json={"rows": [{"budget_seq": k1["budget_seq"]}]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWPJBudget", "key": {"budget_seq": k1["budget_seq"]}}
    q = admin.post(f"{P}/query", json={"cond": {}, "key": r.json()["key"]}).json()
    assert q["head"]["pjt_no"] == p1.pjt_no


def test_only_authorized_projects_and_read_only_group(admin, db, A, make_user, login_as):  # 8.3 프로젝트 데이터 권한, 8.1 원가는 읽기
    p1, _ = mk(admin, db, A, 1, [row(A["운반비"], 1)])
    p2, _ = mk(admin, db, A, 2, [row(A["운반비"], 2)])
    make_user("bl_cost", ["원가"])
    cost = login_as("bl_cost")
    assert cost.get(f"{LIST}/def").json()["auth"]["can_read"]
    assert not mine(query(cost), p1, p2)  # 프로젝트권한이 없으면 보이지 않는다
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ebl_cost")).one()
        s.add(PjAuth(pjt_seq=p1.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert [r["pjt_no"] for r in mine(query(cost), p1, p2)] == [p1.pjt_no]
    make_user("bl_acct", ["회계"])  # 회계도 읽기
    assert login_as("bl_acct").get(f"{LIST}/def").json()["auth"]["can_read"]
    make_user("bl_out", ["구매/수입"])
    assert login_as("bl_out").get(f"{LIST}/def").json()["auth"]["can_read"]
    _ = head_of
