"""주간생산계획입력 (ERP 04 5.3.3절, 7.1·7.3·7.4절, IF-MES-02)."""

import re
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from erp.modules.pd import plan_services as ps
from erp.modules.pj.models import PjBom, PjProject
from tests.pj.projectkit import make_confirmed_project

from .pdhelp import make_item
from .plankit import (
    PLAN, REQ, action, add_result, dispatch_mes, list_plans, make_bom_row, make_plan, make_producible_item, make_workorders, mes02, ok,
    open_req, plan_by_no, plan_obj, plan_row, req_row, save_plans, save_req, setup_mes, sys_ctx, wo_obj, workorders,
)


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    item = make_producible_item(db, "TPL-001", std_times=None)
    return {"pjt": pjt, "item": item}


def set_project_status(db, pjt_seq: int, name: str):
    with sys_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", name, session=s)


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


def test_definition_matches_design(admin):  # 5.3.3 시트 항목, 조회조건, 실행 버튼
    d = admin.get(f"{PLAN}/def").json()["def"]
    assert labels(d["sheets"][0]["columns"]) == [
        "확정", "작업지시생성", "사업단위", "생산의뢰번호", "생산계획번호", "반제품생산계획대상", "품명", "품번", "공정차수", "생산계획수량",
        "생산계획시작일", "생산계획완료일", "납기일", "생산부서", "특이사항", "생산중단", "프로젝트", "프로젝트번호", "호기품명", "호기품번", "WBS",
        "MES전송상태"]
    assert [a["label"] for a in d["actions"]] == ["생산계획가져오기", "일괄확정처리", "일괄확정취소", "작업지시생성", "작업지시취소", "재료자원변경확인"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [c["label"] for c in d["cond"]][1:] == [
        "생산계획완료일(부터)", "생산계획완료일(까지)", "생산계획번호", "원천구분", "품명", "품번", "프로젝트", "호기"]


# ---------------------------------------------------------------- 생산계획가져오기·저장

def test_get_req_imports_open_requests_in_period(admin, db, env):  # 5.3.3 생산계획가져오기, 7.1·7.2(중단·완료 행 제외)
    pjt, item = env["pjt"], env["item"]
    ok(save_req(admin, db, [req_row(db, item, "10", due_date="2027-01-15"), req_row(db, item, "7", due_date="2027-03-01"),
                            req_row(db, item, "5", due_date="2027-01-20", remark="중단할 것")]))
    q = open_req(admin, ok(admin.post(f"{REQ}/query", json={"cond": {}}))["head"]["req_seq"])
    rows = q["sheets"]["items"]["rows"]
    stop = next(r for r in rows if r["remark"] == "중단할 것")
    stop.update(_state="U", progress=code("6016", "중단"))
    ok(admin.post(f"{REQ}/save", json={"head": q["head"], "sheets": {"items": [stop]}}))
    res = action(admin, "FrmWPDPlan", "get_req", params={"agg_from": "2027-01-01", "agg_to": "2027-01-31", "use_req": True})
    got = res["rows"]["sheet1"]
    assert [(r["plan_qty"], r["plan_end"]) for r in got] == [("10", "2027-01-15")]  # 기간 밖·중단 행은 없다
    r = got[0]
    assert r["_state"] == "A" and r["req_no"] and r["item_no"] == "TPL-001" and r["routing_cd"] == "CWELD"
    assert r["prod_dept_seq"] and r["src_kind"] == code("6017", "생산의뢰")  # 생산사업장별생산품목의 기본값
    assert action(admin, "FrmWPDPlan", "get_req", params={"agg_from": "2027-01-01", "agg_to": "2027-01-31", "use_req": False})["rows"] == {"sheet1": []}
    # 완료·중단 프로젝트의 의뢰 행은 가져오지 않는다(7.1)
    make_bom_row(db, pjt.pjt_seq, item, serl=1, total="20")
    ok(save_req(admin, db, [req_row(db, item, "4", pjt_seq=pjt.pjt_seq, due_date="2027-01-25", from_kind="PJBOM", from_seq=pjt.pjt_seq, from_serl=1)]))
    set_project_status(db, pjt.pjt_seq, "중단")
    res = action(admin, "FrmWPDPlan", "get_req", params={"agg_from": "2027-01-01", "agg_to": "2027-01-31", "use_req": True})
    assert [r["plan_qty"] for r in res["rows"]["sheet1"]] == ["10"] and "중단된 프로젝트" in res["message"]


def import_and_save(admin, qty_each="10"):
    res = action(admin, "FrmWPDPlan", "get_req", params={"agg_from": "2027-01-01", "agg_to": "2027-01-31", "use_req": True})
    rows = res["rows"]["sheet1"]
    assert rows, res
    return rows


def test_save_from_request_numbers_and_progress(admin, db, env):  # 5.3.3 저장, 4.5 번호, 7.2 의뢰 계획수량·진행상태 갱신
    pjt, item = env["pjt"], env["item"]
    make_bom_row(db, pjt.pjt_seq, item, serl=1, total="20", unit_seq=pjt.unit_seqs[0])
    ok(save_req(admin, db, [req_row(db, item, "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], from_kind="PJBOM",
                                    from_seq=pjt.pjt_seq, from_serl=1)]))
    rows = import_and_save(admin)
    rows[0]["plan_qty"] = "4"  # 일부만 계획
    ok(save_plans(admin, rows))
    p = list_plans(admin, pjt_seq=pjt.pjt_seq)[0]
    assert re.fullmatch(r"\d{8}\d{4}", p["plan_no"]) and p["src_kind"] == code("6017", "생산의뢰") and p["req_no"]
    assert p["pjt_cd"] == pjt.pjt_no and p["pj_unit_no"] and p["item_no"] == "TPL-001" and p["is_confirmed"] is False
    req = ok(admin.post(f"{REQ}/query", json={"cond": {}}))["sheets"]["items"]["rows"][0]
    assert req["plan_qty"] == "4" and req["progress_nm"] == "작성"  # 0 < 계획수량 < 의뢰수량
    # 나머지 6을 더 계획하면 완료. 합계가 의뢰수량을 넘으면 거절
    again = import_and_save(admin)
    assert again[0]["plan_qty"] == "6"  # 의뢰의 미반영 잔량이 기본값
    again[0]["plan_qty"] = "7"
    r = save_plans(admin, again)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "plan_qty"
    again[0]["plan_qty"] = "6"
    ok(save_plans(admin, again))
    req = ok(admin.post(f"{REQ}/query", json={"cond": {}}))["sheets"]["items"]["rows"][0]
    assert req["plan_qty"] == "10" and req["progress_nm"] == "완료"
    # 계획을 지우면 의뢰의 계획수량이 줄어든다
    pls = list_plans(admin, pjt_seq=pjt.pjt_seq)
    ok(save_plans(admin, [{**pls[0], "_state": "D"}]))
    req = ok(admin.post(f"{REQ}/query", json={"cond": {}}))["sheets"]["items"]["rows"][0]
    assert req["plan_qty"] in ("4", "6") and req["progress_nm"] == "작성"


def test_direct_input_uses_site_item_defaults(admin, db, env):  # 5.3.3 직접입력, 5.1.7 생산사업장별생산품목의 기본값
    ok(save_plans(admin, [plan_row(db, env["item"], "3")]))
    p = list_plans(admin, item_no="TPL-001")[0]
    assert p["src_kind"] == code("6017", "직접입력") and p["req_no"] is None and p["routing_cd"] == "CWELD" and p["prod_dept_nm"]
    r = save_plans(admin, [plan_row(db, env["item"], "0")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "plan_qty"
    r = save_plans(admin, [plan_row(db, env["item"], "1", plan_start="2027-02-01", plan_end="2027-01-01")])
    assert r.status_code == 422
    r = save_plans(admin, [plan_row(db, env["item"], "1", unit_seq=env["pjt"].unit_seqs[0])])  # 프로젝트 없이 호기
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_seq"


def test_new_plan_with_unconfirmed_or_done_project_refused(admin, db, env):  # 7.1 완료·중단 프로젝트는 신규 계획 불가
    pjt = env["pjt"]
    set_project_status(db, pjt.pjt_seq, "완료")
    r = save_plans(admin, [plan_row(db, env["item"], "3", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])])
    assert r.status_code == 409 and "완료" in r.json()["message"]


# ---------------------------------------------------------------- 확정 (7.3)

def confirm_result(admin, row):
    return action(admin, "FrmWPDPlan", "confirm", [row])["result"]


def test_confirm_blockers_per_row_reasons(admin, db, env):  # 7.3 확정 조건 1~5, 행마다 사유
    pjt = env["pjt"]
    no_routing = make_item_only(db, "TPL-NR")
    no_wc = make_producible_item(db, "TPL-NW", with_wc=False)
    not_site = make_producible_item(db, "TPL-NS", site=False)
    ok(save_plans(admin, [plan_row(db, i, "2") for i in (no_routing, no_wc, not_site)]
                   + [plan_row(db, env["item"], "2", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]),
                      plan_row(db, env["item"], "2", is_stopped=True), plan_row(db, env["item"], "2")]))
    rows = {r["item_no"] + ("-P" if r["pjt_seq"] else "-S" if r["is_stopped"] else ""): r for r in list_plans(admin)}
    res = action(admin, "FrmWPDPlan", "confirm", list(rows.values()))["result"]
    reasons = {f["plan_no"]: f["reason"] for f in res["failed"]}
    pno = lambda k: rows[k]["plan_no"]  # noqa: E731
    assert "공정흐름유형" in reasons[pno("TPL-NR")]  # 1
    assert "기본 워크센터" in reasons[pno("TPL-NW")]  # 2
    assert "생산사업장별생산품목" in reasons[pno("TPL-NS")]  # 3
    assert "생산중단" in reasons[pno("TPL-001-S")]  # 5
    assert res["done"] == 2 and pno("TPL-001-P") not in reasons and pno("TPL-001") not in reasons  # 확정된 행(프로젝트 행 포함)
    assert plan_by_no(admin, pno("TPL-001"))["is_confirmed"] is True
    # 4: 프로젝트가 확정 상태가 아니면(중단)
    ok(save_plans(admin, [plan_row(db, env["item"], "1", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])]))
    set_project_status(db, pjt.pjt_seq, "중단")
    row = [r for r in list_plans(admin, pjt_seq=pjt.pjt_seq) if not r["is_confirmed"]][0]
    res = confirm_result(admin, row)
    assert res["done"] == 0 and "중단된 프로젝트" in res["failed"][0]["reason"]
    assert confirm_result(admin, plan_by_no(admin, pno("TPL-001")))["failed"][0]["reason"] == "이미 확정된 계획입니다."


