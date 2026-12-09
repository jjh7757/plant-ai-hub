"""작업공수조회 (ERP 04 5.4.4절, 7.5절 "공수 수신") + IF-MES-04 수신."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    LABOR_LIST, LABOR_PATH, RESULT_PATH, add_wbs, emp_no, labor_body, labors_of, make_plan, make_producible_item, make_workorders, mes_in, ok,
    result_body, result_of, sys_ctx,
)  # noqa: F401


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


@pytest.fixture()
def env(admin, db, mes_in):
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TLB-001")
    wbs = add_wbs(db, pjt.pjt_seq)
    plan = make_plan(admin, db, item, "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)
    wos = make_workorders(admin, db, plan)
    return {"pjt": pjt, "wos": wos}


def result(mes_in, wo, no="WR202701050201", seq=1, good="5", **kw):
    r = mes_in(RESULT_PATH, result_body(wo["wo_no"], no, seq, good=good, **kw))
    assert r.status_code == 200, r.text


def labor(mes_in, no, wo, emp, minutes=120, seq=1, **kw):
    return mes_in(LABOR_PATH, labor_body(no, wo["wo_no"], emp, minutes, seq, **kw))


def query(c, **cond):
    return ok(c.post(f"{LABOR_LIST}/query", json={"cond": cond}))["sheets"]["list"]


def test_definition_matches_design(admin):  # 5.4.4 조회조건·시트 열
    d = admin.get(f"{LABOR_LIST}/def").json()["def"]
    assert d["buttons"] == ["query"]
    assert [c["label"] for c in d["cond"]] == ["작업일(부터)", "작업일(까지)", "생산부서", "워크센터", "사번", "프로젝트", "호기", "WBS"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업일", "사번", "작업자명", "워크센터", "공정", "작업지시번호", "프로젝트번호", "호기품명", "WBS", "작업시간(분)", "작업공수", "실적번호"]
    assert d["sheets"][0]["total_row"] is True


def test_labor_is_saved_per_result_and_emp(admin, db, env, mes_in):  # 7.5 공수 수신: 실적번호 + 사번 단위로 덮어쓴다
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    e0, e1 = emp_no(db, 0), emp_no(db, 1)
    assert labor(mes_in, "WR202701050201", w1, e0, 120).json()["processed"] == 1
    assert labor(mes_in, "WR202701050201", w1, e1, 60).json()["processed"] == 1
    res = result_of(db, "WR202701050201")
    rows = labors_of(db, res["result_seq"])
    assert len(rows) == 2 and {r["work_min"] for r in rows} == {120, 60}
    r0 = next(r for r in rows if r["work_min"] == 120)
    assert r0["labor_hr"] == Decimal(2) and r0["pjt_seq"] == env["pjt"].pjt_seq and r0["wbs_key"] and r0["wo_seq"] == w1["wo_seq"]
    assert res["labor_hr"] == Decimal(3)  # 작업자별 합이 실적의 작업공수(7.5 작업공수)
    labor(mes_in, "WR202701050201", w1, e0, 180)  # 같은 키는 덮어쓴다
    assert len(labors_of(db, res["result_seq"])) == 2
    assert result_of(db, "WR202701050201")["labor_hr"] == Decimal(4)


def test_labor_hr_defaults_to_minutes_over_60(admin, db, env, mes_in):  # 7.5 작업공수
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    r = mes_in(LABOR_PATH, {"result_no": "WR202701050201", "wo_no": w1["wo_no"], "emp_no": emp_no(db), "work_min": 90, "worker_cnt": 1,
                            "result_seq_no": 1})
    assert r.status_code == 200
    assert labors_of(db, result_of(db, "WR202701050201")["result_seq"])[0]["labor_hr"] == Decimal("1.5")


def test_older_result_seq_is_ignored(admin, db, env, mes_in):  # 7.5 공수 수신: 저장된 순번보다 작으면 무시한다(늦게 닿은 옛 공수)
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    result(mes_in, w1, seq=2, good="5", proc_done=False)
    e0 = emp_no(db)
    labor(mes_in, "WR202701050201", w1, e0, 120, seq=2)
    old = labor(mes_in, "WR202701050201", w1, e0, 30, seq=1).json()
    assert old["skipped"] == 1 and labors_of(db, result_of(db, "WR202701050201")["result_seq"])[0]["work_min"] == 120
    same = labor(mes_in, "WR202701050201", w1, e0, 150, seq=2).json()  # 같은 순번은 받는다(저장된 것보다 작지 않다)
    assert same["processed"] == 1 and labors_of(db, result_of(db, "WR202701050201")["result_seq"])[0]["work_min"] == 150


def test_removed_worker_arrives_as_zero(admin, db, env, mes_in):  # 7.5 공수 수신: 정정으로 빠진 사람은 0으로 덮어쓴다
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    e0, e1 = emp_no(db, 0), emp_no(db, 1)
    labor(mes_in, "WR202701050201", w1, e0, 120)
    labor(mes_in, "WR202701050201", w1, e1, 60)
    result(mes_in, w1, seq=2, good="5", proc_done=False)
    labor(mes_in, "WR202701050201", w1, e1, 0, seq=2, labor_hr="0")
    rows = {r["emp_seq"]: r for r in labors_of(db, result_of(db, "WR202701050201")["result_seq"])}
    assert sorted(r["work_min"] for r in rows.values()) == [0, 120]
    assert result_of(db, "WR202701050201")["labor_hr"] == Decimal(2)


def test_labor_before_result_is_held_until_result_arrives(admin, db, env, mes_in):  # 7.5 공수 수신: 실적보다 먼저 오면 대기열에 두고 실적이 오면 다시 처리
    w1 = env["wos"][0]
    e0 = emp_no(db)
    r = labor(mes_in, "WR202701050202", w1, e0, 120).json()
    assert r["held"] == 1
    with db() as s:
        o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-04")).one()
        assert o.hold_reason == "실적 없음 WR202701050202" and o.state == code("1010", "보류", session=s)
    result(mes_in, w1, "WR202701050202", good="5", proc_done=False)
    with db() as s:
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-04")).one().state == code("1010", "대기", session=s)
    with sys_ctx():
        dispatch_due()
    rows = labors_of(db, result_of(db, "WR202701050202")["result_seq"])
    assert len(rows) == 1 and rows[0]["work_min"] == 120


def test_labor_of_closed_month_is_held(admin, db, env, mes_in):  # 7.5 마감월 실적(공수도 보류)
    from .test_FrmWPDWorkResult import close_production, open_production

    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    close_production(db)
    r = labor(mes_in, "WR202701050201", w1, emp_no(db), 120).json()
    assert r["held"] == 1 and labors_of(db, result_of(db, "WR202701050201")["result_seq"]) == []
    open_production(db)


def test_unknown_emp_and_wrong_body_are_refused(admin, db, env, mes_in):  # 7.5 작업자를 못 찾을 때 / 본문 검사
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    r = labor(mes_in, "WR202701050201", w1, "NOEMP", 10)
    assert r.status_code == 404 and r.json()["code"] == "emp_not_found"
    r = mes_in(LABOR_PATH, {"result_no": "WR202701050201", "emp_no": emp_no(db)})
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    r = labor(mes_in, "WR202701050201", {"wo_no": "OTHER"}, emp_no(db), 10)
    assert r.status_code == 422 and r.json()["code"] == "key_changed"


def test_canceled_result_gets_no_labor(admin, db, env, mes_in):  # 7.5 수신 키: 취소된 실적의 공수는 받지 않는다
    w1 = env["wos"][0]
    result(mes_in, w1, good="5")
    result(mes_in, w1, seq=2, good="5", is_canceled=True)
    assert labor(mes_in, "WR202701050201", w1, emp_no(db), 60, seq=2).json()["skipped"] == 1


def test_manual_result_is_refused_for_mes_labor(admin, db, env, mes_in):  # 5.4.1 ERP 실적 번호에는 MES 공수를 받지 않는다
    from .plankit import RESULT

    w1 = env["wos"][0]
    bu = ok(admin.post("/api/v1/pd/FrmWPDWorkOrderList/query", json={"cond": {"wo_no": w1["wo_no"]}}))["sheets"]["list"]["rows"][0]["biz_unit_seq"]
    admin.post(f"{RESULT}/save", json={"head": {"biz_unit_seq": bu, "work_date": "2027-01-05"},
                                       "sheets": {"sheet1": [{"_state": "A", "wo_seq": w1["wo_seq"], "good_qty": "1"}]}})
    no = ok(admin.post(f"{RESULT}/query", json={"cond": {"biz_unit_seq": bu, "work_date": "2027-01-05"}}))["sheets"]["sheet1"]["rows"][0]["result_no"]
    assert labor(mes_in, no, w1, emp_no(db), 10).status_code == 409


def test_list_filters_and_total(admin, db, env, mes_in):  # 5.4.4 조회조건·첫 행 합계, 06이 읽는 축
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False, work_date="2027-01-05")
    result(mes_in, w1, "WR202701060201", good="5", proc_done=False, work_date="2027-01-06")
    e0, e1 = emp_no(db, 0), emp_no(db, 1)
    labor(mes_in, "WR202701050201", w1, e0, 120)
    labor(mes_in, "WR202701050201", w1, e1, 60)
    labor(mes_in, "WR202701060201", w1, e0, 30)
    rows = query(admin, work_date_from="2027-01-05", work_date_to="2027-01-06", pjt_seq=env["pjt"].pjt_seq)
    assert len(rows["rows"]) == 3
    assert rows["total"]["work_min"] == 210 and rows["total"]["labor_hr"] == "3.5"
    first = rows["rows"][0]
    assert first["emp_name"] and first["wo_no"] == w1["wo_no"] and first["pjt_cd"] == env["pjt"].pjt_no and first["wbs_name"] == "시험 작업"
    assert first["wc_cd"] and first["proc_cd"] == "P50" and first["result_no"] == "WR202701050201"
    e0row = next(r for r in rows["rows"] if r["emp_no"] == e0)
    only = query(admin, emp_seq=e0row["emp_seq"], work_date_from="2027-01-06", work_date_to="2027-01-06")
    assert [r["result_no"] for r in only["rows"]] == ["WR202701060201"]
    assert query(admin, wbs_name="시험")["rows"] and query(admin, wbs_name="없는작업")["rows"] == []
    assert len(query(admin, unit_seq=env["pjt"].unit_seqs[0], work_date_from="2027-01-05", work_date_to="2027-01-05")["rows"]) == 2


def test_canceled_result_labor_is_gone(admin, db, env, mes_in):  # 5.4.4 + 7.5: 취소하면 공수도 되돌린다
    w1 = env["wos"][0]
    result(mes_in, w1, good="5")
    labor(mes_in, "WR202701050201", w1, emp_no(db), 60)
    result(mes_in, w1, seq=2, good="5", is_canceled=True)
    assert query(admin, work_date_from="2027-01-05", work_date_to="2027-01-05", pjt_seq=env["pjt"].pjt_seq)["rows"] == []


def test_data_authority_hides_other_projects(admin, db, env, mes_in, make_user, login_as):  # 7.1 프로젝트 권한
    w1 = env["wos"][0]
    result(mes_in, w1, good="5", proc_done=False)
    labor(mes_in, "WR202701050201", w1, emp_no(db), 60)
    make_user("viewer2", ["생산"])
    assert query(login_as("viewer2"), work_date_from="2027-01-05", work_date_to="2027-01-05")["rows"] == []
    assert len(query(admin, work_date_from="2027-01-05", work_date_to="2027-01-05")["rows"]) == 1
    with db() as s:
        assert s.scalars(select(HrEmp)).first()
