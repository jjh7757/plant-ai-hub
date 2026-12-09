"""생산입고대기조회 (ERP 04 5.4.9절, 7.5·7.7절). 품질 처리(`open_ncr_blockers`)는 `monkeypatch`로 바꾼다."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaBizUnit
from erp.modules.pd import services as pd_services
from erp.modules.pd.models import PdWorkResult
from erp.modules.qc import services as qc_services
from erp.modules.qc.models import QcFinalInsp, QcInspReq
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    PROD_IN_WAIT, PRODIN_PATH, add_wbs, default_wh, make_plan, make_producible_item, make_workorders, mes_in, ok, prod_in_body, recv_result,
    result_of, set_site, sys_ctx,
)  # noqa: F401


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


def query(c, **cond):
    return ok(c.post(f"{PROD_IN_WAIT}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def mine(rows, *nos):
    return [r for r in rows if r["result_no"] in nos]


@pytest.fixture()
def env(admin, db):
    item = make_producible_item(db, "TPW-001")
    set_site(db, item, in_wh_seq=default_wh(db))
    wos = make_workorders(admin, db, make_plan(admin, db, item, "10"))
    return {"item": item, "w1": wos[0], "w2": wos[1]}


@pytest.fixture()
def blockers(monkeypatch):
    state = {"blocked": False, "reasons": [], "cnt": 0}
    monkeypatch.setattr(qc_services, "open_ncr_blockers", lambda s, *, wo_seq: qc_services.ProdInBlockers(
        blocked=state["blocked"], reasons=list(state["reasons"]), open_ncr_cnt=state["cnt"]))
    return state


def test_definition_matches_design(admin):  # 5.4.9 버튼·조회조건·시트 열
    d = admin.get(f"{PROD_IN_WAIT}/def").json()["def"]
    assert d["buttons"] == ["query"] and [(j["label"], j["target"]) for j in d["jumps"]] == [("생산입고입력", "FrmWPDProdIn")]
    assert [c["label"] for c in d["cond"]] == ["작업일(부터)", "작업일(까지)", "생산부서", "제품명", "프로젝트", "호기", "검사구분"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업일", "작업지시번호", "실적번호", "제품명", "제품번호", "규격", "양품수량", "검사합격수량", "기입고수량", "입고대기수량", "검사구분", "미결부적합", "LotNo",
        "프로젝트번호", "호기품명", "WBS", "생산입고기본창고"]


def test_only_last_process_waiting_results_are_listed(admin, db, env, mes_in):  # 5.4.9 규칙: 최종 공정 실적 중 입고대기수량이 남은 것만
    recv_result(mes_in, env["w1"], "WR202701050501", good="10")  # 첫 공정 — 대상 아님
    recv_result(mes_in, env["w2"], "WR202701050502", good="10", lot_no="LOT-W1")
    recv_result(mes_in, env["w2"], "WR202701050503", good="0", proc_done=False)  # 양품 없음
    recv_result(mes_in, env["w2"], "WR202701050504", good="3")
    recv_result(mes_in, env["w2"], "WR202701050504", 2, good="3", is_canceled=True)  # MES 취소
    rows = mine(query(admin), "WR202701050501", "WR202701050502", "WR202701050503", "WR202701050504")
    assert [r["result_no"] for r in rows] == ["WR202701050502"]
    r = rows[0]
    assert r["wo_no"] == env["w2"]["wo_no"] and r["item_no"] == "TPW-001" and r["good_qty"] == "10" and r["in_qty"] == "0" and r["wait_qty"] == "10"
    assert r["insp_status_nm"] == "무검사" and r["pass_qty"] is None and r["open_ncr_cnt"] == 0 and r["lot_no"] == "LOT-W1" and r["in_wh_cd"]
    assert r["work_date"] == "2027-01-05"


def test_partial_input_leaves_rest_and_full_input_drops_it(admin, db, env, mes_in):  # 5.4.9 입고대기수량 = 한도 − 기입고수량
    recv_result(mes_in, env["w2"], "WR202701050511", good="10")
    rseq = result_of(db, "WR202701050511")["result_seq"]
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=rseq, in_qty=Decimal(4), in_date=date(2027, 1, 5), is_auto=False)
    r = mine(query(admin), "WR202701050511")[0]
    assert r["in_qty"] == "4" and r["wait_qty"] == "6"
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=rseq, in_qty=Decimal(6), in_date=date(2027, 1, 5), is_auto=False)
    assert mine(query(admin), "WR202701050511") == []


def test_inspection_kinds_and_pass_qty(admin, db, env, mes_in):  # 5.4.9 검사구분(무검사·미검사·합격), 검사합격수량, 7.7 한도
    recv_result(mes_in, env["w2"], "WR202701050521", good="10")
    assert mine(query(admin), "WR202701050521")[0]["insp_status_nm"] == "무검사"
    set_site(db, env["item"], is_final_insp=True)  # 검사품이 되면 합격수량이 있어야 한다
    assert mine(query(admin), "WR202701050521") == []  # 미검사: 입고 한도 0이라 입고대기수량이 없다
    recv_result(mes_in, env["w2"], "WR202701050522", good="10")
    rseq = result_of(db, "WR202701050522")["result_seq"]
    with sys_ctx(), db() as s:
        req = s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == rseq)).one()
        s.add(QcFinalInsp(insp_seq=9101, serl=1, insp_no="TFW-1", insp_date=date(2027, 1, 5), insp_req_seq=req.insp_req_seq, result_seq=rseq,
                          wo_seq=env["w2"]["wo_seq"], item_seq=env["item"], insp_qty=Decimal(10), pass_qty=Decimal(7), fail_qty=Decimal(3),
                          judge=code("6034", "합격", session=s), biz_unit_seq=req.biz_unit_seq))
    r = mine(query(admin), "WR202701050522")[0]
    assert r["insp_status_nm"] == "합격" and r["pass_qty"] == "7" and r["good_qty"] == "10" and r["wait_qty"] == "7"
    assert [x["result_no"] for x in mine(query(admin, insp_status="합격"), "WR202701050522", "WR202701050521")] == ["WR202701050522"]
    assert mine(query(admin, insp_status="무검사"), "WR202701050522") == [] and mine(query(admin, insp_status="미검사"), "WR202701050522") == []


def test_conditions(admin, db, env, mes_in):  # 5.4.9 조회조건: 작업일(기간)·생산부서·제품명·프로젝트·호기
    recv_result(mes_in, env["w2"], "WR202701050531", good="2", work_date="2027-01-05")
    recv_result(mes_in, env["w2"], "WR202701090531", good="3", work_date="2027-01-09")
    assert [r["result_no"] for r in mine(query(admin, work_date_from="2027-01-06", work_date_to="2027-01-10"), "WR202701050531", "WR202701090531")] == [
        "WR202701090531"]
    assert [r["result_no"] for r in mine(query(admin, item_name="TPW-001"), "WR202701050531", "WR202701090531")] == ["WR202701050531", "WR202701090531"]
    assert mine(query(admin, item_name="없는제품"), "WR202701050531") == []
    dept = result_of(db, "WR202701050531")["result_dept_seq"]
    assert dept is None or mine(query(admin, prod_dept_seq=dept), "WR202701050531")
    assert mine(query(admin, prod_dept_seq=99999999), "WR202701050531") == []


def test_mes_target_cancel_removes_from_list(admin, db, env, mes_in):  # 7.5 입고등록 수신 ②: 대상취소면 대기 표시를 지운다
    recv_result(mes_in, env["w2"], "WR202701050541", good="10")
    assert mine(query(admin), "WR202701050541")
    assert mes_in(PRODIN_PATH, prod_in_body("WR202701050541", 1, "대상취소")).status_code == 200
    assert mine(query(admin), "WR202701050541") == []
    assert admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": [{"result_seq": result_of(db, "WR202701050541")["result_seq"]}]}).status_code == 409


def test_open_ncr_column_and_jump_block(admin, db, mes_in, blockers):  # 5.4.9 미결부적합, 7.7 미결 부적합이 있는 행은 고를 수 없다
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TPW-PJ1")
    set_site(db, item, in_wh_seq=default_wh(db))
    wbs = add_wbs(db, pjt.pjt_seq)
    pw = make_workorders(admin, db, make_plan(admin, db, item, "5", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs))
    recv_result(mes_in, pw[1], "WR202701050551", good="5")
    blockers.update(blocked=True, reasons=["미결 부적합 NCR-T9이 있습니다."], cnt=2)
    row = mine(query(admin), "WR202701050551")[0]
    assert row["open_ncr_cnt"] == 2 and row["pjt_cd"] == pjt.pjt_no and row["unit_nm"] and row["wbs_name"] == "시험 작업"
    r = admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": [row]})
    assert r.status_code == 409 and "NCR-T9" in r.json()["message"]
    blockers.update(blocked=False, reasons=[], cnt=0)
    j = ok(admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": [row]}))
    it = j["init"]["sheets"]["items"][0]
    assert it["pjt_seq"] == pjt.pjt_seq and it["unit_seq"] == pjt.unit_seqs[0] and it["wbs_key"] == wbs and it["pjt_cd"] == pjt.pjt_no
    assert it["in_qty"] == "5" and it["wo_seq"] == pw[1]["wo_seq"]


def test_jump_checks(admin, db, env, mes_in):  # 5.4.9 Jump: 고른 행이 없거나 사업단위가 다르면 막는다
    recv_result(mes_in, env["w2"], "WR202701050561", good="4")
    recv_result(mes_in, env["w2"], "WR202701050562", good="5")
    rows = mine(query(admin), "WR202701050561", "WR202701050562")
    assert admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": []}).status_code == 409
    j = ok(admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": rows}))
    assert [i["in_qty"] for i in j["init"]["sheets"]["items"]] == ["4", "5"] and j["init"]["head"]["biz_unit_seq"] == result_of(db, "WR202701050561")["biz_unit_seq"]
    with sys_ctx(), db() as s:
        other = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P2")).one()
        s.get(PdWorkResult, result_of(db, "WR202701050562")["result_seq"]).biz_unit_seq = other.biz_unit_seq
    assert admin.post(f"{PROD_IN_WAIT}/jump/to_prod_in", json={"rows": rows}).status_code == 409


def test_read_only_group_can_query(admin, db, env, mes_in, make_user, login_as):  # 8.1 작업실적관리는 품질·구매 그룹도 읽는다
    recv_result(mes_in, env["w2"], "WR202701050571", good="1")
    make_user("viewer2", ["품질"])
    c = login_as("viewer2")
    assert mine(query(c), "WR202701050571")
