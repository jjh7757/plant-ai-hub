"""생산입고입력 (ERP 04 5.4.10절, 7.5·7.7·7.8절) + `pd.services.create_prod_in`(자동입고·최종검사 합격 입고와 같은 코드).

품질 처리(`qc.services.open_ncr_blockers`)는 다른 에이전트가 만드는 중이라 시험에서는 `monkeypatch`로 바꾼다(`blockers` 픽스처). 본문이 생기면 맨 아래 시험이
실제 처리로 한 번 더 본다.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid

from erp.modules.ac.models import AcBizClose
from erp.modules.da.models import DaBizUnit, DaItem
from erp.modules.ifm.models import IfOutbox
from erp.modules.lg.models import LgLot, LgStock, LgStockLedger
from erp.modules.pd import services as pd_services
from erp.modules.pd.models import PdProdIn, PdProdInRow, PdWorkorder, PdWorkResult
from erp.modules.qc import services as qc_services
from erp.modules.qc.models import QcFinalInsp, QcInspReq
from tests.lg import ledgerhelp as lgh
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    PROD_IN, add_wbs, biz_unit, default_wh, make_plan, make_producible_item, make_workorders, mes02, mes_in, ok, pms06, prod_in_docs,
    recv_result, result_of, set_site, sys_ctx, wo_obj,
)  # noqa: F401

D = "2027-01-05"


def code_of(db, major, name):
    with db() as s:
        return code(major, name, session=s)


@pytest.fixture()
def env(admin, db):
    item = make_producible_item(db, "TPI-001")
    wh = default_wh(db)
    set_site(db, item, in_wh_seq=wh)
    wos = make_workorders(admin, db, make_plan(admin, db, item, "10"))  # 순서 10(P50), 20(P70, 최종)
    return {"item": item, "wh": wh, "w1": wos[0], "w2": wos[1]}


@pytest.fixture()
def blockers(monkeypatch):
    """`qc.services.open_ncr_blockers`를 바꾼다(아직 본문이 없다). `calls`에 부른 작업지시, `state`로 차단 여부를 정한다."""
    state = {"blocked": False, "reasons": [], "cnt": 0, "calls": []}

    def fake(s, *, wo_seq):
        state["calls"].append(wo_seq)
        return qc_services.ProdInBlockers(blocked=state["blocked"], reasons=list(state["reasons"]), open_ncr_cnt=state["cnt"])

    monkeypatch.setattr(qc_services, "open_ncr_blockers", fake)
    return state


def save(c, db, rows, *, head=None, status=200, fill=True):
    """새 줄에 창고·실적부서(화면에서는 코드도움이 채우는 필수 칸)를 채워 저장한다."""
    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    if fill:
        rows = [{"wh_seq": default_wh(db), "result_dept_seq": _who(db)["in_dept_seq"], **r} if r.get("_state") == "A" else r for r in rows]
    body = {"head": head if head is not None else {"biz_unit_seq": bu, "in_date": D, "in_dept_seq": None, "in_emp_seq": None, **_who(db)},
            "sheets": {"items": rows}}
    r = c.post(f"{PROD_IN}/save", json=body)
    assert r.status_code == status, r.text
    return r


def _who(db):
    from erp.modules.da.models import DaDept
    from erp.modules.hr.models import HrEmp

    with db() as s:
        return {"in_dept_seq": s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first().dept_seq,
                "in_emp_seq": s.scalars(select(HrEmp).order_by(HrEmp.emp_seq)).first().emp_seq}


def open_doc(c, prod_in_seq):
    return ok(c.post(f"{PROD_IN}/query", json={"cond": {}, "key": {"prod_in_seq": prod_in_seq}}))


def row_of(result_seq, qty="10", **kw):
    return {"_state": "A", "result_seq": result_seq, "in_qty": qty, **kw}


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


def stock_of(db, item, wh, pjt=0, unit=0):
    with db() as s:
        return sum((r.qty for r in s.scalars(select(LgStock).where(LgStock.item_seq == item, LgStock.wh_seq == wh, LgStock.pjt_seq == pjt,
                                                                  LgStock.unit_seq == unit))), Decimal(0))


def ledger_rows(db, prod_in_seq):
    with db() as s:
        return list(s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PDIN", LgStockLedger.src_seq == prod_in_seq)))


# ---------------------------------------------------------------- 정의

def test_definition_matches_design(admin):  # 5.4.10 버튼·머리·시트 열
    d = admin.get(f"{PROD_IN}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert labels(d["head"]["fields"]) == ["사업단위", "입고일", "생산입고번호", "입고부서", "입고담당자", "특이사항", "최종작업일시"]
    assert labels(d["sheets"][0]["columns"]) == [
        "작업지시번호", "실적번호", "품명", "품번", "규격", "단위", "입고수량", "창고", "실적부서", "LotNo", "검사구분", "유효일자", "프로젝트", "프로젝트번호",
        "호기품명", "호기품번", "WBS", "비고"]


# ---------------------------------------------------------------- create_prod_in (자동입고와 최종검사 합격 입고가 쓰는 처리)

def test_create_prod_in_writes_doc_ledger_lot_and_updates_result(admin, db, env, mes_in):  # 5.4.10 규칙, 6.6 Lot·원장, 7.5, 7.8
    recv_result(mes_in, env["w2"], "WR202701050001", good="10", lot_no="LOT-PI1")
    res = result_of(db, "WR202701050001")
    assert res["in_status"] == code_of(db, "6015", "입고대기")
    with sys_ctx(), db() as s:
        seq, serl = pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(10), in_date=date(2027, 1, 5), is_auto=True)
    assert serl == 1
    docs = prod_in_docs(db, res["result_seq"])
    assert len(docs) == 1 and docs[0]["prod_in_seq"] == seq and docs[0]["in_qty"] == Decimal(10) and docs[0]["wh_seq"] == env["wh"]
    assert docs[0]["head"]["is_auto"] is True and docs[0]["head"]["in_emp_seq"] is None and len(docs[0]["head"]["prod_in_no"]) == 12
    assert docs[0]["insp_status"] == code_of(db, "6030", "무검사") and docs[0]["wo_seq"] == env["w2"]["wo_seq"]
    led = ledger_rows(db, seq)
    assert len(led) == 1 and led[0].io_dir == 1 and led[0].qty == Decimal(10) and led[0].unit_price is None and led[0].amount is None
    assert led[0].wo_seq == env["w2"]["wo_seq"] and led[0].wh_seq == env["wh"]
    with db() as s:
        it = s.get(DaItem, env["item"])
        if it.is_lot:
            assert s.get(LgLot, led[0].lot_seq).lot_no == "LOT-PI1" and docs[0]["lot_seq"] == led[0].lot_seq
        else:
            assert led[0].lot_seq is None
    r2 = result_of(db, "WR202701050001")
    assert r2["in_qty"] == Decimal(10) and r2["in_status"] == code_of(db, "6015", "입고완료")
    # 7.8: 최종 공정 작업지시는 생산입고 누계가 지시수량에 닿으면 완료 + IF-MES-02(완료)
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "완료")
    assert mes02(db, env["w2"]["wo_no"])[-1]["payload"]["status"] == "완료"


def test_partial_input_keeps_waiting_and_limit_is_good_qty(admin, db, env, mes_in):  # 7.7 입고수량 한도(실적별 누계 ≤ 양품수량), 7.8
    recv_result(mes_in, env["w2"], "WR202701050002", good="8")
    res = result_of(db, "WR202701050002")
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(5), in_date=date(2027, 1, 5), is_auto=False)
    r = result_of(db, "WR202701050002")
    assert r["in_qty"] == Decimal(5) and r["in_status"] == code_of(db, "6015", "입고대기")
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "작성")
    with sys_ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(4), in_date=date(2027, 1, 5))  # 5 + 4 > 8
        assert "입고 가능 수량(3)" in str(e.value)
        pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(3), in_date=date(2027, 1, 5))
    assert result_of(db, "WR202701050002")["in_status"] == code_of(db, "6015", "입고완료")
    assert len(prod_in_docs(db, res["result_seq"])) == 2


def test_create_prod_in_refuses_rework_non_last_and_no_warehouse(admin, db, env, mes_in):  # 7.5 최종 공정 실적(재작업 아님), 5.4.10 창고
    recv_result(mes_in, env["w1"], "WR202701050003", good="10")  # 첫 공정: 입고 대상이 아니다
    with sys_ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            pd_services.create_prod_in(s, result_seq=result_of(db, "WR202701050003")["result_seq"], in_qty=Decimal(1))
        assert "최종 공정이 아닌" in str(e.value)
    recv_result(mes_in, env["w2"], "WR202701050004", good="10")
    res = result_of(db, "WR202701050004")
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, env["w2"]["wo_seq"]).work_kind = code("6011", "재작업", session=s)
    with sys_ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(1))
        assert "재작업" in str(e.value)
        s.get(PdWorkorder, env["w2"]["wo_seq"]).work_kind = code("6011", "생산계획", session=s)
    set_site(db, env["item"], in_wh_seq=None)
    with sys_ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(1))
        assert "창고" in str(e.value)
        pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(1), wh_seq=env["wh"])  # 창고를 주면 된다


def test_failed_create_leaves_nothing_behind(admin, db, env, mes_in):  # 7.5 자동입고: 못 하면 반쯤 쓴 머리·명세가 남지 않는다(savepoint)
    recv_result(mes_in, env["w2"], "WR202701050005", good="10")
    res = result_of(db, "WR202701050005")
    with sys_ctx(), db() as s:
        with pytest.raises(Invalid):
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(11))
        assert s.scalars(select(PdProdInRow).where(PdProdInRow.result_seq == res["result_seq"])).first() is None
        n_heads = len(list(s.scalars(select(PdProdIn))))
    with db() as s:
        assert len(list(s.scalars(select(PdProdIn)))) == n_heads


# ---------------------------------------------------------------- 7.7 차단 조건

def test_open_ncr_blocks_project_workorder_but_not_standard(admin, db, mes_in, blockers):  # 7.7 프로젝트 품목만 본다
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TPI-PJ1")
    wh = default_wh(db)
    set_site(db, item, in_wh_seq=wh)
    wbs = add_wbs(db, pjt.pjt_seq)
    pw = make_workorders(admin, db, make_plan(admin, db, item, "4", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs))
    recv_result(mes_in, pw[1], "WR202701050011", good="4")
    res = result_of(db, "WR202701050011")
    blockers.update(blocked=True, reasons=["미결 부적합 NCR-T1이 있습니다."], cnt=1)
    with sys_ctx(), db() as s:
        with pytest.raises(Conflict) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(4), in_date=date(2027, 1, 5))
        assert "미결 부적합 NCR-T1" in str(e.value)
    assert blockers["calls"] == [pw[1]["wo_seq"]] and prod_in_docs(db, res["result_seq"]) == []
    blockers.update(blocked=False, reasons=[], cnt=0)
    with sys_ctx(), db() as s:
        seq, _ = pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(4), in_date=date(2027, 1, 5))
    # 프로젝트 행은 프로젝트·호기 축의 수량 수불이다(6.6·7.11절)
    led = ledger_rows(db, seq)[0]
    assert led.pjt_seq == pjt.pjt_seq and led.unit_seq == pjt.unit_seqs[0] and led.wbs_key == wbs and led.unit_price is None
    assert stock_of(db, item, wh, pjt.pjt_seq, pjt.unit_seqs[0]) == Decimal(4)
    # 표준품은 차단 조건을 보지 않는다(처리를 부르지도 않는다)
    blockers["calls"].clear()
    blockers.update(blocked=True, reasons=["x"])
    recv_result(mes_in, _std_w2(admin, db), "WR202701050012", good="10")
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=result_of(db, "WR202701050012")["result_seq"], in_qty=Decimal(10), in_date=date(2027, 1, 5))
    assert blockers["calls"] == []


def _std_w2(admin, db):
    item = make_producible_item(db, "TPI-STD")
    set_site(db, item, in_wh_seq=default_wh(db))
    return make_workorders(admin, db, make_plan(admin, db, item, "10"))[1]


def test_save_is_blocked_with_reasons(admin, db, mes_in, blockers):  # 7.7 화면 저장도 같은 차단
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TPI-PJ2")
    set_site(db, item, in_wh_seq=default_wh(db))
    pw = make_workorders(admin, db, make_plan(admin, db, item, "4", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    recv_result(mes_in, pw[1], "WR202701050013", good="4")
    res = result_of(db, "WR202701050013")
    blockers.update(blocked=True, reasons=["공정 P70의 공정검사 최종 판정이 합격이 아닙니다(미완료)."], cnt=0)
    r = save(admin, db, [row_of(res["result_seq"], "4")], status=409)
    assert "공정검사 최종 판정" in r.json()["message"]
    assert prod_in_docs(db, res["result_seq"]) == []


# ---------------------------------------------------------------- 7.7 최종검사 합격수량

def test_final_inspection_item_needs_pass_qty(admin, db, env, mes_in):  # 7.7 입고수량 한도(검사품은 합격수량), 6.4 검사구분
    set_site(db, env["item"], is_final_insp=True)
    recv_result(mes_in, env["w2"], "WR202701050021", good="10")
    res = result_of(db, "WR202701050021")
    with sys_ctx(), db() as s:
        with pytest.raises(Conflict) as e:  # 합격수량이 없으면 미검사 → 입고할 수 없다
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(1), in_date=date(2027, 1, 5))
        assert "최종검사에 합격한 수량이 없어" in str(e.value)
        req = s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PDRES", QcInspReq.src_seq == res["result_seq"])).one()
        s.add(QcFinalInsp(insp_seq=9001, serl=1, insp_no="TFI-1", insp_date=date(2027, 1, 5), insp_req_seq=req.insp_req_seq,
                          result_seq=res["result_seq"], wo_seq=env["w2"]["wo_seq"], item_seq=env["item"], insp_qty=Decimal(10),
                          pass_qty=Decimal(6), fail_qty=Decimal(4), judge=code("6034", "합격", session=s), biz_unit_seq=req.biz_unit_seq))
        s.flush()
        with pytest.raises(Invalid) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(7), in_date=date(2027, 1, 5))  # 합격수량 6을 넘는다
        assert "최종검사 합격수량" in str(e.value)
        seq, serl = pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(6), in_date=date(2027, 1, 5), is_auto=False,
                                               final_insp_seq=9001)
        row = s.get(PdProdInRow, (seq, serl))
        assert row.insp_status == code("6030", "합격", session=s) and row.final_insp_seq == 9001
    # 불합격 4는 양품이 아니라 입고되지 않는다: 입고상태는 입고대기로 남는다(양품 10 > 입고 6)
    assert result_of(db, "WR202701050021")["in_status"] == code_of(db, "6015", "입고대기")


# ---------------------------------------------------------------- 마감 (7.5 생산실적마감, 7.10 수불마감)

def _close_production(db, yyyymm="202701", closed=True):
    with sys_ctx(), db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.merge(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm=yyyymm, biz_kind="PRODUCTION", is_closed=closed))


def test_production_closed_month_blocks_create_save_and_delete(admin, db, env, mes_in):  # 7.5 마감월 실적(생산실적마감)
    recv_result(mes_in, env["w2"], "WR202701050031", good="10")
    res = result_of(db, "WR202701050031")
    _close_production(db)
    with sys_ctx(), db() as s:
        with pytest.raises(Conflict) as e:
            pd_services.create_prod_in(s, result_seq=res["result_seq"], in_qty=Decimal(10), in_date=date(2027, 1, 5))
        assert "생산실적마감" in str(e.value) or "마감" in str(e.value)
    save(admin, db, [row_of(res["result_seq"])], status=409)
    _close_production(db, closed=False)
    seq = save(admin, db, [row_of(res["result_seq"])]).json()["key"]["prod_in_seq"]
    _close_production(db)
    assert admin.post(f"{PROD_IN}/delete", json={"key": {"prod_in_seq": seq}}).status_code == 409
    assert len(prod_in_docs(db, res["result_seq"])) == 1


def test_ledger_closed_month_blocks(admin, db, env, mes_in):  # 7.10 수불마감: 새로 쓰는 것도 지우는 것도 막는다
    from erp.modules.lg.services import close_ledger

    recv_result(mes_in, env["w2"], "WR202701050032", good="10")
    res = result_of(db, "WR202701050032")
    with sys_ctx(), db() as s:
        bu = biz_unit(s).biz_unit_seq
        for kind in ("자재", "제상품"):
            close_ledger(s, biz_unit_seq=bu, ym="202701", close_kind=kind)
    r = save(admin, db, [row_of(res["result_seq"])], status=409)
    assert "마감" in r.json()["message"]
    assert prod_in_docs(db, res["result_seq"]) == []


# ---------------------------------------------------------------- 화면: 저장·조회·삭제

def test_jump_init_saves_as_is_and_query_shows_it(admin, db, env, mes_in):  # 5.4.9 Jump → 5.4.10 저장·조회, 5.4.10 규칙(원장 생산입고)
    recv_result(mes_in, env["w2"], "WR202701050041", good="10", lot_no="LOT-J1")
    res = result_of(db, "WR202701050041")
    wait = ok(admin.post("/api/v1/pd/FrmWPDProdInWait/query", json={"cond": {}}))["sheets"]["list"]["rows"]
    row = next(r for r in wait if r["result_seq"] == res["result_seq"])
    j = ok(admin.post("/api/v1/pd/FrmWPDProdInWait/jump/to_prod_in", json={"rows": [row]}))
    assert j["program_id"] == "FrmWPDProdIn"
    head, items = j["init"]["head"], j["init"]["sheets"]["items"]
    assert set(head) >= {"biz_unit_seq", "in_date", "in_dept_seq", "in_emp_seq"} and len(items) == 1
    it = items[0]
    assert it["result_cd"] == "WR202701050041" and it["in_qty"] == "10" and it["wh_seq"] == env["wh"] and it["insp_status_nm"] == "무검사"
    # 그 init으로 그대로 저장한다
    seq = save(admin, db, [{"_state": "A", "result_seq": it["result_seq"], "in_qty": it["in_qty"], "wh_seq": it["wh_seq"],
                            "result_dept_seq": it["result_dept_seq"]}],
               head={"biz_unit_seq": head["biz_unit_seq"], "in_date": D, **_who(db)}  # admin 계정은 사원이 없어 부서·담당자는 사람이 고른다
               ).json()["key"]["prod_in_seq"]
    q = open_doc(admin, seq)
    assert q["head"]["biz_unit_cd"] == "P1" and q["head"]["in_emp_nm"] and len(q["head"]["prod_in_no"]) == 12 and q["head"]["updated_at"]
    r0 = q["sheets"]["items"]["rows"][0]
    assert r0["wo_cd"] == env["w2"]["wo_no"] and r0["result_cd"] == "WR202701050041" and r0["item_no"] == "TPI-001" and r0["base_unit_nm"]
    assert r0["in_qty"] == "10" and r0["insp_status_nm"] == "무검사" and r0["wh_cd"] and r0["result_dept_cd"]
    # 입고한 실적은 입고대기에서 빠진다
    wait2 = ok(admin.post("/api/v1/pd/FrmWPDProdInWait/query", json={"cond": {}}))["sheets"]["list"]["rows"]
    assert res["result_seq"] not in {r["result_seq"] for r in wait2}
    # 번호 규칙: 형식과 증가
    seq2 = save(admin, db, [row_of(_new_result(mes_in, db, env, "WR202701050042"), "2")]).json()["key"]["prod_in_seq"]
    n1, n2 = open_doc(admin, seq)["head"]["prod_in_no"], open_doc(admin, seq2)["head"]["prod_in_no"]
    assert n2 > n1


def _new_result(mes_in, db, env, no, good="10"):
    recv_result(mes_in, env["w2"], no, good=good)
    return result_of(db, no)["result_seq"]


def test_update_quantity_rewrites_ledger_and_delete_row_cancels(admin, db, env, mes_in):  # 5.4.10 수정, 7.7 한도, 6.6 원장 취소, 7.8 완료 되돌림
    rseq = _new_result(mes_in, db, env, "WR202701050051")
    seq = save(admin, db, [row_of(rseq, "10")]).json()["key"]["prod_in_seq"]
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "완료")
    assert ledger_rows(db, seq)[0].qty == Decimal(10)
    doc = open_doc(admin, seq)
    r0 = doc["sheets"]["items"]["rows"][0]
    # 수량 줄이기: 원장을 같은 키로 고쳐 쓰고 완료가 되돌아간다
    save(admin, db, [{**r0, "_state": "U", "in_qty": "6"}], head={**doc["head"], "_state": "U"})
    led = ledger_rows(db, seq)
    assert len(led) == 1 and led[0].qty == Decimal(6)
    r = result_of(db, "WR202701050051")
    assert r["in_qty"] == Decimal(6) and r["in_status"] == code_of(db, "6015", "입고대기")
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "작성")
    assert [m["payload"]["status"] for m in mes02(db, env["w2"]["wo_no"])][-2:] == ["완료", "작성"]
    # 한도를 넘기는 수정은 422
    doc = open_doc(admin, seq)
    r0 = doc["sheets"]["items"]["rows"][0]
    bad = save(admin, db, [{**r0, "_state": "U", "in_qty": "11"}], head={**doc["head"], "_state": "U"}, status=422)
    assert "입고 가능 수량" in bad.json()["message"]
    # 같은 저장에서 줄을 더하면 한도 안에서만(6 + 4 = 10)
    doc = open_doc(admin, seq)
    save(admin, db, [row_of(rseq, "4")], head={**doc["head"], "_state": "U"})
    assert result_of(db, "WR202701050051")["in_qty"] == Decimal(10) and len(prod_in_docs(db, rseq)) == 2
    # 줄 하나 지우기(행삭제)
    doc = open_doc(admin, seq)
    rows = doc["sheets"]["items"]["rows"]
    save(admin, db, [{**rows[1], "_state": "D"}], head={**doc["head"], "_state": "U"})
    assert [r["in_qty"] for r in prod_in_docs(db, rseq)] == [Decimal(6)] and ledger_rows(db, seq)[0].qty == Decimal(6)
    # 줄을 모두 지우려면 [삭제]
    doc = open_doc(admin, seq)
    save(admin, db, [{**doc["sheets"]["items"]["rows"][0], "_state": "D"}], head={**doc["head"], "_state": "U"}, status=422)


def test_delete_doc_reverts_stock_result_and_blocks_when_issued(admin, db, env, mes_in):  # 5.4.10 삭제(마감 전이고 아직 출고되지 않았으면), 6.6, 7.8
    from erp.modules.da.models import DaWh
    from erp.modules.lg.services import cancel_ledger

    rseq = _new_result(mes_in, db, env, "WR202701050061")
    seq = save(admin, db, [row_of(rseq, "10")]).json()["key"]["prod_in_seq"]
    assert stock_of(db, env["item"], env["wh"]) == Decimal(10) or not _is_stocked(db, env["item"])
    if _is_stocked(db, env["item"]):  # 이미 출고돼 재고가 모자라면 막는다
        with sys_ctx(), db() as s:
            lgh.rec(s, s.get(DaItem, env["item"]), s.get(DaWh, env["wh"]), 10, kind="기타출고", src=("LGETC", 9001, 1), d=date(2027, 1, 6))
        assert admin.post(f"{PROD_IN}/delete", json={"key": {"prod_in_seq": seq}}).status_code == 409
        assert len(prod_in_docs(db, rseq)) == 1 and result_of(db, "WR202701050061")["in_qty"] == Decimal(10)
        with sys_ctx(), db() as s:  # 출고를 되돌린다
            cancel_ledger(s, src_kind="LGETC", src_seq=9001, src_serl=1)
    ok(admin.post(f"{PROD_IN}/delete", json={"key": {"prod_in_seq": seq}}))
    assert prod_in_docs(db, rseq) == [] and ledger_rows(db, seq) == []
    r = result_of(db, "WR202701050061")
    assert r["in_qty"] == 0 and r["in_status"] == code_of(db, "6015", "입고대기")
    assert wo_obj(db, env["w2"]["wo_seq"])["status"] == code_of(db, "6012", "작성")
    assert stock_of(db, env["item"], env["wh"]) == Decimal(0)
    assert open_doc(admin, seq)["head"] is None  # 지운 문서는 조회에 없다(첫 한 건 규칙으로 다른 문서가 나올 수 있어 키로만 본다)


def _is_stocked(db, item_seq):
    with db() as s:
        return bool(s.get(DaItem, item_seq).is_stock)


def test_auto_in_doc_is_visible_and_deletable_here(admin, db, env, mes_in):  # 5.4.10 규칙: 자동입고로 만든 입고도 보이고 지울 수 있다, 7.5 자동입고
    set_site(db, env["item"], is_auto_in=True, is_final_insp=False)
    recv_result(mes_in, env["w2"], "WR202701050071", good="10", wc_cd="WC150")  # 사내생산 워크센터
    res = result_of(db, "WR202701050071")
    docs = prod_in_docs(db, res["result_seq"])
    assert len(docs) == 1 and docs[0]["head"]["is_auto"] is True and res["in_status"] == code_of(db, "6015", "입고완료")
    seq = docs[0]["prod_in_seq"]
    q = open_doc(admin, seq)
    assert q["head"]["prod_in_no"] and q["sheets"]["items"]["rows"][0]["result_cd"] == "WR202701050071"
    ok(admin.post(f"{PROD_IN}/delete", json={"key": {"prod_in_seq": seq}}))
    assert prod_in_docs(db, res["result_seq"]) == []
    assert result_of(db, "WR202701050071")["in_status"] == code_of(db, "6015", "입고대기")


def test_input_for_target_canceled_by_mes_is_refused(admin, db, env, mes_in):  # 7.5 입고등록 수신 ②: 대상취소된 실적은 입고하지 않는다
    from .plankit import PRODIN_PATH, prod_in_body

    rseq = _new_result(mes_in, db, env, "WR202701050081")
    assert mes_in(PRODIN_PATH, prod_in_body("WR202701050081", 1, "대상취소")).status_code == 200
    r = save(admin, db, [row_of(rseq)], status=409)
    assert "대상이 취소" in r.json()["message"]


def test_other_business_unit_and_value_checks(admin, db, env, mes_in):  # 5.4.10 필수·값 검사
    rseq = _new_result(mes_in, db, env, "WR202701050091")
    r = save(admin, db, [row_of(rseq, "0")], status=422)
    assert r.json()["errors"][0]["field"] == "in_qty"
    r = save(admin, db, [row_of(rseq, "-1")], status=422)
    assert r.json()["errors"][0]["field"] == "in_qty"
    r = save(admin, db, [{"_state": "A", "in_qty": "1", "result_seq": 99999999}], status=422)
    assert r.json()["errors"][0]["field"] == "result_seq"
    set_site(db, env["item"], in_wh_seq=None)  # 창고를 모르면 줄에 오류
    r = save(admin, db, [row_of(rseq, "1")], status=422, fill=False)
    assert r.json()["errors"][0]["field"] == "wh_seq"
    save(admin, db, [row_of(rseq, "1", wh_seq=env["wh"])])
    # 줄이 없는 새 문서
    assert save(admin, db, [], status=422)


def test_optimistic_lock_and_permission(admin, db, env, mes_in, make_user, login_as):  # 2.2 낙관적 잠금, 8.2 권한
    rseq = _new_result(mes_in, db, env, "WR202701050092")
    seq = save(admin, db, [row_of(rseq, "5")]).json()["key"]["prod_in_seq"]
    doc = open_doc(admin, seq)
    save(admin, db, [], head={**doc["head"], "_state": "U", "remark": "첫째"})
    doc2 = open_doc(admin, seq)
    stale = {**doc2["head"], "_state": "U", "remark": "둘째", "updated_at": "2020-01-01T00:00:00"}
    assert save(admin, db, [], head=stale, status=409)
    make_user("viewer1", ["구매/수입"])  # 작업실적관리는 읽기만(8.1절)
    c = login_as("viewer1")
    assert c.get(f"{PROD_IN}/def").json()["auth"]["can_rw"] is False
    assert save(c, db, [row_of(rseq, "1")], status=403)
    assert c.post(f"{PROD_IN}/delete", json={"key": {"prod_in_seq": seq}}).status_code == 403
    make_user("maker1", ["생산"])
    assert login_as("maker1").get(f"{PROD_IN}/def").json()["auth"]["can_rw"] is True


def test_project_row_shows_in_outtarget_query_of_02(admin, db, env, mes_in, blockers):  # 02 출고대상조회가 읽는 pd_prod_in_row 칸(NEEDS 5절)
    from erp.modules.pj import matout_services as mo

    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TPI-PJ3")
    wh = default_wh(db)
    set_site(db, item, in_wh_seq=wh)
    pw = make_workorders(admin, db, make_plan(admin, db, item, "3", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    recv_result(mes_in, pw[1], "WR202701050101", good="3")
    rseq = result_of(db, "WR202701050101")["result_seq"]
    with sys_ctx(), db() as s:
        pd_services.create_prod_in(s, result_seq=rseq, in_qty=Decimal(3), in_date=date(2027, 1, 5), is_auto=False)
    from plant_common.web.principal import Principal  # noqa: F401

    q = ok(admin.post("/api/v1/pj/FrmWPJOutTargetList/query", json={"cond": {"pjt_seq": pjt.pjt_seq, "in_kind": "생산입고"}}))
    rows = q["sheets"][next(iter(q["sheets"]))]["rows"]
    assert len(rows) == 1 and rows[0]["in_qty"] == "3" and rows[0]["item_no"] == "TPI-PJ3" and rows[0]["pjt_no"] == pjt.pjt_no
    assert mo and rows[0]["unit_no"]


def test_result_codehelp_returns_fill_values(admin, db, env, mes_in):  # 5.4.10 실적번호 코드도움
    recv_result(mes_in, env["w2"], "WR202701050111", good="7", lot_no="LOT-H1")
    r = ok(admin.get("/api/v1/sy/codehelp/pd_result_in", params={"q": "WR202701050111", "program_id": "FrmWPDProdIn"}))
    row = r["rows"][0]
    assert row["pd_result_in_cd"] == "WR202701050111" and row["wo_cd"] == env["w2"]["wo_no"] and row["wait_qty"] == "7" and row["wh_seq"] == env["wh"]
    assert row["item_no"] == "TPI-001" and row["lot_no"] == "LOT-H1"
    # 이미 다 입고한 실적은 나오지 않는다
    save(admin, db, [row_of(result_of(db, "WR202701050111")["result_seq"], "7")])
    assert ok(admin.get("/api/v1/sy/codehelp/pd_result_in", params={"q": "WR202701050111"}))["rows"] == []


def test_real_open_ncr_blockers_when_implemented(admin, db, env, mes_in):  # 7.7: qc의 실제 처리가 만들어졌으면 가짜 없이 한 번 더 본다
    if "open_ncr_blockers" in qc_services.PENDING:
        pytest.skip("qc.services.open_ncr_blockers 본문이 아직 없다")
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TPI-PJ4")
    set_site(db, item, in_wh_seq=default_wh(db))
    pw = make_workorders(admin, db, make_plan(admin, db, item, "2", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0]))
    recv_result(mes_in, pw[1], "WR202701050121", good="2")
    rseq = result_of(db, "WR202701050121")["result_seq"]
    from erp.modules.qc.models import QcNcr

    with sys_ctx(), db() as s:
        s.add(QcNcr(ncr_no="TNCR-PI1", wo_seq=pw[1]["wo_seq"], status=code("6036", "발행", session=s), pjt_seq=pjt.pjt_seq,
                    unit_seq=pjt.unit_seqs[0]))
    r = save(admin, db, [row_of(rseq, "2")], status=409)
    assert "생산입고할 수 없습니다" in r.json()["message"]
    assert prod_in_docs(db, rseq) == []
