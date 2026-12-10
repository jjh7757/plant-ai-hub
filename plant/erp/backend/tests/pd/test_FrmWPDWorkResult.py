"""작업실적입력 (ERP 04 5.4.1절, 7.5·7.8·7.12절, 4.2절) + IF-MES-03·05 수신, IF-PMS-06 송신.

MES 수신(IF-MES-03)의 규칙 시험이 이 파일에 함께 있다(공수 IF-MES-04는 작업공수조회, 투입 IF-MES-06은 실자재투입현황 테스트).
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due, release_hold

from erp.modules.ac.models import AcBizClose
from erp.modules.da.models import DaBizUnit, DaItem, DaUnit, DaWh
from erp.modules.ifm.models import IfOutbox
from erp.modules.lg.models import LgStock, LgStockLedger
from erp.modules.pd import services as pd_services
from erp.modules.pd.models import (
    PdItemProcMat, PdProdIn, PdProdInRow, PdSiteItem, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult,
)
from erp.modules.pj.models import PjMatOut, PjMatOutRow
from erp.modules.qc.models import QcInspReq
from tests.lg import ledgerhelp as lgh
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    INPUT_PATH, LABOR_PATH, PRODIN_PATH, RESULT, RESULT_PATH, add_wbs, biz_unit, emp_no, inputs_of, labors_of, make_plan,
    make_producible_item, make_workorders, mes02, mes_in, ok, pms06, prod_in_body, result_body, result_of, set_site, set_wo, sys_ctx,
    wo_obj,
)  # noqa: F401

D = "2027-01-05"


@pytest.fixture()
def env(admin, db):
    item = make_producible_item(db, "TWR-001")
    plan = make_plan(admin, db, item, "10")
    wos = make_workorders(admin, db, plan)  # 순서 10(P50, 최종 아님), 20(P70, 최종)
    return {"item": item, "wos": wos, "w1": wos[0], "w2": wos[1]}


def recv(mes_in, wo, no="WR202701050001", seq=1, good="10", **kw):
    r = mes_in(RESULT_PATH, result_body(wo["wo_no"], no, seq, good=good, **kw))
    assert r.status_code == 200, r.text
    return r.json()


def close_production(db, yyyymm="202701"):
    with sys_ctx(), db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.merge(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm=yyyymm, biz_kind="PRODUCTION", is_closed=True))


def open_production(db, yyyymm="202701"):
    with sys_ctx(), db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.merge(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm=yyyymm, biz_kind="PRODUCTION", is_closed=False))


def save(c, db, rows, *, head=None, labor=None, mat=None, status=200):
    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    body = {"head": head if head is not None else {"biz_unit_seq": bu, "work_date": D}, "sheets": {"sheet1": rows}}
    if labor is not None:
        body["sheets"]["labor"] = labor
    if mat is not None:
        body["sheets"]["mat"] = mat
    r = c.post(f"{RESULT}/save", json=body)
    assert r.status_code == status, r.text
    return r


def query(c, db, **cond):
    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    return ok(c.post(f"{RESULT}/query", json={"cond": {"biz_unit_seq": bu, "work_date": D, **cond}}))


def act(c, name, rows, status=200):
    r = c.post(f"{RESULT}/actions/{name}", json={"rows": rows, "params": {}})
    assert r.status_code == status, r.text
    return r.json()


def new_row(wo, good="10", bad="0", **kw):
    return {"_state": "A", "wo_seq": wo["wo_seq"], "good_qty": good, "bad_qty": bad, **kw}


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


# ---------------------------------------------------------------- 정의

def test_definition_matches_design(admin):  # 5.4.1 버튼·머리·시트·탭·자재 탭 버튼
    d = admin.get(f"{RESULT}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [f["label"] for f in d["head"]["fields"]] == ["사업단위", "생산부서", "작업일", "워크센터"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업지시번호", "워크센터", "제품명", "제품번호", "제품규격", "공정차수", "공정", "공정품명", "공정품번호", "작업지시수량", "생산수량", "양품수량",
        "불량수량", "작업시작시간", "작업종료시간", "작업시간(분)", "작업인원", "작업공수", "대표작업자", "LotNo", "유효일", "실적번호", "원천", "공정완료",
        "불량유형", "프로젝트번호", "호기품명", "WBS", "입고상태"]
    assert [t["label"] for t in d["tabs"]] == ["자재", "작업자"]
    assert labels(d["sheets"][1]["columns"]) == ["자재명", "자재규격", "단위", "소요수량", "투입수량", "LotNo", "용해번호", "현장(출고)창고", "비고", "원천",
                                                 "투입처리", "출고연결"]
    assert labels(d["sheets"][2]["columns"]) == ["사번", "작업시간(분)", "작업공수"]
    assert [a["label"] for a in d["actions"]] == ["소요자재조회", "투입처리", "투입취소", "건별투입자재삭제", "출고자재가져오기"]
    assert d["sheets"][0]["select_query"] is True


# ---------------------------------------------------------------- IF-MES-03 수신 (7.5절)

def test_mes_result_is_saved_and_updates_workorder(admin, db, env, mes_in):  # 7.5 수신 키·작업지시 갱신, 7.8 완료
    w1 = env["w1"]
    body = recv(mes_in, w1, "WR202701050001", 1, good="10", wc_cd="WC150", rep_emp_no=emp_no(db), lot_no="LOT-A")
    assert body["processed"] == 1 and body["warnings"] == []
    r = result_of(db, "WR202701050001")
    assert r["source"] == code_of(db, "6013", "MES") and r["good_qty"] == Decimal(10) and r["prod_qty"] == Decimal(10)
    assert r["close_kind"] == "정상" and r["is_proc_done"] is True and r["mes_seq_no"] == 1 and r["lot_no"] == "LOT-A"
    assert r["labor_hr"] == Decimal(4) and r["rep_emp_seq"] is not None and r["pjt_seq"] is None
    wo = wo_obj(db, w1["wo_seq"])
    assert wo["good_qty_sum"] == Decimal(10) and wo["is_proc_done"] is True and wo["mes_wc_cd"] == "WC150"
    assert wo["status"] == code_of(db, "6012", "완료")  # 최종 공정이 아니고 양품 누계 ≥ 지시수량 + 공정 완료
    assert [m["payload"]["status"] for m in mes02(db, w1["wo_no"])][-1] == "완료"


def code_of(db, major, name):
    with db() as s:
        return code(major, name, session=s)


def test_seq_rule_ignores_old_and_equal_and_overwrites_newer(admin, db, env, mes_in):  # 7.5 수신 키, 7.8 완료 되돌림
    w1 = env["w1"]
    recv(mes_in, w1, "WR202701050002", 2, good="10")
    same = recv(mes_in, w1, "WR202701050002", 2, good="3")
    old = recv(mes_in, w1, "WR202701050002", 1, good="3")
    assert same["skipped"] == 1 and old["skipped"] == 1
    assert result_of(db, "WR202701050002")["good_qty"] == Decimal(10)
    newer = recv(mes_in, w1, "WR202701050002", 3, good="4")  # 정정: 양품이 모자라 완료가 깨진다
    assert newer["processed"] == 1
    assert result_of(db, "WR202701050002")["good_qty"] == Decimal(4)
    wo = wo_obj(db, w1["wo_seq"])
    assert wo["good_qty_sum"] == Decimal(4) and wo["status"] == code_of(db, "6012", "작성")
    assert [m["payload"]["status"] for m in mes02(db, w1["wo_no"])][-2:] == ["완료", "작성"]


def test_quantity_must_equal_good_plus_bad(admin, db, env, mes_in):  # 7.5 수량
    r = mes_in(RESULT_PATH, result_body(env["w1"]["wo_no"], "WR202701050003", 1, good="5", bad="1", prod="7"))
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    assert result_of(db, "WR202701050003") is None


def test_zero_quantity_result_only_adds_labor(admin, db, env, mes_in):  # 7.5 수량: 수량 0 실적은 공수에만 쓰인다
    w2 = env["w2"]
    recv(mes_in, w2, "WR202701050004", 1, good="0", proc_done=False)
    r = result_of(db, "WR202701050004")
    assert r["prod_qty"] == 0 and r["labor_hr"] == Decimal(4) and r["in_status"] is None
    assert wo_obj(db, w2["wo_seq"])["good_qty_sum"] == 0


def test_unknown_workorder_is_404(admin, db, mes_in):  # 7.5 작업지시를 못 찾을 때
    r = mes_in(RESULT_PATH, result_body("NOPE000", "WR202701050005", 1, good="1"))
    assert r.status_code == 404 and r.json()["code"] == "wo_not_found"


def test_closed_month_holds_then_release_reprocesses(admin, db, env, mes_in):  # 7.5 마감월 실적
    close_production(db)
    body = recv(mes_in, env["w1"], "WR202701050006", 1, good="10")
    assert body["held"] == 1 and body["processed"] == 0 and result_of(db, "WR202701050006") is None
    with db() as s:
        o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-03", IfOutbox.if_key == "WR202701050006")).one()
        assert o.hold_reason == "생산실적마감 202701" and o.state == code("1010", "보류", session=s)
    open_production(db)
    with sys_ctx(), db() as s:
        assert release_hold("생산실적마감 202701", session=s) == 1
    with sys_ctx():
        dispatch_due()
    assert result_of(db, "WR202701050006")["good_qty"] == Decimal(10)


def test_stopped_workorder_accepts_only_forced_close_with_zero(admin, db, env, mes_in):  # 7.4·7.5 종료구분
    w1 = env["w1"]
    set_wo(db, w1["wo_seq"], is_stopped=True)
    r = mes_in(RESULT_PATH, result_body(w1["wo_no"], "WR202701050007", 1, good="2"))
    assert r.status_code == 409 and r.json()["code"] == "wo_stopped"
    r = mes_in(RESULT_PATH, result_body(w1["wo_no"], "WR202701050007", 2, good="0", proc_done=False, close_kind="강제종료"))
    assert r.status_code == 200 and result_of(db, "WR202701050007")["close_kind"] == "강제종료"


def test_cancel_notice_reverts_labor_inputs_and_completion(admin, db, env, mes_in):  # 7.5 수신 키(취소), 7.8 완료 되돌림
    w1 = env["w1"]
    recv(mes_in, w1, "WR202701050008", 1, good="10")
    res = result_of(db, "WR202701050008")
    assert wo_obj(db, w1["wo_seq"])["status"] == code_of(db, "6012", "완료")
    ok_r = mes_in(LABOR_PATH, {"result_no": "WR202701050008", "wo_no": w1["wo_no"], "emp_no": emp_no(db), "work_min": 60, "worker_cnt": 1,
                               "labor_hr": "1", "result_seq_no": 1})
    assert ok_r.status_code == 200 and len(labors_of(db, res["result_seq"])) == 1
    cancel = recv(mes_in, w1, "WR202701050008", 2, good="10", is_canceled=True)
    assert cancel["processed"] == 1
    r = result_of(db, "WR202701050008")
    assert r["is_canceled"] is True and r["in_status"] is None and labors_of(db, r["result_seq"]) == []
    wo = wo_obj(db, w1["wo_seq"])
    assert wo["good_qty_sum"] == 0 and wo["is_proc_done"] is False and wo["status"] == code_of(db, "6012", "작성")
    # 받은 적 없는 실적의 취소는 되돌릴 것이 없다
    assert recv(mes_in, w1, "WR202701059999", 1, good="1", is_canceled=True)["skipped"] == 1


def test_warnings_do_not_block_the_save(admin, db, env, mes_in):  # 7.5 수신 경고
    body = recv(mes_in, env["w1"], "WR202701050009", 1, good="10", wc_cd="NOWC", defect_type_cd="NODEF", rep_emp_no="NOEMP")
    assert body["processed"] == 1 and len(body["warnings"]) == 3
    r = result_of(db, "WR202701050009")
    assert r["wc_seq"] == env["w1"]["wc_seq"] and r["defect_type_seq"] is None and r["rep_emp_seq"] is None


def test_labor_hr_defaults_to_min_times_workers(admin, db, env, mes_in):  # 7.5 작업공수
    recv(mes_in, env["w1"], "WR202701050010", 1, good="5", proc_done=False, labor_hr=None, work_min=90, worker_cnt=2)
    assert result_of(db, "WR202701050010")["labor_hr"] == Decimal(3)


def test_final_process_result_waits_for_prod_in(admin, db, env, mes_in):  # 7.5 최종 공정 실적, 4.4 입고상태
    recv(mes_in, env["w1"], "WR202701050011", 1, good="10")
    assert result_of(db, "WR202701050011")["in_status"] is None  # 최종 공정이 아니다
    recv(mes_in, env["w2"], "WR202701050012", 1, good="10")
    r = result_of(db, "WR202701050012")
    assert r["in_status"] == code_of(db, "6015", "입고대기") and r["final_insp_yn"] is False
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "작성")  # 최종 공정은 생산입고까지 있어야 완료(7.8)


def test_rework_workorder_result_is_not_a_target(admin, db, env, mes_in):  # 7.5 최종 공정 실적(재작업 아님), 7.8 재작업은 공정완료만
    w2 = env["w2"]
    set_wo(db, w2["wo_seq"], work_kind=code_of(db, "6011", "재작업"))
    recv(mes_in, w2, "WR202701050013", 1, good="1")
    assert result_of(db, "WR202701050013")["in_status"] is None
    assert wo_obj(db, w2["wo_seq"])["status"] == code_of(db, "6012", "완료")  # 재작업은 공정 완료 표시만 본다


def test_final_inspection_request_created(admin, db, env, mes_in):  # 7.5 최종 공정 실적, 6.5 검사의뢰 생성
    set_site(db, env["item"], is_final_insp=True)
    recv(mes_in, env["w2"], "WR202701050014", 1, good="10", lot_no="LOT-F")
    r = result_of(db, "WR202701050014")
    assert r["final_insp_yn"] is True
    with db() as s:
        q = s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == r["result_seq"])).one()
        assert q.req_qty == Decimal(10) and q.item_seq == env["item"] and q.insp_kind == code("6031", "최종검사", session=s)
    recv(mes_in, env["w2"], "WR202701050014", 2, good="9", bad="1", lot_no="LOT-F")  # 정정: 아직 검사 전이라 의뢰 수량을 고친다
    with db() as s:
        assert s.scalars(select(QcInspReq).where(QcInspReq.src_seq == r["result_seq"])).one().req_qty == Decimal(9)


def insp_reqs(db, result_seq):
    with db() as s:
        return [q.insp_req_seq for q in s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == result_seq))]


def start_insp(db, result_seq):
    with sys_ctx(), db() as s:
        for q in s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == result_seq)):
            q.insp_qty = Decimal(1)


def test_manual_delete_cancels_final_insp_request(admin, db, env):  # 6.5 검사의뢰 취소, 5.4.1 삭제
    set_site(db, env["item"], is_final_insp=True)
    save(admin, db, [new_row(env["w2"], "10")])
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    assert result_of(db, row["result_no"])["final_insp_yn"] is True and len(insp_reqs(db, row["result_seq"])) == 1
    r = save(admin, db, [{**row, "_state": "D"}])
    assert insp_reqs(db, row["result_seq"]) == [] and result_of(db, row["result_no"]) is None
    assert "남아 있습니다" not in r.json()["message"]


def test_manual_delete_blocked_when_final_insp_started(admin, db, env):  # 6.5 검사가 시작된 의뢰는 취소할 수 없다
    set_site(db, env["item"], is_final_insp=True)
    save(admin, db, [new_row(env["w2"], "10")])
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    start_insp(db, row["result_seq"])
    r = save(admin, db, [{**row, "_state": "D"}], status=409)
    assert "검사가 시작된" in r.json()["message"]
    assert len(insp_reqs(db, row["result_seq"])) == 1 and result_of(db, row["result_no"]) is not None


def test_mes_cancel_cancels_final_insp_request(admin, db, env, mes_in):  # 6.5·7.5 수신 키(취소): 검사 전 의뢰는 지운다
    set_site(db, env["item"], is_final_insp=True)
    recv(mes_in, env["w2"], "WR202701050031", 1, good="10")
    res = result_of(db, "WR202701050031")
    assert res["final_insp_yn"] is True and len(insp_reqs(db, res["result_seq"])) == 1
    body = recv(mes_in, env["w2"], "WR202701050031", 2, good="10", is_canceled=True)
    assert body["processed"] == 1 and not body["warnings"]
    r = result_of(db, "WR202701050031")
    assert r["is_canceled"] is True and r["final_insp_yn"] is False and insp_reqs(db, r["result_seq"]) == []


def test_mes_cancel_with_started_insp_applies_and_warns(admin, db, env, mes_in):  # 6.5·7.5: 검사가 시작된 의뢰는 남기고 경고
    set_site(db, env["item"], is_final_insp=True)
    recv(mes_in, env["w2"], "WR202701050032", 1, good="10")
    res = result_of(db, "WR202701050032")
    start_insp(db, res["result_seq"])
    body = recv(mes_in, env["w2"], "WR202701050032", 2, good="10", is_canceled=True)
    assert body["processed"] == 1 and any("검사가 시작된 검사의뢰가 남아 있습니다" in w for w in body["warnings"])
    r = result_of(db, "WR202701050032")
    assert r["is_canceled"] is True and r["final_insp_yn"] is True and len(insp_reqs(db, r["result_seq"])) == 1


@pytest.fixture()
def auto_in(monkeypatch):
    calls = []

    def fake(s, **kw):
        calls.append(kw)
        return (1, 1)

    monkeypatch.setattr(pd_services, "create_prod_in", fake)
    return calls


def test_auto_in_conditions(admin, db, env, mes_in, auto_in):  # 7.5 자동입고 조건
    set_site(db, env["item"], is_auto_in=True, is_final_insp=False)
    w2 = env["w2"]
    # WC170은 사내외주 워크센터 → 자동입고 안 함
    recv(mes_in, w2, "WR202701050015", 1, good="10")
    assert auto_in == []
    # 사내생산 워크센터(MES가 배분한 WC150) → 한다
    recv(mes_in, w2, "WR202701050016", 1, good="10", wc_cd="WC150")
    assert len(auto_in) == 1
    kw = auto_in[0]
    assert kw["in_qty"] == Decimal(10) and kw["is_auto"] is True and kw["result_seq"] == result_of(db, "WR202701050016")["result_seq"]
    # 최종검사여부가 켜진 품목은 자동입고하지 않고 검사의뢰를 만든다
    set_site(db, env["item"], is_final_insp=True)
    recv(mes_in, w2, "WR202701050017", 1, good="10", wc_cd="WC150")
    assert len(auto_in) == 1
    # 환경설정 끔
    set_site(db, env["item"], is_final_insp=False)
    with sys_ctx(), db() as s:
        from erp.modules.sy.models import SyEnv

        e = s.scalars(select(SyEnv).where(SyEnv.env_key == "PD_AUTO_IN")).one()
        e.env_value = "0"
    recv(mes_in, w2, "WR202701050018", 1, good="10", wc_cd="WC150")
    assert len(auto_in) == 1


def test_auto_in_blocked_keeps_waiting_with_warning(admin, db, env, mes_in, monkeypatch):  # 7.5 자동입고 조건: 7.7 차단이면 입고대기
    from plant_common.errors import Conflict

    set_site(db, env["item"], is_auto_in=True, is_final_insp=False)

    def blocked(s, **kw):
        raise Conflict("미결 부적합이 있어 입고할 수 없습니다.")

    monkeypatch.setattr(pd_services, "create_prod_in", blocked)
    body = recv(mes_in, env["w2"], "WR202701050019", 1, good="10", wc_cd="WC150")
    assert body["processed"] == 1 and any("자동입고를 하지 못해" in w for w in body["warnings"])
    assert result_of(db, "WR202701050019")["in_status"] == code_of(db, "6015", "입고대기")


def prod_in_rows(db, res_seq, qty):
    """생산입고(자동입고)가 이미 된 상태를 직접 만든다: 생산입고 행 + 원장 PDIN. 생산입고 처리는 다음 묶음이다."""
    with sys_ctx(), db() as s:
        r = s.get(PdWorkResult, res_seq)
        wh = s.scalars(select(DaWh).where(DaWh.biz_unit_seq == r.biz_unit_seq).order_by(DaWh.wh_cd)).first()
        head = PdProdIn(prod_in_no=f"TPI{res_seq:05d}", in_date=r.work_date, is_auto=True, biz_unit_seq=r.biz_unit_seq)
        s.add(head)
        s.flush()
        s.add(PdProdInRow(prod_in_seq=head.prod_in_seq, serl=1, wo_seq=r.wo_seq, result_seq=res_seq, item_seq=r.item_seq,
                          in_qty=Decimal(qty), wh_seq=wh.wh_seq, biz_unit_seq=r.biz_unit_seq))
        r.in_qty, r.in_status = Decimal(qty), code("6015", "입고완료", session=s)
        from erp.modules.lg.services import record_ledger

        record_ledger(s, src_kind="PDIN", src_seq=head.prod_in_seq, src_serl=1, io_kind="생산입고", io_date=r.work_date, wh_seq=wh.wh_seq,
                      item_seq=r.item_seq, qty=Decimal(qty), biz_unit_seq=r.biz_unit_seq)
        return head.prod_in_seq


def test_update_below_prod_in_qty_is_refused(admin, db, env, mes_in):  # 7.5 수신 키 + 입고수량 한도(7.7)
    recv(mes_in, env["w2"], "WR202701050020", 1, good="10")
    prod_in_rows(db, result_of(db, "WR202701050020")["result_seq"], "10")
    r = mes_in(RESULT_PATH, result_body(env["w2"]["wo_no"], "WR202701050020", 2, good="5"))
    assert r.status_code == 409 and r.json()["code"] == "in_qty_over"


def test_cancel_reverts_prod_in_unless_already_issued(admin, db, env, mes_in):  # 7.5 수신 키(자동입고 되돌림·이미 출고됐으면 거부)
    recv(mes_in, env["w2"], "WR202701050021", 1, good="10")
    res = result_of(db, "WR202701050021")
    head_seq = prod_in_rows(db, res["result_seq"], "10")
    cancel = recv(mes_in, env["w2"], "WR202701050021", 2, good="10", is_canceled=True)
    assert cancel["processed"] == 1
    with db() as s:
        assert s.get(PdProdIn, head_seq) is None
        assert s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDIN", LgStockLedger.src_seq == head_seq)).first() is None
        assert s.get(PdWorkResult, res["result_seq"]).in_qty == 0
    # 이미 출고된 재고면 거부
    recv(mes_in, env["w2"], "WR202701050022", 1, good="10")
    res2 = result_of(db, "WR202701050022")
    prod_in_rows(db, res2["result_seq"], "10")
    with sys_ctx(), db() as s:
        row = s.scalars(select(LgStock).where(LgStock.item_seq == env["item"])).first()
        row.qty = Decimal(0)  # 입고된 재고가 이미 나갔다
    r = mes_in(RESULT_PATH, result_body(env["w2"]["wo_no"], "WR202701050022", 2, good="10", is_canceled=True))
    assert r.status_code == 409
    assert result_of(db, "WR202701050022")["is_canceled"] is False


# ---------------------------------------------------------------- IF-MES-05 ② 생산입고 대상 (7.5절 입고등록 수신)

def test_mes05_prod_in_target_marks_and_unmarks(admin, db, env, mes_in):  # 7.5 입고등록 수신 ②
    recv(mes_in, env["w2"], "WR202701050023", 1, good="10")
    wait = code_of(db, "6015", "입고대기")
    r = mes_in(PRODIN_PATH, prod_in_body("WR202701050023", 1, "대상취소"))
    assert r.status_code == 200 and result_of(db, "WR202701050023")["in_status"] is None
    old = mes_in(PRODIN_PATH, prod_in_body("WR202701050023", 1, "대상"))  # 같은 순번은 무시
    assert old.json()["skipped"] == 1 and result_of(db, "WR202701050023")["in_status"] is None
    again = mes_in(PRODIN_PATH, prod_in_body("WR202701050023", 2, "대상"))
    assert again.json()["processed"] == 1 and result_of(db, "WR202701050023")["in_status"] == wait


def test_mes05_cancel_after_prod_in_only_warns(admin, db, env, mes_in):  # 7.5 입고등록 수신: 생산입고 뒤 대상취소
    recv(mes_in, env["w2"], "WR202701050024", 1, good="10")
    prod_in_rows(db, result_of(db, "WR202701050024")["result_seq"], "10")
    r = mes_in(PRODIN_PATH, prod_in_body("WR202701050024", 5, "대상취소")).json()
    assert r["processed"] == 1 and "생산입고 뒤 대상취소" in r["warnings"][0]
    assert result_of(db, "WR202701050024")["in_status"] == code_of(db, "6015", "입고완료")
    skipped = mes_in(PRODIN_PATH, prod_in_body("WR202701050024", 6, "대상")).json()  # 이미 입고됐으면 무시
    assert skipped["skipped"] == 1


def test_mes05_before_result_is_held_and_released(admin, db, env, mes_in):  # 7.5 입고등록 수신·공수 수신: 실적보다 먼저 오면 보류
    r = mes_in(PRODIN_PATH, prod_in_body("WR202701050025", 1, "대상"))
    assert r.json()["held"] == 1
    recv(mes_in, env["w2"], "WR202701050025", 1, good="10")  # 실적이 들어오면 보류가 풀려 대기로 돌아간다
    with db() as s:
        o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-05", IfOutbox.if_key == "WR202701050025")).one()
        assert o.state == code("1010", "대기", session=s)
    with sys_ctx():
        dispatch_due()
    assert result_of(db, "WR202701050025")["mes_in_seq_no"] == 1


# ---------------------------------------------------------------- IF-PMS-06 (7.12절)

@pytest.fixture()
def pjt_env(admin, db):
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TWR-PJ1")
    wbs = add_wbs(db, pjt.pjt_seq)
    plan = make_plan(admin, db, item, "2", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)
    wos = make_workorders(admin, db, plan)
    return {"pjt": pjt, "item": item, "wbs": wbs, "wos": wos}


def test_pms06_is_queued_per_wbs_with_counts(admin, db, pjt_env, mes_in):  # 7.12 계기·완료율 제안값·실적 시작/완료일·연동 키
    pjt, wbs, (w1, w2) = pjt_env["pjt"], pjt_env["wbs"], pjt_env["wos"]
    recv(mes_in, w1, "WR202701050031", 1, good="2")  # 첫 공정 완료(양품 ≥ 지시수량)
    rows = pms06(db)
    last = rows[-1]
    assert last["if_key"] == f"{pjt.pjt_no}|{wbs}|{len(rows)}" or last["if_key"].endswith("|1")
    p = last["payload"]
    assert p["erp_pjt_no"] == pjt.pjt_no and p["sec_grade"] is not None and p["data_origin"] is not None
    row = p["rows"][0]
    assert row["task_key"] == wbs and row["notice_no"] == 1 and row["wo_done"] == 1 and row["wo_total"] == 2 and row["wo_rework"] == 0
    assert row["rate_raw"] == "0.5" and row["act_from"] == D and row["act_to"] is None and row["last_result_at"]
    recv(mes_in, w2, "WR202701060001", 1, good="2", work_date="2027-01-06")  # 최종 공정: 입고 전이라 완료 아님 → 한 건 더 쌓인다
    rows2 = pms06(db)
    assert len(rows2) == 2 and rows2[-1]["payload"]["rows"][0]["notice_no"] == 2
    assert rows2[-1]["payload"]["rows"][0]["wo_done"] == 1


def test_pms06_completion_and_rework_excluded(admin, db, pjt_env, mes_in):  # 7.12 재작업 작업지시는 분자·분모에서 뺀다, 실적 완료일은 모두 완료일 때
    pjt, wbs, (w1, w2) = pjt_env["pjt"], pjt_env["wbs"], pjt_env["wos"]
    # 재작업 작업지시를 같은 WBS에 하나 더 둔다
    with sys_ctx(), db() as s:
        base = s.get(PdWorkorder, w1["wo_seq"])
        rw = PdWorkorder(wo_no="TREWORK0001", plan_seq=base.plan_seq, step_no=10, proc_seq=base.proc_seq, work_kind=code("6011", "재작업", session=s),
                         item_seq=base.item_seq, wo_qty=Decimal(1), status=code("6012", "작성", session=s), pjt_seq=base.pjt_seq,
                         unit_seq=base.unit_seq, wbs_key=base.wbs_key, biz_unit_seq=base.biz_unit_seq, good_qty_sum=Decimal(0))
        s.add(rw)
    recv(mes_in, w1, "WR202701050032", 1, good="2")
    row = pms06(db)[-1]["payload"]["rows"][0]
    assert row["wo_total"] == 2 and row["wo_rework"] == 1
    # 마지막 공정도 입고까지 끝나 완료되면 완료율 1, 실적 완료일 = 가장 늦은 작업일
    recv(mes_in, w2, "WR202701060002", 1, good="2", work_date="2027-01-06")
    prod_in_rows(db, result_of(db, "WR202701060002")["result_seq"], "2")
    with sys_ctx(), db() as s:
        from erp.modules.pd.result_services import refresh_workorder

        refresh_workorder(s, s.get(PdWorkorder, w2["wo_seq"]))
    row = pms06(db)[-1]["payload"]["rows"][0]
    assert row["rate_raw"] == "1" and row["wo_done"] == 2 and row["act_to"] == "2027-01-06"


def test_pms06_not_sent_without_wbs(admin, db, env, mes_in):  # 7.12 계기: 작업지시에 WBS가 있을 때
    recv(mes_in, env["w1"], "WR202701050033", 1, good="10")
    assert pms06(db) == []


# ---------------------------------------------------------------- 화면: 수동 입력 (5.4.1절)

def test_manual_save_creates_result_and_updates_workorder(admin, db, env):  # 5.4.1 수동 입력, 7.5 작업공수, 4.5 번호·Lot
    w2 = env["w2"]
    save(admin, db, [new_row(w2, "8", "2", start_at="2027-01-05T08:00:00", end_at="2027-01-05T10:30:00", worker_cnt=2, is_proc_done=True)])
    q = query(admin, db)
    row = q["sheets"]["sheet1"]["rows"][0]
    assert row["source_nm"] == "ERP" and row["good_qty"] == "8" and row["bad_qty"] == "2" and row["prod_qty"] == "10"
    assert row["work_min"] == 150 and row["labor_hr"] == "5" and row["lot_no"] == f"{w2['wo_no']}-01"
    assert row["wo_cd"] == w2["wo_no"] and row["proc_cd"] == "P70" and row["in_status_nm"] == "입고대기" and len(row["result_no"]) == 12
    assert q["head"]["biz_unit_cd"] == "P1"
    wo = wo_obj(db, w2["wo_seq"])
    assert wo["good_qty_sum"] == Decimal(8) and wo["is_proc_done"] is True


def test_manual_needs_function_permission_and_env(admin, db, env, make_user, login_as):  # 5.4.1 수동 입력 권한, 8.2
    make_user("worker1", ["생산"])
    c = login_as("worker1")
    assert c.get(f"{RESULT}/def").json()["auth"]["can_rw"]
    save(c, db, [new_row(env["w1"])], status=403)
    assert result_of(db, "dummy") is None
    save(admin, db, [new_row(env["w1"], "1")])
    with sys_ctx(), db() as s:
        from erp.modules.sy.models import SyEnv

        s.scalars(select(SyEnv).where(SyEnv.env_key == "PD_RESULT_MANUAL")).one().env_value = "0"
    r = save(admin, db, [new_row(env["w1"], "1")], status=409)
    assert "수동입력" in r.json()["message"]


def test_mes_result_cannot_be_edited_or_deleted_here(admin, db, env, mes_in):  # 5.4.1 MES 실적은 이 화면에서 고치지 않는다
    recv(mes_in, env["w1"], "WR202701050041", 1, good="10")
    res = result_of(db, "WR202701050041")
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    assert row["source_nm"] == "MES"
    save(admin, db, [{**row, "_state": "U", "good_qty": "5"}], status=409)
    save(admin, db, [{**row, "_state": "D"}], status=409)
    assert result_of(db, "WR202701050041")["good_qty"] == Decimal(10) and res["result_seq"]


def test_manual_update_and_delete_recount_workorder(admin, db, env):  # 5.4.1, 7.5 작업지시 갱신, 7.8
    w1 = env["w1"]
    save(admin, db, [new_row(w1, "10", is_proc_done=True)])
    assert wo_obj(db, w1["wo_seq"])["status"] == code_of(db, "6012", "완료")
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    save(admin, db, [{**row, "_state": "U", "good_qty": "4"}])
    wo = wo_obj(db, w1["wo_seq"])
    assert wo["good_qty_sum"] == Decimal(4) and wo["status"] == code_of(db, "6012", "작성")  # 완료 되돌림
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    save(admin, db, [{**row, "_state": "D"}])
    assert query(admin, db)["sheets"]["sheet1"]["rows"] == []
    assert wo_obj(db, w1["wo_seq"])["good_qty_sum"] == 0 and wo_obj(db, w1["wo_seq"])["is_proc_done"] is False


def test_manual_delete_blocked_when_prod_in_exists(admin, db, env):  # 7.7 입고수량 한도 / 5.4.10 입고가 있는 실적
    save(admin, db, [new_row(env["w2"], "10")])
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    prod_in_rows(db, row["result_seq"], "10")
    r = save(admin, db, [{**row, "_state": "D"}], status=409)
    assert "생산입고" in r.json()["message"]
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    r = save(admin, db, [{**row, "_state": "U", "good_qty": "5"}], status=422)
    assert any(e["field"] == "good_qty" for e in r.json()["errors"])


def test_closed_month_blocks_manual_input(admin, db, env):  # 7.5 마감월 실적(수동 입력은 막는다)
    close_production(db)
    r = save(admin, db, [new_row(env["w1"])], status=422)
    assert "생산실적마감" in r.json()["errors"][0]["message"]
    open_production(db)
    save(admin, db, [new_row(env["w1"])])
    close_production(db)
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    save(admin, db, [{**row, "_state": "D"}], status=422)  # 고치기·지우기도 막는다


def test_stopped_workorder_is_rejected_for_manual_input(admin, db, env):  # 7.4 중단 중인 작업지시
    set_wo(db, env["w1"]["wo_seq"], is_stopped=True)
    r = save(admin, db, [new_row(env["w1"])], status=422)
    assert "중단" in r.json()["errors"][0]["message"]


def test_manual_value_checks(admin, db, env):  # 7.5 수량, 5.4.1 시간
    r = save(admin, db, [new_row(env["w1"], "-1")], status=422)
    assert r.json()["errors"][0]["field"] == "good_qty"
    r = save(admin, db, [new_row(env["w1"], "1", start_at="2027-01-05T10:00:00", end_at="2027-01-05T09:00:00")], status=422)
    assert r.json()["errors"][0]["field"] == "end_at"


def test_project_workorder_checks_project(admin, db, pjt_env):  # 7.1 프로젝트 권한·프로젝트마감(2차 아님: validate_project_ref)
    w1 = pjt_env["wos"][0]
    save(admin, db, [new_row(w1, "2", is_proc_done=True)])
    row = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    assert row["pjt_cd"] == pjt_env["pjt"].pjt_no and row["unit_nm"] and row["wbs_name"] == "시험 작업"
    assert len(pms06(db)) == 1  # 수동 입력도 IF-PMS-06을 쌓는다(7.12)


# ---------------------------------------------------------------- 작업자 탭

def test_labor_tab_sum_becomes_result_labor(admin, db, env):  # 5.4.1 작업자 탭, 7.5 작업공수
    save(admin, db, [new_row(env["w1"], "1", worker_cnt=1)])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    e0, e1 = emp_no(db, 0), emp_no(db, 1)
    with db() as s:
        from erp.modules.hr.models import HrEmp

        seqs = {e.emp_no: e.emp_seq for e in s.scalars(select(HrEmp).where(HrEmp.emp_no.in_([e0, e1])))}
    save(admin, db, [], labor=[{"_state": "A", "result_seq": res["result_seq"], "emp_seq": seqs[e0], "work_min": 120},
                               {"_state": "A", "result_seq": res["result_seq"], "emp_seq": seqs[e1], "work_min": 60, "labor_hr": "2"}])
    q = ok(admin.post(f"{RESULT}/query", json={"cond": {}, "key": {"result_seq": res["result_seq"]}, "from": "sheet1"}))
    assert q["head"] is None and {r["emp_no"] for r in q["sheets"]["labor"]["rows"]} == {e0, e1}
    assert result_of(db, res["result_no"])["labor_hr"] == Decimal(4)  # 2 + 2
    save(admin, db, [], labor=[{"_state": "D", "result_seq": res["result_seq"], "emp_seq": seqs[e1]}])
    assert result_of(db, res["result_no"])["labor_hr"] == Decimal(2)


def test_labor_of_new_result_needs_saved_result(admin, db, env):  # 5.4.1: 저장하지 않은 실적에는 작업자를 붙일 수 없다
    r = save(admin, db, [], labor=[{"_state": "A", "emp_seq": 1, "work_min": 10}], status=422)
    assert r.json()["errors"][0]["block"] == "labor"


def test_labor_of_mes_result_is_locked(admin, db, env, mes_in):  # 5.4.1 MES 실적
    recv(mes_in, env["w1"], "WR202701050051", 1, good="1")
    res = result_of(db, "WR202701050051")
    save(admin, db, [], labor=[{"_state": "A", "result_seq": res["result_seq"], "emp_seq": 1, "work_min": 10}], status=409)


# ---------------------------------------------------------------- 자재 탭: 표준품 (4.2절, 6.6절 PDMAT)

@pytest.fixture()
def std_env(admin, db, env):
    """표준품 작업지시(프로젝트 없음)와 소요자재(분자 2·분모 1·로스 5%)·현장창고 재고 100."""
    w1 = env["w1"]
    with sys_ctx(), db() as s:
        mat = lgh.new_item(s, "TMAT-STD", lot=False, stocked=True, valued=True)
        wh = s.scalars(select(DaWh).where(DaWh.biz_unit_seq == biz_unit(s).biz_unit_seq).order_by(DaWh.wh_cd)).first()
        wo = s.get(PdWorkorder, w1["wo_seq"])
        s.add(PdItemProcMat(item_seq=wo.item_seq, routing_seq=wo.routing_seq, step_no=wo.step_no, mat_item_seq=mat.item_seq,
                            unit_cd=mat.base_unit_seq, qty_numer=Decimal(2), qty_denom=Decimal(1), loss_rate=Decimal(5), out_wh_seq=wh.wh_seq))
        lgh.rec(s, mat, wh, 100)
        s.flush()
        ids = {"mat": mat.item_seq, "wh": wh.wh_seq, "wh_biz": wh.biz_unit_seq}
    save(admin, db, [new_row(w1, "10")])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    return {**env, **ids, "res": res}


def stock_qty(db, item_seq, wh_seq):
    with db() as s:
        rows = list(s.scalars(select(LgStock).where(LgStock.item_seq == item_seq, LgStock.wh_seq == wh_seq)))
        return sum((r.qty for r in rows), Decimal(0))


def test_calc_mat_input_cancel_delete_for_standard_item(admin, db, std_env):  # 5.4.1 소요자재조회·투입처리·투입취소·건별삭제, 4.2, 6.6 생산투입
    res, mat, wh = std_env["res"], std_env["mat"], std_env["wh"]
    out = act(admin, "calc_mat", [{"result_seq": res["result_seq"]}])
    rows = out["rows"]["mat"]
    assert len(rows) == 1 and rows[0]["req_qty"] == "21" and rows[0]["input_qty"] == "21" and rows[0]["field_wh_seq"] == wh  # 10 × 2 ÷ 1 × 1.05
    out2 = act(admin, "input_mat", [{**rows[0], "result_seq": res["result_seq"], "input_qty": "20"}])
    assert out2["result"]["done"] == 1, out2
    assert stock_qty(db, mat, wh) == Decimal(80)  # 현장창고에서 출고 수불
    m = inputs_of(db, res["result_seq"])[0]
    assert m["ledger_yn"] is True and m["out_kind"] == "PDMAT" and m["input_qty"] == Decimal(20)
    with db() as s:
        led = s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDMAT", LgStockLedger.src_seq == res["result_seq"])).one()
        assert led.io_dir == -1 and led.wo_seq == std_env["w1"]["wo_seq"]
    # 다시 소요자재조회하면 이미 있는 자재는 빠진다
    assert act(admin, "calc_mat", [{"result_seq": res["result_seq"]}])["rows"]["mat"] == []
    saved = query_mat(admin, res["result_seq"])[0]
    cancel = act(admin, "cancel_input", [saved])
    assert cancel["result"]["done"] == 1 and stock_qty(db, mat, wh) == Decimal(100)
    m = inputs_of(db, res["result_seq"])[0]
    assert m["ledger_yn"] is False and m["input_qty"] == 0
    assert act(admin, "cancel_input", [saved])["result"]["failed"]  # 투입처리하지 않은 행
    # 다시 투입처리한 뒤 지우면 수불도 취소된다
    act(admin, "input_mat", [{**saved, "input_qty": "5"}])
    assert stock_qty(db, mat, wh) == Decimal(95)
    assert act(admin, "delete_mat", [query_mat(admin, res["result_seq"])[0]])["result"]["done"] == 1
    assert inputs_of(db, res["result_seq"]) == [] and stock_qty(db, mat, wh) == Decimal(100)


def query_mat(c, result_seq):
    q = ok(c.post(f"{RESULT}/query", json={"cond": {}, "key": {"result_seq": result_seq}, "from": "sheet1"}))
    return q["sheets"]["mat"]["rows"]


def test_input_fails_per_row_without_stock(admin, db, std_env):  # 7.11 마이너스 재고 → 행마다 사유
    res = std_env["res"]
    row = act(admin, "calc_mat", [{"result_seq": res["result_seq"]}])["rows"]["mat"][0]
    out = act(admin, "input_mat", [{**row, "result_seq": res["result_seq"], "input_qty": "500"}])
    assert out["result"]["done"] == 0 and len(out["result"]["failed"]) == 1
    assert inputs_of(db, res["result_seq"]) == []  # 행 단위 savepoint로 되돌아간다


def test_mat_save_adds_row_without_ledger(admin, db, std_env):  # 5.4.1 자재 시트 저장은 수불을 일으키지 않는다(투입처리가 한다)
    res = std_env["res"]
    save(admin, db, [], mat=[{"_state": "A", "result_seq": res["result_seq"], "mat_item_seq": std_env["mat"], "unit_cd": unit_of(db, std_env["mat"]),
                              "input_qty": "3", "field_wh_seq": std_env["wh"]}])
    m = inputs_of(db, res["result_seq"])[0]
    assert m["ledger_yn"] is False and m["source"] == code_of(db, "6013", "ERP") and stock_qty(db, std_env["mat"], std_env["wh"]) == 100


def unit_of(db, item_seq):
    with db() as s:
        return s.get(DaItem, item_seq).base_unit_seq


# ---------------------------------------------------------------- 자재 탭: 프로젝트 작업지시 (4.2절)

def make_out_row(db, pjt, item_seq, qty, *, wo_seq=None, lot_seq=None, serl=1):
    """02 프로젝트자재출고(수량만) 한 줄을 직접 넣는다. 반환 (out_seq, serl)."""
    with sys_ctx(), db() as s:
        bu = biz_unit(s)
        head = PjMatOut(out_no=f"TOUT{wo_seq or 0}{item_seq}", out_date=date(2027, 1, 4), out_kind_cd=code("7011", "프로젝트출고", session=s),
                        biz_unit_seq=bu.biz_unit_seq)
        s.add(head)
        s.flush()
        it = s.get(DaItem, item_seq)
        wh = s.scalars(select(DaWh).where(DaWh.biz_unit_seq == bu.biz_unit_seq).order_by(DaWh.wh_cd)).first()
        s.add(PjMatOutRow(out_seq=head.out_seq, serl=serl, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], item_seq=item_seq, wh_seq=wh.wh_seq,
                          qty=Decimal(qty), base_qty=Decimal(qty), base_unit_seq=it.base_unit_seq, qty_unit_seq=it.base_unit_seq,
                          lot_seq=lot_seq, wo_seq=wo_seq, is_valued=False))
        return head.out_seq, serl


def test_get_out_imports_project_issue_rows_without_ledger(admin, db, pjt_env):  # 4.2·5.4.1 출고자재가져오기: 수불은 다시 일으키지 않는다
    pjt, w1 = pjt_env["pjt"], pjt_env["wos"][0]
    with sys_ctx(), db() as s:
        mat = lgh.new_item(s, "TMAT-PJ", lot=False, stocked=True, valued=True).item_seq
        other = lgh.new_item(s, "TMAT-PJ2", lot=False, stocked=True, valued=True).item_seq
    mine = make_out_row(db, pjt, mat, "6", wo_seq=w1["wo_seq"])       # 이 작업지시 앞으로 출고
    shared = make_out_row(db, pjt, other, "3", wo_seq=None)           # 작업지시 없이 같은 프로젝트·호기 앞으로
    make_out_row(db, pjt, other, "9", wo_seq=pjt_env["wos"][1]["wo_seq"], serl=2)  # 다른 작업지시 앞으로 → 빠진다
    save(admin, db, [new_row(w1, "2")])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    out = act(admin, "get_out", [{"result_seq": res["result_seq"]}])
    rows = out["rows"]["mat"]
    assert sorted((r["out_seq"], r["out_serl"]) for r in rows) == sorted([mine, shared])
    assert all(r["out_kind"] == "PJOUT" for r in rows)
    with db() as s:
        before = s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDMAT")).all()
    save(admin, db, [], mat=[{"_state": "A", "result_seq": res["result_seq"], **{k: r[k] for k in (
        "mat_item_seq", "unit_cd", "req_qty", "input_qty", "field_wh_seq", "out_seq", "out_serl") if r.get(k) is not None}} for r in rows])
    ms = inputs_of(db, res["result_seq"])
    assert len(ms) == 2 and all(m["out_kind"] == "PJOUT" and m["ledger_yn"] is False for m in ms)
    with db() as s:
        assert s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDMAT")).all() == before  # 원장 변화 없음
    assert act(admin, "get_out", [{"result_seq": res["result_seq"]}])["rows"]["mat"] == []  # 이어진 것은 다시 안 나온다
    # 프로젝트 작업지시의 투입처리는 수불이 없다
    done = act(admin, "input_mat", [query_mat(admin, res["result_seq"])[0]])
    assert done["result"]["done"] == 0 and "수불" in done["result"]["failed"][0]


def test_project_mat_row_needs_out_link(admin, db, pjt_env):  # 4.2 프로젝트 작업지시의 자재 행은 출고자재가져오기로만
    w1 = pjt_env["wos"][0]
    save(admin, db, [new_row(w1, "2")])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    with db() as s:
        it = s.scalars(select(DaItem)).first()
    r = save(admin, db, [], mat=[{"_state": "A", "result_seq": res["result_seq"], "mat_item_seq": it.item_seq, "unit_cd": it.base_unit_seq,
                                  "input_qty": "1", "field_wh_seq": 1}], status=422)
    assert "출고자재가져오기" in r.json()["errors"][0]["message"]


def test_project_mat_row_must_match_real_out_row(admin, db, pjt_env):  # 4.2·5.4.1 프로젝트 작업지시 자재는 그 작업지시의 출고 행에서만, 품목·Lot은 출고 행 값, 수량은 출고수량 이하
    pjt, w1, w2 = pjt_env["pjt"], pjt_env["wos"][0], pjt_env["wos"][1]
    with sys_ctx(), db() as s:
        mat = lgh.new_item(s, "TMAT-PX", lot=False, stocked=True, valued=True).item_seq
        other = lgh.new_item(s, "TMAT-PX2", lot=False, stocked=True, valued=True).item_seq
    mine = make_out_row(db, pjt, mat, "6", wo_seq=w1["wo_seq"])
    theirs = make_out_row(db, pjt, other, "4", wo_seq=w2["wo_seq"], serl=2)  # 다른 작업지시 앞으로 나간 출고
    save(admin, db, [new_row(w1, "2")])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    base = {"_state": "A", "result_seq": res["result_seq"], "mat_item_seq": mat, "unit_cd": unit_of(db, mat), "input_qty": "1", "field_wh_seq": 1}
    for out_seq, out_serl in ((99999, 1), (mine[0], 99), theirs):  # 없는 출고, 없는 행, 남의 작업지시 출고
        save(admin, db, [], mat=[{**base, "out_seq": out_seq, "out_serl": out_serl}], status=422)
    assert inputs_of(db, res["result_seq"]) == []
    # 수량이 출고수량을 넘으면 거절
    save(admin, db, [], mat=[{**base, "out_seq": mine[0], "out_serl": mine[1], "input_qty": "7"}], status=422)
    # 이어진 출고 행의 품목으로 저장된다(요청이 다른 품목을 주어도)
    save(admin, db, [], mat=[{**base, "mat_item_seq": other, "out_seq": mine[0], "out_serl": mine[1], "input_qty": "5"}])
    m = inputs_of(db, res["result_seq"])[0]
    assert (m["mat_item_seq"], m["out_seq"], m["out_serl"], m["input_qty"]) == (mat, mine[0], mine[1], Decimal(5))
    # 수정에서도 품목을 바꾸지 못하고 수량은 출고수량 이하
    row = {**base, "_state": "U", "serl": m["serl"], "mat_item_seq": other, "input_qty": "6"}
    save(admin, db, [], mat=[row])
    assert inputs_of(db, res["result_seq"])[0]["mat_item_seq"] == mat
    save(admin, db, [], mat=[{**row, "input_qty": "9"}], status=422)


def test_calc_mat_refuses_project_workorder(admin, db, pjt_env):  # 4.2 프로젝트 품목은 소요자재조회를 쓰지 않는다
    save(admin, db, [new_row(pjt_env["wos"][0], "2")])
    res = query(admin, db)["sheets"]["sheet1"]["rows"][0]
    r = admin.post(f"{RESULT}/actions/calc_mat", json={"rows": [{"result_seq": res["result_seq"]}]})
    assert r.status_code == 409


def test_workorder_list_jump_opens_this_screen(admin, db, env):  # 4 NEEDS 2: 작업지시조회 [작업실적] Jump의 init을 받는다
    w1 = env["w1"]
    j = ok(admin.post("/api/v1/pd/FrmWPDWorkOrderList/jump/to_result", json={"rows": [{"wo_seq": w1["wo_seq"]}]}))
    assert j["program_id"] == "FrmWPDWorkResult"
    init = j["init"]
    assert set(init["head"]) >= {"biz_unit_seq", "prod_dept_seq", "work_date", "wc_seq"}
    row = init["sheets"]["sheet1"][0]
    assert row["wo_cd"] == w1["wo_no"] and row["item_nm"] and row["proc_cd"] == "P50" and row["wo_qty"] == "10"
    # 그 init으로 그대로 저장할 수 있다
    save(admin, db, [{**{k: row[k] for k in ("_state", "wo_seq", "wc_seq")}, "good_qty": "10"}],
         head={"biz_unit_seq": init["head"]["biz_unit_seq"], "work_date": D, "prod_dept_seq": init["head"]["prod_dept_seq"]})
    assert query(admin, db)["sheets"]["sheet1"]["rows"][0]["wo_cd"] == w1["wo_no"]


def test_wo_codehelp_returns_fill_values(admin, db, env):  # 5.4.1 작업지시번호 코드도움
    r = ok(admin.get("/api/v1/sy/codehelp/pd_wo", params={"q": env["w1"]["wo_no"], "program_id": "FrmWPDWorkResult"}))
    row = r["rows"][0]
    assert row["pd_wo_seq"] == env["w1"]["wo_seq"] and row["pd_wo_cd"] == env["w1"]["wo_no"] and row["proc_cd"] == "P50" and row["wo_qty"] == "10"


def test_mes_cannot_overwrite_erp_result_or_change_workorder(admin, db, env, mes_in):  # 7.5 수신 키: 번호는 하나의 원천만 쓴다
    save(admin, db, [new_row(env["w1"], "1")])
    no = query(admin, db)["sheets"]["sheet1"]["rows"][0]["result_no"]
    r = mes_in(RESULT_PATH, result_body(env["w1"]["wo_no"], no, 1, good="1"))
    assert r.status_code == 409 and r.json()["code"] == "result_no_conflict"
    recv(mes_in, env["w1"], "WR202701050061", 1, good="1")
    r = mes_in(RESULT_PATH, result_body(env["w2"]["wo_no"], "WR202701050061", 2, good="1"))
    assert r.status_code == 422 and r.json()["code"] == "key_changed"
    r = mes_in(RESULT_PATH, result_body(env["w1"]["wo_no"], "WR202701050062", 1, good="1", proc_cd="P70"))  # 공정이 작업지시와 다르다
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    r = mes_in(RESULT_PATH, result_body(env["w1"]["wo_no"], "WR202701050063", 1, good="1", close_kind="이상"))
    assert r.status_code == 422


def test_correction_moving_into_closed_month_is_held(admin, db, env, mes_in):  # 7.5 마감월 실적: 작업일을 고쳐 다시 보내면 새 작업일의 달도 본다
    recv(mes_in, env["w1"], "WR202701050064", 1, good="1")
    close_production(db, "202702")
    body = recv(mes_in, env["w1"], "WR202701050064", 2, good="1", work_date="2027-02-03")
    assert body["held"] == 1 and result_of(db, "WR202701050064")["work_date"] == date(2027, 1, 5)
    open_production(db, "202702")


def test_cancel_before_result_is_remembered(admin, db, env, mes_in):  # 6절 순서: 실적이 없던 취소(순번 3)도 순번을 남겨 늦게 온 작은 순번의 원본 실적이 살아나지 않는다
    w1 = env["w1"]
    assert recv(mes_in, w1, "WR202701050501", 3, good="10", is_canceled=True)["skipped"] == 1
    late = recv(mes_in, w1, "WR202701050501", 2, good="10")
    assert late["skipped"] == 1 and late["processed"] == 0  # 200으로 받되 반영하지 않는다
    assert result_of(db, "WR202701050501") is None
    assert wo_obj(db, w1["wo_seq"])["good_qty_sum"] == 0
    assert recv(mes_in, w1, "WR202701050501", 3, good="10")["skipped"] == 1  # 같은 순번도 무시
    assert recv(mes_in, w1, "WR202701050501", 4, good="10")["processed"] == 1  # 더 큰 순번은 받는다
    assert result_of(db, "WR202701050501")["is_canceled"] is False


def test_new_row_workcenter_is_validated(admin, db, env):  # 새 행의 워크센터는 있고 사용 중이며 작업지시의 사업단위 것이어야 한다(수정도 같다)
    w1 = env["w1"]
    with sys_ctx(), db() as s:
        base = s.get(PdWorkcenter, w1["wc_seq"])
        mk = lambda cd, **kw: PdWorkcenter(wc_cd=cd, wc_name=cd, wc_kind=base.wc_kind, prod_dept_seq=base.prod_dept_seq,
                                           **{"biz_unit_seq": base.biz_unit_seq, "use_yn": True, **kw})
        other, off, good_wc = mk("TWCX1", biz_unit_seq=999999), mk("TWCX2", use_yn=False), mk("TWCX3")
        s.add_all([other, off, good_wc])
        s.flush()
        ids = (other.wc_seq, off.wc_seq, good_wc.wc_seq)
    for bad_wc in (99999999, ids[0], ids[1]):
        save(admin, db, [new_row(w1, wc_seq=bad_wc)], status=422)
    with db() as s:
        assert s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == w1["wo_seq"])).first() is None
    save(admin, db, [new_row(w1, wc_seq=ids[2])])
    with db() as s:
        res = s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == w1["wo_seq"])).one()
        assert res.wc_seq == ids[2]
        seq, upd = res.result_seq, res.updated_at
    r = save(admin, db, [{"_state": "U", "result_seq": seq, "updated_at": upd.isoformat() if upd else None, "wc_seq": ids[1], "good_qty": "10",
                          "bad_qty": "0"}], status=422)
