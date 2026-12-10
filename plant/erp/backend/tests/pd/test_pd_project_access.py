"""04 생산 프로젝트 데이터 권한 (7.1절, 8.3절): 계획·의뢰의 기존 행 수정·삭제·중단, 머리 조회, Jump init이 권한 없는 프로젝트를 막는다."""

import pytest
from sqlalchemy import select

from erp.modules.pd.models import PdPlan, PdReq, PdReqRow, PdWorkorder
from tests.pj.projectkit import make_confirmed_project

from .plankit import (  # noqa: F401
    mes_in,
    PLAN, REQ, action, add_wbs, list_plans, make_plan, make_producible_item, make_workorders, mes02, ok, open_req, plan_by_no,
    plan_obj, plan_row, req_row, save_plans, save_req, sys_ctx, wo_obj,
)


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    item = make_producible_item(db, "TPA-001", std_times=None)
    return {"pjt": pjt, "item": item}


@pytest.fixture()
def outsider(make_user, login_as):
    """생산 그룹(계획·의뢰 쓰기)이지만 어떤 프로젝트의 권한도 없는 사용자."""
    make_user("pd_outsider", ["생산"])
    return login_as("pd_outsider")


# ---------------------------------------------------------------- 주간생산계획입력

def test_plan_outsider_cannot_stop_update_or_delete_existing(admin, outsider, db, env):  # 7.1·8.3 기존 계획 행의 프로젝트에 권한이 없으면 막는다
    pjt = env["pjt"]
    plan = make_plan(admin, db, env["item"], "3", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    wos = make_workorders(admin, db, plan)
    n_mes = len(mes02(db))
    row = plan_by_no(admin, plan["plan_no"])
    r = save_plans(outsider, [{**row, "_state": "U", "is_stopped": True}])  # 중단 → 작업지시 중단 + IF-MES-02
    assert r.status_code == 403, r.text
    assert plan_obj(db, plan["plan_seq"])["is_stopped"] is False and not any(wo_obj(db, w["wo_seq"])["is_stopped"] for w in wos)
    assert len(mes02(db)) == n_mes
    r = save_plans(outsider, [{**row, "_state": "U", "remark": "바꿈"}])
    assert r.status_code == 403, r.text
    # 확정 전 계획 삭제
    free = make_plan(admin, db, env["item"], "2", confirm=False, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    r = save_plans(outsider, [{**free, "_state": "D"}])
    assert r.status_code == 403, r.text
    assert plan_obj(db, free["plan_seq"]) is not None


def test_plan_outsider_cannot_move_row_into_authorized_project_or_out(admin, outsider, db, env):  # 바뀐 뒤 프로젝트에도 권한이 있어야 한다
    pjt = env["pjt"]
    other = make_confirmed_project(admin, db, units=1)
    free = make_plan(admin, db, env["item"], "2", confirm=False)  # 프로젝트 없는 계획
    # 프로젝트 없는 행을 권한 없는 프로젝트로 옮기려는 시도
    r = save_plans(outsider, [{**free, "_state": "U", "pjt_seq": pjt.pjt_seq, "unit_seq": pjt.unit_seqs[0]}])
    assert r.status_code == 403, r.text
    assert plan_obj(db, free["plan_seq"])["pjt_seq"] is None
    assert other.pjt_seq != pjt.pjt_seq


def test_plan_update_rejects_wbs_of_other_project(admin, db, env):  # 5.3.3 U 행의 wbs_key도 그 프로젝트의 WBS여야 한다
    pjt = env["pjt"]
    other = make_confirmed_project(admin, db, units=1)
    wbs = add_wbs(db, other.pjt_seq)
    free = make_plan(admin, db, env["item"], "2", confirm=False, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    r = save_plans(admin, [{**free, "_state": "U", "wbs_key": wbs}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "wbs_key", r.text


# ---------------------------------------------------------------- 생산의뢰입력

def _make_req_doc(admin, db, env, *, with_other_free_row=True):
    """권한 없는 프로젝트의 행과(옵션) 프로젝트 없는 행이 한 문서에 든 의뢰를 만든다."""
    pjt, item = env["pjt"], env["item"]
    rows = [req_row(db, item, "5", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], remark="프로젝트")]
    if with_other_free_row:
        rows.append(req_row(db, item, "3", remark="표준"))
    ok(save_req(admin, db, rows))
    with sys_ctx(), db() as s:
        r = s.scalars(select(PdReq).order_by(PdReq.req_seq.desc())).first()
        return r.req_seq


def test_req_outsider_cannot_update_delete_or_read_doc(admin, outsider, db, env):  # 7.1·8.3 문서의 기존 행 프로젝트에 권한이 없으면 모두 막는다
    seq = _make_req_doc(admin, db, env)
    q = open_req(admin, seq)
    head, rows = q["head"], q["sheets"]["items"]["rows"]
    proj_row = next(r for r in rows if r["remark"] == "프로젝트")
    free_row = next(r for r in rows if r["remark"] == "표준")
    body = lambda row: {"head": {**head, "_state": "U"}, "sheets": {"items": [row]}}  # noqa: E731
    assert outsider.post(f"{REQ}/save", json=body({**proj_row, "_state": "U", "req_qty": "9"})).status_code == 403
    assert outsider.post(f"{REQ}/save", json=body({**proj_row, "_state": "D"})).status_code == 403
    assert outsider.post(f"{REQ}/save", json=body({**free_row, "_state": "U", "req_qty": "9"})).status_code == 403  # 권한 없는 행이 든 문서의 다른 행
    assert outsider.post(f"{REQ}/save", json={"head": {**head, "_state": "U", "remark": "머리만"}, "sheets": {"items": []}}).status_code == 403
    assert outsider.post(f"{REQ}/delete", json={"key": {"req_seq": seq}}).status_code == 403
    assert outsider.post(f"{REQ}/query", json={"cond": {}, "key": {"req_seq": seq}}).status_code == 403  # 머리째 숨긴다
    got = ok(outsider.post(f"{REQ}/query", json={"cond": {}}))
    assert got["head"] is None or got["head"]["req_seq"] != seq  # 키 없는 조회가 그 문서를 고르지 않는다
    with sys_ctx(), db() as s:
        assert s.get(PdReq, seq) is not None
        assert {(x.remark, x.req_qty) for x in s.scalars(select(PdReqRow).where(PdReqRow.req_seq == seq))} == {("프로젝트", 5), ("표준", 3)}


# ---------------------------------------------------------------- 생산입고입력

def test_prod_in_outsider_cannot_read_doc_head(admin, outsider, db, env, mes_in, no_blockers):  # 7.1 key 머리 조회도 권한 없는 프로젝트의 행이 있으면 머리째 403
    from datetime import date
    from decimal import Decimal

    from erp.modules.pd import services as pd_services
    from erp.modules.pd.models import PdProdIn

    from .plankit import PROD_IN, default_wh, recv_result, result_of, set_site

    pjt = env["pjt"]
    item = make_producible_item(db, "TPA-PI")
    set_site(db, item, in_wh_seq=default_wh(db))
    wos = make_workorders(admin, db, make_plan(admin, db, item, "3", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    recv_result(mes_in, wos[1], "WR202701050991", good="3")
    rseq = result_of(db, "WR202701050991")["result_seq"]
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=rseq, in_qty=Decimal(3), in_date=date(2027, 1, 5), is_auto=False)
        doc = s.scalars(select(PdProdIn).order_by(PdProdIn.prod_in_seq.desc())).first().prod_in_seq
    assert ok(admin.post(f"{PROD_IN}/query", json={"cond": {}, "key": {"prod_in_seq": doc}}))["head"]["prod_in_seq"] == doc
    assert outsider.post(f"{PROD_IN}/query", json={"cond": {}, "key": {"prod_in_seq": doc}}).status_code == 403
    got = ok(outsider.post(f"{PROD_IN}/query", json={"cond": {}}))
    assert got["head"] is None or got["head"]["prod_in_seq"] != doc


@pytest.fixture()
def no_blockers(monkeypatch):
    """미결 부적합·공정검사 차단(7.7)은 이 시험의 관심이 아니라 풀어 둔다."""
    from erp.modules.qc import services as qc_services

    monkeypatch.setattr(qc_services, "open_ncr_blockers", lambda s, *, wo_seq: qc_services.ProdInBlockers(blocked=False, reasons=[], open_ncr_cnt=0))


# ---------------------------------------------------------------- 작업실적입력: 서버가 정하는 칸 (5.4.1절, 7.5절)

def test_result_new_row_ignores_requested_project_unit_wbs_item(admin, db, env):  # 요청이 프로젝트·호기·WBS·품목을 덮어쓰지 못한다
    from .plankit import biz_unit

    other = make_confirmed_project(admin, db, units=1)
    other_item = make_producible_item(db, "TPA-OTH", std_times=None)
    wo = make_workorders(admin, db, make_plan(admin, db, env["item"], "5"))[0]  # 프로젝트 없는 작업지시
    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    row = {"_state": "A", "wo_seq": wo["wo_seq"], "good_qty": "2", "bad_qty": "0", "pjt_seq": other.pjt_seq, "unit_seq": other.unit_seqs[0],
           "wbs_key": add_wbs(db, other.pjt_seq), "item_seq": other_item}
    ok(admin.post("/api/v1/pd/FrmWPDWorkResult/save", json={"head": {"biz_unit_seq": bu, "work_date": "2027-01-05"}, "sheets": {"sheet1": [row]}}))
    with sys_ctx(), db() as s:
        from erp.modules.pd.models import PdWorkResult

        res = s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == wo["wo_seq"])).one()
        assert (res.pjt_seq, res.unit_seq, res.wbs_key, res.item_seq) == (None, None, None, env["item"])
    # 기존 행 수정(U)에서도 같은 칸은 바뀌지 않는다
    q = ok(admin.post("/api/v1/pd/FrmWPDWorkResult/query", json={"cond": {"biz_unit_seq": bu, "work_date": "2027-01-05"}}))
    got = next(r for r in q["sheets"]["sheet1"]["rows"] if r["wo_seq"] == wo["wo_seq"])
    ok(admin.post("/api/v1/pd/FrmWPDWorkResult/save", json={"head": {"biz_unit_seq": bu, "work_date": "2027-01-05"}, "sheets": {"sheet1": [
        {**got, "_state": "U", "good_qty": "3", "pjt_seq": other.pjt_seq, "unit_seq": other.unit_seqs[0], "item_seq": other_item, "wbs_key": "x"}]}}))
    with sys_ctx(), db() as s:
        res = s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == wo["wo_seq"])).one()
        assert (res.good_qty, res.pjt_seq, res.unit_seq, res.wbs_key, res.item_seq) == (3, None, None, None, env["item"])


def test_plan_update_cannot_change_src_kind(admin, db, env):  # 서버가 정하는 원천구분은 U 행의 요청 값으로 바뀌지 않는다
    from plant_common.codes import code

    free = make_plan(admin, db, env["item"], "2", confirm=False)
    assert free["src_kind"] == code("6017", "직접입력")
    ok(save_plans(admin, [{**free, "_state": "U", "src_kind": code("6017", "생산의뢰"), "remark": "x"}]))
    assert plan_obj(db, free["plan_seq"])["src_kind"] == code("6017", "직접입력")


# ---------------------------------------------------------------- Jump init·재작업지시 머리 (7.1절, 8.3절)

def test_jumps_and_rework_head_refuse_unauthorized_project(admin, outsider, db, env, mes_in):  # 권한 없는 프로젝트의 작업지시·불량 실적은 Jump init도 머리 조회도 막는다
    from .plankit import BAD_LIST, REWORK, WOL, recv_result, result_of

    pjt = env["pjt"]
    wos = make_workorders(admin, db, make_plan(admin, db, env["item"], "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    wo = wos[0]
    recv_result(mes_in, wo, "WR202701050881", good="8", bad="2")
    rseq = result_of(db, "WR202701050881")["result_seq"]
    row = {"wo_seq": wo["wo_seq"], "wo_no": wo["wo_no"]}
    for j in ("to_result", "to_matout"):
        assert outsider.post(f"{WOL}/jump/{j}", json={"rows": [row]}).status_code == 403, j
        assert admin.post(f"{WOL}/jump/{j}", json={"rows": [row]}).status_code == 200, j
    bad = ok(admin.post(f"{BAD_LIST}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}))["sheets"]["list"]["rows"][0]
    assert outsider.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [bad]}).status_code == 403
    assert admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [bad]}).status_code == 200
    # 재작업지시 머리 조회와 기본공정가져오기
    key = {"orig_wo_seq": wo["wo_seq"], "src_result_seq": rseq}
    assert outsider.post(f"{REWORK}/query", json={"cond": {}, "key": key}).status_code == 403
    assert admin.post(f"{REWORK}/query", json={"cond": {}, "key": key}).status_code == 200
    r = outsider.post(f"{REWORK}/actions/load_default", json={"head": key, "sheets": {"steps": []}, "rows": [], "params": {}})
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------- 공수가 실적을 따라간다 (7.5절 "공수 수신", 06 원가 배부기준)

def test_labor_follows_result_date_workcenter_and_project_on_resend(admin, db, env, mes_in):  # 실적 재수신으로 작업일·워크센터가 바뀌면 공수 행도 바뀐다
    from datetime import date

    from erp.modules.pd.models import PdWorkcenter

    from .plankit import LABOR_PATH, RESULT_PATH, emp_no, labor_body, labors_of, result_body, result_of

    pjt = env["pjt"]
    wos = make_workorders(admin, db, make_plan(admin, db, env["item"], "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    w1 = wos[0]
    assert mes_in(RESULT_PATH, result_body(w1["wo_no"], "WR202701050771", 1, good="5", proc_done=False)).status_code == 200
    assert mes_in(LABOR_PATH, labor_body("WR202701050771", w1["wo_no"], emp_no(db, 0), 120, 1)).status_code == 200
    rseq = result_of(db, "WR202701050771")["result_seq"]
    first = labors_of(db, rseq)[0]
    assert first["work_date"] == date(2027, 1, 5) and first["wc_seq"] == w1["wc_seq"] and first["pjt_seq"] == pjt.pjt_seq
    with db() as s:
        other_wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "WC170")).one()
        other_wc_seq, other_cd = other_wc.wc_seq, other_wc.wc_cd
    assert other_wc_seq != w1["wc_seq"]
    r = mes_in(RESULT_PATH, result_body(w1["wo_no"], "WR202701050771", 2, good="5", proc_done=False, work_date="2027-01-06", wc_cd=other_cd))
    assert r.status_code == 200, r.text
    res = result_of(db, "WR202701050771")
    assert res["work_date"] == date(2027, 1, 6) and res["wc_seq"] == other_wc_seq
    lab = labors_of(db, rseq)[0]
    assert (lab["work_date"], lab["wc_seq"], lab["pjt_seq"], lab["unit_seq"]) == (date(2027, 1, 6), other_wc_seq, pjt.pjt_seq, pjt.unit_seqs[0])


# ---------------------------------------------------------------- IF-MES-05 생산입고 대상 수신 검증 (7.5절)

def test_prod_in_target_checks_origin_work_order_and_closed_month(admin, db, env, mes_in):  # 다른 수신(IF-MES-03)과 같은 검증·보류
    from .plankit import PRODIN_PATH, RESULT_PATH, prod_in_body, recv_result, result_body, result_of
    from .test_FrmWPDWorkResult import close_production, open_production

    wos = make_workorders(admin, db, make_plan(admin, db, env["item"], "10"))
    w2 = wos[1]
    recv_result(mes_in, w2, "WR202701050661", good="10")
    # 작업지시번호가 그 실적의 것이 아니면 422 key_changed
    r = mes_in(PRODIN_PATH, prod_in_body("WR202701050661", 1, "대상", wo_no=wos[0]["wo_no"]))
    assert r.status_code == 422 and r.json()["code"] == "key_changed", r.text
    # ERP에서 입력한 실적번호에는 받지 않는다
    erp_no = _erp_result_no(admin, db, wos[0])
    r = mes_in(PRODIN_PATH, prod_in_body(erp_no, 1, "대상"))
    assert r.status_code == 409 and r.json()["code"] == "result_no_conflict", r.text
    # 마감월이면 보류
    close_production(db)
    r = mes_in(PRODIN_PATH, prod_in_body("WR202701050661", 2, "대상취소"))
    assert r.status_code == 200 and r.json()["held"] == 1, r.text
    assert result_of(db, "WR202701050661")["mes_in_seq_no"] in (None, 0)  # 순번도 올리지 않는다
    open_production(db)
    assert mes_in(PRODIN_PATH, prod_in_body("WR202701050661", 2, "대상취소", wo_no=w2["wo_no"])).json()["processed"] == 1  # 맞는 작업지시번호는 된다


def _erp_result_no(admin, db, wo):
    from .plankit import biz_unit

    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    head = {"biz_unit_seq": bu, "work_date": "2027-01-05"}
    ok(admin.post("/api/v1/pd/FrmWPDWorkResult/save", json={"head": head, "sheets": {"sheet1": [
        {"_state": "A", "wo_seq": wo["wo_seq"], "good_qty": "1", "bad_qty": "0"}]}}))
    q = ok(admin.post("/api/v1/pd/FrmWPDWorkResult/query", json={"cond": head}))
    return next(r["result_no"] for r in q["sheets"]["sheet1"]["rows"] if r["wo_seq"] == wo["wo_seq"])


def test_change_log_outsider_cannot_read_plan_or_req(admin, outsider, db, env):  # 변경내역 팝업도 프로젝트 데이터 권한을 따른다(7.1·8.3)
    pjt = env["pjt"]
    plan = make_plan(admin, db, env["item"], "3", confirm=False, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    seq = _make_req_doc(admin, db, env)
    url = "/api/v1/sy/change-log"
    for prm in ({"program_id": "FrmWPDPlan", "table": "pd_plan", "key": str(plan["plan_seq"])},
                {"program_id": "FrmWPDReq", "table": "pd_req,pd_req_row", "key": str(seq)}):
        assert admin.get(url, params=prm).status_code == 200, prm
        assert outsider.get(url, params=prm).status_code == 403, prm
