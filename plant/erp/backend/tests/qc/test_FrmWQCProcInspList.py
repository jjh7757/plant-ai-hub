"""프로젝트공정검사결과조회 (ERP 04 5.5.4절, 7.6절)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from .qckit import add_insp, add_ncr, proj_wos, require_all

P = "/api/v1/qc/FrmWQCProcInspList"


@pytest.fixture()
def env(admin, db):
    e = proj_wos(admin, db, "TP1")
    require_all(db, "P70")  # 필수 항목이 여럿인 공정의 판정·항목 수를 본다
    add_insp(db, e, "P50", "VT", "합격", no="QI-L-001", d=date(2027, 1, 5))
    add_insp(db, e, "P70", "RT", "합격", no="QI-L-010", d=date(2027, 1, 6))
    add_insp(db, e, "P70", "UT", "불합격", no="QI-L-011", d=date(2027, 1, 8), insp_judge="불합격")
    return e


def q(c, env, key=None, **cond):
    r = c.post(f"{P}/query", json={"cond": {"pjt_seq": env["pjt"].pjt_seq, **cond}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def test_definition(admin):  # 5.5.4
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"] and [c["label"] for c in d["cond"]] == [
        "프로젝트", "호기", "WBS", "공정", "검사일(부터)", "검사일(까지)", "검사주체", "판정", "불합격만"]
    assert d["cond"][0]["required"] and d["sheets"][0]["select_query"] is True
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트번호", "호기품명", "WBS", "생산계획번호", "제품명", "공정", "필수검사항목수", "합격항목수", "공정검사최종판정", "최근검사일"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == [
        "검사번호", "검사일", "검사항목", "측정값", "항목판정", "검사판정", "검사주체", "입회구분", "검사자", "성적서번호", "보수차수", "부적합번호", "수신일시"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("부적합조회", "FrmWQCNcrList"), ("작업지시조회", "FrmWPDWorkOrderList")]


def test_project_required_and_permission(admin, env, make_user, login_as):  # 프로젝트* 필수, 7.1 권한
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422
    make_user("qc_pl1", ["품질"])
    assert login_as("qc_pl1").post(f"{P}/query", json={"cond": {"pjt_seq": env["pjt"].pjt_seq}}).status_code == 403


def test_upper_sheet_per_proc_with_counts_and_judge(admin, env):  # 7.6 공정 단위 판정, 필수 항목 수
    rows = {r["proc_nm"]: r for r in q(admin, env)["procs"]["rows"]}
    assert set(rows) == {"용접", "비파괴검사"}
    w, n = rows["용접"], rows["비파괴검사"]
    assert (w["req_cnt"], w["pass_cnt"], w["judge_nm"], w["last_date"]) == (1, 1, "합격", "2027-01-05")
    assert (n["req_cnt"], n["pass_cnt"], n["judge_nm"], n["last_date"]) == (4, 1, "불합격", "2027-01-08")
    assert w["pjt_cd"] == env["pjt"].pjt_no and w["unit_nm"] and w["plan_no"]


def test_lower_sheet_rows_and_select_query(admin, env):  # 검사번호 × 검사항목, 위 시트 행을 고르면 그 공정의 줄만
    s = q(admin, env)
    assert len(s["results"]["rows"]) == 3
    r0 = s["results"]["rows"][0]
    assert r0["mes_insp_no"] == "QI-L-011" and r0["insp_item_cd"] == "UT" and r0["item_judge_nm"] == "불합격" and r0["insp_party_nm"] == "자체"
    key = {"plan_seq": env["plan"]["plan_seq"], "proc_seq": env["proc"]["P50"]}
    only = q(admin, env, key)
    assert list(only) == ["results"] and [r["mes_insp_no"] for r in only["results"]["rows"]] == ["QI-L-001"]


def test_filters_and_fail_only(admin, env):
    assert [r["proc_nm"] for r in q(admin, env, proc_seq=env["proc"]["P50"])["procs"]["rows"]] == ["용접"]
    s = q(admin, env, insp_date_from="2027-01-07")
    assert [r["mes_insp_no"] for r in s["results"]["rows"]] == ["QI-L-011"]
    s = q(admin, env, insp_party=code("6032", "공인검사원"))
    assert s["results"]["rows"] == []
    s = q(admin, env, fail_only=True)
    assert [r["proc_nm"] for r in s["procs"]["rows"]] == ["비파괴검사"] and [r["mes_insp_no"] for r in s["results"]["rows"]] == ["QI-L-011"]
    assert q(admin, env, judge=code("6034", "불합격"))["results"]["rows"][0]["mes_insp_no"] == "QI-L-011"
    assert q(admin, env, wbs_name="없는WBS")["procs"]["rows"] == []


def test_ncr_number_shown_and_open_ncr_makes_fail(admin, env, db):  # 부적합번호 열, 미결 부적합이 있으면 최종판정 불합격
    n = add_ncr(db, env, "NCR-L-001", proc_cd="P50", status="발행")
    with db() as s:
        from erp.modules.qc.models import QcProcInsp

        s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == "QI-L-001")).one().ncr_seq = n
    s = q(admin, env)
    assert {r["proc_nm"]: r["judge_nm"] for r in s["procs"]["rows"]}["용접"] == "불합격"
    assert next(r for r in s["results"]["rows"] if r["mes_insp_no"] == "QI-L-001")["ncr_no"] == "NCR-L-001"


def test_jumps_pass_conditions(admin, env):
    row = q(admin, env)["procs"]["rows"][0]
    for jid in ("to_ncr", "to_wo"):
        r = admin.post(f"{P}/jump/{jid}", json={"rows": [row]})
        assert r.status_code == 200 and r.json()["cond"] == {"pjt_seq": env["pjt"].pjt_seq, "proc_seq": row["proc_seq"], "unit_seq": row["unit_seq"]}
    assert admin.post(f"{P}/jump/to_ncr", json={"rows": []}).status_code == 409
