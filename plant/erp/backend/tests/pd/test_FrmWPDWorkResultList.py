"""작업실적조회 (ERP 04 5.4.2절, 7.1절)."""

from decimal import Decimal

import pytest

from tests.pj.projectkit import make_confirmed_project

from .plankit import RESULT_LIST, RESULT_PATH, add_wbs, make_plan, make_producible_item, make_workorders, mes_in, ok, result_body  # noqa: F401


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


@pytest.fixture()
def env(admin, db, mes_in):
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TRL-001")
    wbs = add_wbs(db, pjt.pjt_seq)
    plan = make_plan(admin, db, item, "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)
    wos = make_workorders(admin, db, plan)
    plain = make_workorders(admin, db, make_plan(admin, db, make_producible_item(db, "TRL-002"), "5"))
    return {"pjt": pjt, "wos": wos, "plain": plain}


def recv(mes_in, wo, no, good, **kw):
    r = mes_in(RESULT_PATH, result_body(wo["wo_no"], no, 1, good=good, **kw))
    assert r.status_code == 200, r.text


def query(c, **cond):
    return ok(c.post(f"{RESULT_LIST}/query", json={"cond": cond}))["sheets"]["list"]


def test_definition_matches_design(admin):  # 5.4.2 버튼·조회조건·시트 열
    d = admin.get(f"{RESULT_LIST}/def").json()["def"]
    assert d["buttons"] == ["query"] and [j["label"] for j in d["jumps"]] == ["작업실적입력"]
    assert [c["label"] for c in d["cond"]] == ["작업일(부터)", "작업일(까지)", "생산부서", "워크센터", "공정", "작업지시번호", "제품명", "제품번호", "프로젝트",
                                              "호기", "원천"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업일", "실적번호", "작업지시번호", "워크센터", "공정", "공정차수", "제품명", "제품번호", "생산수량", "양품수량", "불량수량", "작업시간(분)", "작업인원",
        "작업공수", "대표작업자", "LotNo", "프로젝트번호", "호기품명", "WBS", "원천", "입고상태"]
    assert d["sheets"][0]["total_row"] is True


def test_query_filters_and_total(admin, db, env, mes_in):  # 5.4.2 조회조건, 첫 행 합계
    w1, p1 = env["wos"][0], env["plain"][0]
    recv(mes_in, w1, "WR202701050101", "6", bad="1", work_date="2027-01-05")
    recv(mes_in, w1, "WR202701060101", "4", work_date="2027-01-06")
    recv(mes_in, p1, "WR202701050102", "5", work_date="2027-01-05")
    rows = query(admin, work_date_from="2027-01-05", work_date_to="2027-01-06", wo_no=w1["wo_no"])
    assert [r["result_no"] for r in rows["rows"]] == ["WR202701050101", "WR202701060101"]
    t = rows["total"]
    assert t["prod_qty"] == "11" and t["good_qty"] == "10" and t["bad_qty"] == "1" and t["work_min"] == 240 and t["labor_hr"] == "8"
    first = rows["rows"][0]
    assert first["source_nm"] == "MES" and first["wo_no"] == w1["wo_no"] and first["wc_cd"] and first["proc_cd"] == "P50"
    assert first["pjt_cd"] == env["pjt"].pjt_no and first["wbs_name"] == "시험 작업" and first["unit_nm"]
    assert [r["result_no"] for r in query(admin, work_date_from="2027-01-06", work_date_to="2027-01-06", pjt_seq=env["pjt"].pjt_seq)["rows"]] == [
        "WR202701060101"]
    assert [r["result_no"] for r in query(admin, item_no="TRL-002")["rows"]] == ["WR202701050102"]
    assert query(admin, source=None, proc_seq=first["proc_seq"], wc_seq=first["wc_seq"], work_date_from="2027-01-05",
                 work_date_to="2027-01-05", item_name="TRL-001")["rows"][0]["result_no"] == "WR202701050101"


def test_canceled_results_are_hidden(admin, db, env, mes_in):  # 5.4.2: 취소된 실적은 나오지 않는다
    p1 = env["plain"][0]
    recv(mes_in, p1, "WR202701050103", "5")
    r = mes_in(RESULT_PATH, result_body(p1["wo_no"], "WR202701050103", 2, good="5", is_canceled=True))
    assert r.status_code == 200
    assert query(admin, wo_no=p1["wo_no"])["rows"] == []


def test_project_data_authority_hides_other_projects(admin, db, env, mes_in, make_user, login_as):  # 7.1 프로젝트 권한
    recv(mes_in, env["wos"][0], "WR202701050104", "5")
    recv(mes_in, env["plain"][0], "WR202701050105", "5")
    make_user("viewer1", ["생산"])
    rows = query(login_as("viewer1"), work_date_from="2027-01-05", work_date_to="2027-01-05")["rows"]
    nos = [r["result_no"] for r in rows]
    assert "WR202701050105" in nos and "WR202701050104" not in nos  # 권한 없는 프로젝트의 실적은 빠지고 프로젝트 없는 실적은 보인다


def test_jump_opens_input_screen_with_condition(admin, db, env, mes_in):  # 5.4.2 Jump 작업실적입력
    recv(mes_in, env["plain"][0], "WR202701050106", "5")
    row = query(admin, wo_no=env["plain"][0]["wo_no"])["rows"][0]
    j = ok(admin.post(f"{RESULT_LIST}/jump/to_input", json={"rows": [row]}))
    assert j["program_id"] == "FrmWPDWorkResult" and j["cond"]["work_date"] == "2027-01-05" and j["cond"]["biz_unit_seq"] == row["biz_unit_seq"]
    # 그 조건으로 작업실적입력이 바로 열린다
    q = ok(admin.post("/api/v1/pd/FrmWPDWorkResult/query", json={"cond": j["cond"]}))
    assert "WR202701050106" in [r["result_no"] for r in q["sheets"]["sheet1"]["rows"]]
    assert admin.post(f"{RESULT_LIST}/jump/to_input", json={"rows": []}).status_code == 409
    assert Decimal(row["good_qty"]) == 5