def make_item_only(db, item_no):
    with sys_ctx(), db() as s:
        return make_item(s, item_no, "공정흐름 없는 품목")


def test_unconfirm_only_without_work_orders(admin, db, env):  # 7.3 일괄확정취소는 작업지시생성이 꺼진 행만
    a = make_plan(admin, db, env["item"], "2")
    b = make_plan(admin, db, env["item"], "3")
    make_workorders(admin, db, b)
    res = action(admin, "FrmWPDPlan", "unconfirm", [plan_by_no(admin, a["plan_no"]), plan_by_no(admin, b["plan_no"])])["result"]
    assert res["done"] == 1 and "작업지시가 만들어진" in res["failed"][0]["reason"]
    assert plan_by_no(admin, a["plan_no"])["is_confirmed"] is False and plan_by_no(admin, b["plan_no"])["is_confirmed"] is True


def test_confirmed_plan_is_locked(admin, db, env):  # 4.4·7.3 확정 잠금: 생산중단·특이사항만, 삭제 불가
    p = make_plan(admin, db, env["item"], "5")
    r = save_plans(admin, [{**p, "_state": "U", "plan_qty": "6"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "plan_qty"
    ok(save_plans(admin, [{**p, "_state": "U", "remark": "메모"}]))
    assert save_plans(admin, [{**p, "_state": "D"}]).status_code == 409
    # 확정을 풀면 고치고 지울 수 있다
    action(admin, "FrmWPDPlan", "unconfirm", [p])
    p = plan_by_no(admin, p["plan_no"])
    ok(save_plans(admin, [{**p, "_state": "U", "plan_qty": "6"}]))
    ok(save_plans(admin, [{**p, "_state": "D"}]))
    assert not list_plans(admin, plan_no=p["plan_no"])


def test_confirm_needs_function_authority(make_user, login_as, admin, db, env):  # 8.2 일괄확정처리는 생산관리(Action PD.PLAN.CONFIRM)
    row = make_plan(admin, db, env["item"], "2", confirm=False)
    make_user("pd_plan_buyer", ["구매/수입"])
    c = login_as("pd_plan_buyer")
    assert c.post(f"{PLAN}/actions/confirm", json={"rows": [row]}).status_code == 403  # 읽기만 가진 그룹
    make_user("pd_plan_prod", ["생산"])
    c = login_as("pd_plan_prod")
    assert c.post(f"{PLAN}/actions/confirm", json={"rows": [row]}).status_code == 200
    assert "confirm" in [a["id"] for a in c.get(f"{PLAN}/def").json()["def"]["actions"]]


# ---------------------------------------------------------------- 작업지시생성 (7.4)

def test_schedule_dates():  # 7.4 작업예정일: 첫 = 시작, 마지막 = 완료, 가운데는 표준작업시간 비율, 없으면 같은 간격
    d = date
    assert ps.schedule_dates(d(2027, 1, 4), d(2027, 1, 14), [None, None, None]) == [d(2027, 1, 4), d(2027, 1, 9), d(2027, 1, 14)]
    assert ps.schedule_dates(d(2027, 1, 4), d(2027, 1, 14), [10, 30, 10, 99]) == [d(2027, 1, 4), d(2027, 1, 6), d(2027, 1, 12), d(2027, 1, 14)]
    assert ps.schedule_dates(d(2027, 1, 4), d(2027, 1, 4), [5]) == [d(2027, 1, 4)]
    assert ps.schedule_dates(d(2027, 1, 14), d(2027, 1, 4), [None, None]) == [d(2027, 1, 14), d(2027, 1, 14)]  # 거꾸로면 시작일에 붙인다
    # 표준작업시간 비율: 10:30 → 가운데가 1/4 지점
    assert ps.schedule_dates(d(2027, 1, 1), d(2027, 1, 21), [10, 30, 5]) == [d(2027, 1, 1), d(2027, 1, 6), d(2027, 1, 21)]


def test_create_workorders_one_per_routing_step(admin, db, env):  # 7.4 계획 한 행 → 공정 순서마다 작업지시 한 건
    item = make_producible_item(db, "TPL-ST", std_times={10: 30, 20: 10})
    plan = make_plan(admin, db, item, "12", plan_start="2027-01-04", plan_end="2027-01-14", due_date="2027-01-20")
    res = action(admin, "FrmWPDPlan", "create_wo", [plan])
    assert res["result"]["done"] == 1
    wos = workorders(db, plan["plan_seq"])
    assert [w["step_no"] for w in wos] == [10, 20] and [w["is_last_proc"] for w in wos] == [False, True]
    assert all(re.fullmatch(r"\d{8}\d{4}", w["wo_no"]) for w in wos) and len({w["wo_no"] for w in wos}) == 2  # 공정마다 한 번호
    assert all(float(w["wo_qty"]) == 12 for w in wos)  # 지시수량 = 생산계획수량
    assert [w["work_date"] for w in wos] == [date(2027, 1, 4), date(2027, 1, 14)]
    assert all(w["due_date"] == date(2027, 1, 20) and w["wo_date"] == clock.today() for w in wos)
    assert all(w["status"] == code("6012", "작성") and w["work_kind"] == code("6011", "생산계획") and not w["is_stopped"] for w in wos)
    assert all(w["mes_status"] == code("6014", "미전송") and w["mes_notice_seq"] == 1 for w in wos)
    p = plan_by_no(admin, plan["plan_no"])
    assert p["is_wo_created"] is True and p["mes_status"] == code("6014", "미전송") and p["mes_status_nm"] == "미전송"
    # 두 번 만들 수 없다
    res = action(admin, "FrmWPDPlan", "create_wo", [p])
    assert res["result"]["done"] == 0 and "이미" in res["result"]["failed"][0]["reason"]
    # 확정되지 않은 계획은 못 만든다
    q = make_plan(admin, db, env["item"], "1", confirm=False)
    res = action(admin, "FrmWPDPlan", "create_wo", [q])
    assert res["result"]["done"] == 0 and "확정되지" in res["result"]["failed"][0]["reason"]


def test_create_workorders_rechecks_project_state(admin, db, env):  # 7.4 생성할 때 프로젝트 상태를 다시 본다(7.1)
    pjt = env["pjt"]
    plan = make_plan(admin, db, env["item"], "4", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    set_project_status(db, pjt.pjt_seq, "완료")
    res = action(admin, "FrmWPDPlan", "create_wo", [plan])["result"]
    assert res["done"] == 0 and "완료" in res["failed"][0]["reason"]
    assert workorders(db, plan["plan_seq"]) == [] and mes02(db) == []
    set_project_status(db, pjt.pjt_seq, "확정")
    assert action(admin, "FrmWPDPlan", "create_wo", [plan])["result"]["done"] == 1


def test_workorder_grade_is_higher_of_project_and_item(admin, db, env):  # 7.1 등급 = 프로젝트와 품목 중 높은 쪽
    pjt = env["pjt"]
    with sys_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.sec_grade, p.data_origin = 2, 1
    item = make_producible_item(db, "TPL-G3", sec_grade=3)
    plan = make_plan(admin, db, item, "2", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    wos = make_workorders(admin, db, plan)
    assert {w["sec_grade"] for w in wos} == {3}
    assert {m["sec_grade"] for m in mes02(db) if m["if_key"] in {w["wo_no"] for w in wos}} == {3}  # 대기열 등급
    plain = make_plan(admin, db, env["item"], "2", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    assert {w["sec_grade"] for w in make_workorders(admin, db, plain)} >= {2}


def test_if_mes_02_body_matches_contract(admin, db, env):  # 9.1 IF-MES-02 본문 항목(연동 계약 4.3, MES 02 9.2)
    pjt = env["pjt"]
    plan = make_plan(admin, db, env["item"], "8", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    wos = make_workorders(admin, db, plan)
    msgs = [m for m in mes02(db) if m["if_key"] in {w["wo_no"] for w in wos}]
    assert len(msgs) == 2 and [m["payload"]["step_no"] for m in msgs] == [10, 20]
    assert {m["state"] for m in msgs} == {code("1010", "대기")}
    b = msgs[0]["payload"]
    assert set(b) == {
        "wo_no", "seq_no", "biz_unit_cd", "prod_dept_cd", "item_no", "proc_cd", "routing_cd", "routing_rev", "step_no", "is_last_proc",
        "wc_cd", "wo_qty", "unit_cd", "wo_date", "work_date", "due_date", "work_kind", "status", "is_stopped", "plan_no", "pjt_no",
        "pjt_name", "cust_name", "unit_no", "unit_name", "unit_due_date", "wbs_key", "wbs_no", "wbs_name", "drawing_no", "sec_grade",
        "data_origin"}
    assert b["wo_no"] == wos[0]["wo_no"] and b["seq_no"] == 1 and b["status"] == "작성" and b["is_stopped"] is False
    assert b["biz_unit_cd"] == "P1" and b["item_no"] == "TPL-001" and b["proc_cd"] == "P50" and b["routing_cd"] == "CWELD"
    assert b["routing_rev"] == "01" and b["is_last_proc"] is False and msgs[1]["payload"]["is_last_proc"] is True
    assert b["wc_cd"] == "WC150" and msgs[1]["payload"]["wc_cd"] == "WC170" and b["wo_qty"] == "8" and b["unit_cd"] == "EA"
    assert b["work_kind"] == code("6011", "생산계획") and b["plan_no"] == plan["plan_no"]
    assert b["pjt_no"] == pjt.pjt_no and b["pjt_name"] == pjt.pjt_name and b["unit_no"].endswith("-01") and b["unit_name"]
    assert b["work_date"] == "2027-01-04" and msgs[1]["payload"]["work_date"] == "2027-01-15" and b["due_date"] == "2027-01-20"
    assert b["wo_date"] and b["sec_grade"] is not None and b["data_origin"] is not None
    # 프로젝트가 없는 작업지시는 프로젝트 항목이 비어 간다
    plain = make_workorders(admin, db, make_plan(admin, db, env["item"], "1"))
    pb = [m for m in mes02(db) if m["if_key"] == plain[0]["wo_no"]][0]["payload"]
    assert pb["pjt_no"] is None and pb["unit_no"] is None and pb["wbs_key"] is None and pb["cust_name"] is None


def test_mes_response_updates_transmission_status(admin, db, env):  # 4.4·9.1 전송상태: 미전송 → 전송(held) / 수신확인 / 오류(4xx)
    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(200, json={"result": "ok", "processed": 0, "skipped": 0, "held": 1, "errors": [], "warnings": []})
        return httpx.Response(422, json={"code": "invalid_body", "message": "x", "errors": []})

    calls = setup_mes(db, handler)
    dispatch_mes(db)
    assert [c[0] for c in calls] == ["/if/v1/mes/work-orders"] * 2
    first, second = (wo_obj(db, w["wo_seq"]) for w in wos)
    assert code_name(first["mes_status"]) == "전송" and first["mes_sent_at"] is not None  # MES가 기준정보 대기로 보류
    assert code_name(second["mes_status"]) == "오류"  # 업무 거절
    assert plan_by_status(admin, plan) == "오류"  # 계획의 전송상태는 가장 덜 끝난 값
    calls.clear()
    setup_mes(db)  # 이제 200
    with sys_ctx(), db() as s:  # 대기열의 실패 건을 다시 보낸다
        from plant_common.integration.outbox import resend
        from erp.modules.ifm.models import IfOutbox

        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02", IfOutbox.state == code("1010", "실패"))):
            resend(o)
    dispatch_mes(db)
    assert code_name(wo_obj(db, wos[1]["wo_seq"])["mes_status"]) == "수신확인"


def plan_by_status(admin, plan):
    return plan_by_no(admin, plan["plan_no"])["mes_status_nm"]


# ---------------------------------------------------------------- 작업지시취소 (7.4)

def test_cancel_sends_notice_and_deletes_after_mes_accepts(admin, db, env):  # 7.4 취소 통지 → MES 수락 → 작업지시 삭제, 계획의 작업지시생성 끔
    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    setup_mes(db)
    dispatch_mes(db)
    res = action(admin, "FrmWPDPlan", "cancel_wo", [plan_by_no(admin, plan["plan_no"])])
    assert res["result"]["done"] == 1 and "MES가 받아들이면" in res["message"]
    assert all(wo_obj(db, w["wo_seq"]) for w in wos) and plan_obj(db, plan["plan_seq"])["is_wo_created"] is True  # 아직 지우지 않는다
    notices = [m for m in mes02(db, state="대기")]
    assert [m["payload"]["status"] for m in notices] == ["취소", "취소"] and [m["payload"]["seq_no"] for m in notices] == [2, 2]
    calls = setup_mes(db)
    dispatch_mes(db)
    assert len(calls) == 2
    assert all(wo_obj(db, w["wo_seq"]) is None for w in wos)
    assert plan_obj(db, plan["plan_seq"])["is_wo_created"] is False and plan_obj(db, plan["plan_seq"])["is_confirmed"] is True
    assert action(admin, "FrmWPDPlan", "create_wo", [plan_by_no(admin, plan["plan_no"])])["result"]["done"] == 1  # 다시 만들 수 있다


def test_cancel_rejected_by_mes_keeps_workorders(admin, db, env):  # 7.4 MES가 409 result_exists로 거부하면 작업지시는 그대로
    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    setup_mes(db)
    dispatch_mes(db)
    action(admin, "FrmWPDPlan", "cancel_wo", [plan_by_no(admin, plan["plan_no"])])
    calls = setup_mes(db, lambda req: httpx.Response(409, json={"code": "result_exists", "message": "실적 있음 WR1", "errors": []}))
    dispatch_mes(db)
    assert len(calls) == 2
    assert all(wo_obj(db, w["wo_seq"]) for w in wos) and plan_obj(db, plan["plan_seq"])["is_wo_created"] is True
    assert {code_name(wo_obj(db, w["wo_seq"])["mes_status"]) for w in wos} == {"오류"}
    failed = [m for m in mes02(db, state="실패")]
    assert len(failed) == 2 and "result_exists" in failed[0]["last_error"]  # 업무 거절은 다시 보내지 않는다(사유는 대기열에)
    calls.clear()
    dispatch_mes(db)
    assert calls == []


def test_cancel_refused_when_result_exists(admin, db, env):  # 7.4 실적이 하나라도 있으면 취소 불가. 취소된 실적은 세지 않는다
    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    rid = add_result(db, wos[1]["wo_seq"], good="1", no="WR202701050010")
    res = action(admin, "FrmWPDPlan", "cancel_wo", [plan_by_no(admin, plan["plan_no"])])["result"]
    assert res["done"] == 0 and "WR202701050010" in res["failed"][0]["reason"] and "중단" in res["failed"][0]["reason"]
    assert [m for m in mes02(db) if m["payload"]["status"] == "취소"] == []
    with sys_ctx(), db() as s:
        from erp.modules.pd.models import PdWorkResult

        s.get(PdWorkResult, rid).is_canceled = True
    assert action(admin, "FrmWPDPlan", "cancel_wo", [plan_by_no(admin, plan["plan_no"])])["result"]["done"] == 1


def test_cancel_needs_function_authority(make_user, login_as, admin, db, env):  # 8.2 작업지시취소는 생산관리 팀장(Action PD.WO.CANCEL)
    plan = make_plan(admin, db, env["item"], "3")
    make_workorders(admin, db, plan)
    make_user("pd_plan_prod2", ["생산"])
    c = login_as("pd_plan_prod2")
    assert c.post(f"{PLAN}/actions/cancel_wo", json={"rows": [plan]}).status_code == 403  # 그룹이 아니라 사용자 단위 부여
    assert "cancel_wo" not in [a["id"] for a in c.get(f"{PLAN}/def").json()["def"]["actions"]]


# ---------------------------------------------------------------- 중단 (5.3.3)

def test_stop_flag_on_save_stops_all_workorders(admin, db, env):  # 5.3.3 생산중단 저장 → 모든 작업지시 중단 + IF-MES-02(중단)
    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    ok(save_plans(admin, [{**plan_by_no(admin, plan["plan_no"]), "_state": "U", "is_stopped": True}]))
    assert all(wo_obj(db, w["wo_seq"])["is_stopped"] for w in wos) and plan_obj(db, plan["plan_seq"])["is_stopped"] is True
    stops = [m["payload"] for m in mes02(db, state="대기") if m["payload"]["is_stopped"]]
    assert len(stops) == 2 and {p["seq_no"] for p in stops} == {2} and {p["status"] for p in stops} == {"작성"}
    ok(save_plans(admin, [{**plan_by_no(admin, plan["plan_no"]), "_state": "U", "is_stopped": False}]))  # 중단취소
    assert not any(wo_obj(db, w["wo_seq"])["is_stopped"] for w in wos)
    assert [m["payload"]["is_stopped"] for m in mes02(db, state="대기")] == [False, False]  # 같은 키의 옛 통지는 대기열이 취소한다(01 7.10)
    # 중단된 계획은 확정할 수 없다(7.3 5)
    q = make_plan(admin, db, env["item"], "1", confirm=False)
    ok(save_plans(admin, [{**q, "_state": "U", "is_stopped": True}]))
    assert "생산중단" in confirm_result(admin, plan_by_no(admin, q["plan_no"]))["failed"][0]["reason"]


# ---------------------------------------------------------------- 재료자원변경확인 (5.3.3)

def test_check_source_changes(admin, db, env):  # 5.3.3 재료자원변경확인: 계획 뒤 재료자원이 바뀌면 표시하고 팝업 내용을 돌려준다(자동 수정 없음)
    pjt, item = env["pjt"], env["item"]
    make_bom_row(db, pjt.pjt_seq, item, serl=1, total="20", unit_seq=pjt.unit_seqs[0])
    ok(save_req(admin, db, [req_row(db, item, "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], from_kind="PJBOM",
                                    from_seq=pjt.pjt_seq, from_serl=1)]))
    ok(save_plans(admin, import_and_save(admin)))
    row = list_plans(admin, pjt_seq=pjt.pjt_seq)[0]
    res = action(admin, "FrmWPDPlan", "check_src", [row])
    assert res["result"]["changes"] == [] and plan_obj(db, row["plan_seq"])["src_changed"] is False
    with sys_ctx(), db() as s:
        b = s.get(PjBom, (pjt.pjt_seq, 1))
        b.total_qty, b.del_yn = 6, True
    res = action(admin, "FrmWPDPlan", "check_src", [row])
    ch = res["result"]["changes"][0]
    assert ch["plan_no"] == row["plan_no"] and any("삭제 표시" in c for c in ch["changes"]) and any("줄었습니다" in c for c in ch["changes"])
    assert plan_obj(db, row["plan_seq"])["src_changed"] is True and plan_obj(db, row["plan_seq"])["plan_qty"] == 10  # 계획은 그대로
    assert action(admin, "FrmWPDPlan", "check_src", [{"plan_seq": 999999}])["result"]["failed"]


def test_actions_need_rows(admin):  # 처리 버튼은 고른 행이 있어야 한다
    assert admin.post(f"{PLAN}/actions/confirm", json={"rows": []}).status_code == 422



def test_cancel_accepted_keeps_workorder_with_canceled_results_as_canceled(admin, db, env):  # 7.4 취소된 실적이 붙은 작업지시는 지우지 않고 취소 상태로 남긴다(고아 행 방지)
    from erp.modules.pd.models import PdWorkResult

    plan = make_plan(admin, db, env["item"], "3")
    wos = make_workorders(admin, db, plan)
    rid = add_result(db, wos[1]["wo_seq"], good="1", canceled=True, no="WR202701050077")  # 취소된 실적만 있다
    setup_mes(db)
    dispatch_mes(db)
    assert action(admin, "FrmWPDPlan", "cancel_wo", [plan_by_no(admin, plan["plan_no"])])["result"]["done"] == 1
    setup_mes(db)
    dispatch_mes(db)
    assert wo_obj(db, wos[0]["wo_seq"]) is None  # 실적이 없던 작업지시는 지운다
    kept = wo_obj(db, wos[1]["wo_seq"])
    assert kept is not None and code_name(kept["status"]) == "취소"  # 취소된 실적이 붙은 것은 남긴다
    with sys_ctx(), db() as s:
        assert s.get(PdWorkResult, rid).wo_seq == wos[1]["wo_seq"]  # 실적이 가리키는 작업지시가 있다
    assert plan_obj(db, plan["plan_seq"])["is_wo_created"] is False  # 살아 있는 작업지시가 없으니 다시 만들 수 있다
    assert action(admin, "FrmWPDPlan", "create_wo", [plan_by_no(admin, plan["plan_no"])])["result"]["done"] == 1
    assert len([w for w in workorders(db, plan["plan_seq"]) if code_name(w["status"]) != "취소"]) == 2
