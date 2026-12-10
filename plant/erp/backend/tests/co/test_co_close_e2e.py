"""끝에서 끝까지: 실제 처리로 만든 한 달을 [결산처리] 전체선택으로 결산 후 데이터 체크까지 돌리고(완료) 마감·잠금·마감취소까지
(ERP 06 4.1절, 5.10절, 5.15절, 7.1~7.11절). 원가 재시작월을 그 달(202612)로 두어 전월 없이 시작한다.

자료: 프로젝트 둘(화면 API로 저장·호기생성·확정 — A는 호기 2, B는 호기 1), 04 수불 기록 처리로 구매입고(단가 있음),
02 프로젝트자재출고 화면으로 출고, 04 작업공수(MES 노무실적과 같은 칸, 테이블 직접), 05 일반전표(승인, 테이블 직접),
06 배부방법(공통 → 지정법, 간접 → 자원동인법 프로젝트 공수). 손으로 계산한 기대 금액:

- 자재(A 풀): 16개 16,600원 → 단가 1,037.5, 출고 14개 14,525원(1호기 8개 8,300, 2호기 6개 6,225 끝전), 기말 2개 2,075원. B 풀 5개 10,000원 전부 출고.
- 1단계 생산관리팀(공통) (제)급여 500,000 → 용접WC 60% 300,000, A 활동센터 40% 200,000(A 공통 노무비).
- 2단계 용접WC (제)급여 1,000,000 + 300,000 → 공수 A1 30 : A2 10 : B 60 → 390,000 / 130,000 / 780,000.
- A 직접 전표 (제)지급수수료 200,000(원가항목 프로젝트 → A 공통 경비).
- 호기 배부(공수비율 30:10): 공통 노무비 200,000 → 150,000 / 50,000, 공통 경비 200,000 → 150,000 / 50,000.
- A 1호기 12/20 납품(매출액 발생시) → 매출원가 698,300, 2호기 기말재공 236,225. B(호기 1, 납품 전) 790,000은 재공.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict

from erp.modules.ac.models import AcSlip, AcSlipRow
from erp.modules.co import close_engine as ce
from erp.modules.co.models import (CoAllocBasis, CoAllocMethod, CoAllocMethodRow, CoCcCost, CoClose, CoCostCenter, CoEnv,
                                   CoPjtBudgetActual, CoPjtCost, CoPjtStockPrice, CoUnitCost)
from erp.modules.lg import services as lg
from erp.modules.pj.models import PjMatOutRow, PjUnit

from tests.ac.slipkit import make_slip
from tests.hr.orghelp import outbox_rows
from tests.co import closekit as ck
from tests.co.costkit import acc, system_ctx
from tests.pj.bomkit import new_std_item
from tests.pj.matkit import out_head, out_row, pjt_wh, save_out
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/co/FrmWCOPjtClose"
YM = "202612"


@pytest.fixture()
def month(admin, db):
    a = make_confirmed_project(admin, db, units=2)
    b = make_confirmed_project(admin, db, units=1)
    it_a, it_b = new_std_item(db), new_std_item(db)
    wh = pjt_wh(db, a.pjt_seq)
    with system_ctx(), db() as s:
        for n, (it, pjt, unit, qty, price) in enumerate([(it_a, a.pjt_seq, a.unit_seqs[0], 10, 1000), (it_a, a.pjt_seq, a.unit_seqs[1], 6, 1100),
                                                         (it_b, b.pjt_seq, b.unit_seqs[0], 5, 2000)], start=1):
            lg.record_ledger(s, src_kind="PUIN", src_seq=970000 + n, src_serl=1, io_kind="구매입고", io_date=date(2026, 12, 7), wh_seq=wh, item_seq=it,
                             qty=Decimal(qty), pjt_seq=pjt, unit_seq=unit, unit_price=Decimal(price))
        s.commit()
    save_out(admin, out_head(db, a.pjt_seq), [out_row(db, a.pjt_seq, it_a, 8, wh_seq=wh, unit_seq=a.unit_seqs[0]),
                                              out_row(db, a.pjt_seq, it_a, 6, wh_seq=wh, unit_seq=a.unit_seqs[1])])
    save_out(admin, out_head(db, b.pjt_seq), [out_row(db, b.pjt_seq, it_b, 5, wh_seq=wh, unit_seq=b.unit_seqs[0])])
    with system_ctx(), db() as s:
        act_a = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == a.pjt_seq)).one().cc_seq
        wc150, d610 = ck.cc_by_code(s, "WC150").cc_seq, ck.cc_by_code(s, "D610").cc_seq
        ck.labor(s, "WC150", a.pjt_seq, a.unit_seqs[0], 30)
        ck.labor(s, "WC150", a.pjt_seq, a.unit_seqs[1], 10)
        ck.labor(s, "WC150", b.pjt_seq, b.unit_seqs[0], 60)
        ck.cost_slip(s, "T-E2E-1", [("50300", 1000000, wc150, None, None), ("50300", 500000, d610, None, None),
                                    ("52500", 200000, act_a, a.pjt_seq, None)], d=date(2026, 12, 20))
        scope = code("8004", "PJT", session=s)
        m1 = CoAllocMethod(acc_unit_seq=acc(s), yyyymm=YM, scope=scope, step_no=1, alloc_name="E2E 공통", method=code("8008", "지정법", session=s), sort_no=1)
        m2 = CoAllocMethod(acc_unit_seq=acc(s), yyyymm=YM, scope=scope, step_no=2, alloc_name="E2E 간접", method=code("8008", "자원동인법", session=s), sort_no=1)
        s.add_all([m1, m2])
        s.flush()
        s.add_all([CoAllocMethodRow(method_seq=m1.method_seq, serl=1, from_cc_seq=d610, to_cc_seq=wc150, rate=Decimal(60)),
                   CoAllocMethodRow(method_seq=m1.method_seq, serl=2, from_cc_seq=d610, to_cc_seq=act_a, rate=Decimal(40)),
                   CoAllocMethodRow(method_seq=m2.method_seq, serl=1, from_cc_seq=wc150, to_scope=code("8009", "분류전체", session=s),
                                    basis_seq=s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one().basis_seq)])
        s.get(CoEnv, (1, "UNIT_ALLOC_DEFAULT")).env_value = "공수비율"
        u1 = s.get(PjUnit, a.unit_seqs[0])
        u1.is_delivered, u1.deliv_date = True, date(2026, 12, 20)  # 02 거래명세서 출고가 하는 일(납품)
        # 구매입고의 재고 계정 전표(03 구매매입정산이 하는 일): 원재료 26,600 / 외상매입금. 결산 후 체크의 재고 계정 대조에 쓰인다
        make_slip(s, "T-E2E-IN", date(2026, 12, 7), [("15300", 26600, 0, None, None), ("25100", 0, 26600, None, None)])
        ck.restart_at(s)  # 원가 재시작월 = 202612: 전월 결산 없이 시작한다(7.11절)
        ck.close_month(s)
        return {"acc": acc(s), "a": a, "b": b, "it_a": it_a, "wc150": wc150, "d610": d610, "act_a": act_a}


def _run_all(admin, m):
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM, "select_all": True}})
    assert r.status_code == 200, r.text
    return r.json()


def _unit_totals(s, run_seq, pjt, unit) -> dict:
    out = {"begin": 0, "direct": 0, "alloc": 0, "cogs": 0, "end": 0}
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run_seq, CoUnitCost.pjt_seq == pjt, CoUnitCost.unit_seq == unit)):
        out["begin"] += int(r.begin_wip or 0)
        out["direct"] += int(r.direct_amt or 0)
        out["alloc"] += int(r.alloc_amt or 0)
        out["cogs"] += int(r.cogs_amt or 0)
        out["end"] += int(r.end_wip or 0)
    return out


def _counts(s, run_seq) -> tuple:
    return tuple(s.scalar(select(func.count()).select_from(t).where(t.run_seq == run_seq)) for t in (CoCcCost, CoPjtCost, CoUnitCost, CoPjtStockPrice))


def _slips(s, run_seq) -> dict:
    """결산 전표(원천 COCLOSE)를 전표처리구분 번호(1·2·3)로."""
    out = {}
    for sl in s.scalars(select(AcSlip).where(AcSlip.origin_kind == "COCLOSE", AcSlip.close_run_seq == run_seq)):
        rows = list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq)))
        out[sl.origin_seq % 10] = (sl, sum(int(r.dr_amt or 0) for r in rows), sum(int(r.cr_amt or 0) for r in rows))
    return out


def test_e2e_month(admin, db, month):
    m = month
    a, b = m["a"], m["b"]
    res = _run_all(admin, m)
    assert res["result"]["error"] is None, res
    assert res["result"]["done"][-1] == "T2_4_1_POSTCHECK"
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert code_name(run.status) == "완료"  # 4.3 결산 후 데이터 체크까지 오류 없이 → 완료
        # 7.1 단가 · 02·04 되쓰기
        pool = s.get(CoPjtStockPrice, (run.run_seq, m["it_a"], a.pjt_seq))
        assert pool.unit_price == Decimal("1037.5") and pool.out_amt == 14525 and pool.end_qty == 2 and pool.end_amt == 2075
        outs = {r.unit_seq: r.out_amt for r in s.scalars(select(PjMatOutRow).where(PjMatOutRow.pjt_seq == a.pjt_seq))}
        assert outs == {a.unit_seqs[0]: 8300, a.unit_seqs[1]: 6225}
        # 7.4 배부
        sent = {(r.counter_cc_seq, r.pjt_seq, r.unit_seq): int(r.amt) for r in s.scalars(select(CoCcCost).where(
            CoCcCost.run_seq == run.run_seq, CoCcCost.amt_kind == code("8006", "배부함", session=s)))}
        assert sent[(m["wc150"], None, None)] == 300000 and sent[(m["act_a"], a.pjt_seq, None)] == 200000
        assert sent[(m["act_a"], a.pjt_seq, a.unit_seqs[0])] == 390000 and sent[(m["act_a"], a.pjt_seq, a.unit_seqs[1])] == 130000
        assert sum(v for (to, p, u), v in sent.items() if p == b.pjt_seq) == 780000
        # 7.5~7.7 co_unit_cost
        u1 = _unit_totals(s, run.run_seq, a.pjt_seq, a.unit_seqs[0])
        u2 = _unit_totals(s, run.run_seq, a.pjt_seq, a.unit_seqs[1])
        assert u1 == {"begin": 0, "direct": 398300, "alloc": 300000, "cogs": 698300, "end": 0}
        assert u2 == {"begin": 0, "direct": 136225, "alloc": 100000, "cogs": 0, "end": 236225}
        assert _unit_totals(s, run.run_seq, b.pjt_seq, b.unit_seqs[0]) == {"begin": 0, "direct": 790000, "alloc": 0, "cogs": 0, "end": 790000}
        assert sum(int(r.amt) for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq))) == 1724525  # 전표 1,700,000 + 자재 24,525
        # 결산 전표 3종(05 7.2절 6·7·8번): 모두 승인, close_run_seq, 차대 일치
        sl = _slips(s, run.run_seq)
        assert {k: (v[1], v[2]) for k, v in sl.items()} == {1: (24525, 24525), 2: (1724525, 1724525), 3: (698300, 698300)}
        assert all(v[0].is_approved and v[0].acct_date == date(2026, 12, 31) for v in sl.values())
        before = _counts(s, run.run_seq)
    # 결산 후 데이터 체크(결산데이터체크조회): 오류 0, 당월 납품 호기에 매출 전표가 없어 경고 하나
    ck_rows = admin.post("/api/v1/co/FrmWCOCloseCheckList/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM, "check_kind": "결산 후"}})
    assert ck_rows.status_code == 200, ck_rows.text
    post = {r["check_code"]: r for r in ck_rows.json()["sheets"]["list"]["rows"]}
    assert [c for c, r in post.items() if r["result"] == "오류"] == [] and post["POST_UNIT_SALES"]["result"] == "경고"
    assert {"POST_WIP", "POST_COGS", "POST_INV", "POST_STOCK", "POST_FS_DIFF", "POST_ALLOC_DIFF", "POST_PJT_SLIP", "POST_UNIT_COGS",
            "POST_PROGRESS"} <= set(post)
    # 조회 화면: 프로젝트별원가조회, 프로젝트재고금액상세조회, 프로젝트매출원가조회, 프로젝트재공현황, 재무/원가계정별금액비교, 예산대비실적
    cl = admin.post("/api/v1/co/FrmWCOPjtCostList/query", json={"cond": {"acc_unit_seq": m["acc"], "ym_from": YM, "ym_to": YM}})
    assert cl.status_code == 200, cl.text
    rows = {r["pjt_no"]: r for r in cl.json()["sheets"][next(iter(cl.json()["sheets"]))]["rows"]}
    ra = rows[a.pjt_no]
    assert (ra["input_amt"], ra["cogs_amt"], ra["end_wip"]) == (934525, 698300, 236225)
    st = admin.post("/api/v1/co/FrmWCOPjtStockList/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm_from": YM, "yyyymm_to": YM}})
    assert st.status_code == 200, st.text
    srow = next(r for r in st.json()["sheets"]["list"]["rows"] if r["pjt_no"] == a.pjt_no and r["item_seq"] == m["it_a"])
    assert srow["out_amt"] == 14525 and srow["end_amt"] == 2075 and srow["stock_amt"] == 2075 and srow["diff_amt"] == 0 and Decimal(srow["diff_qty"]) == 0
    cg = admin.post("/api/v1/co/FrmWCOPjtCogsList/query", json={"cond": {"acc_unit_seq": m["acc"], "ym_from": YM, "ym_to": YM}})
    assert cg.status_code == 200, cg.text
    crow = [r for r in cg.json()["sheets"][next(iter(cg.json()["sheets"]))]["rows"] if r.get("pjt_no") == a.pjt_no]
    assert len(crow) == 1 and crow[0]["cogs_amt"] == 698300 and crow[0]["slip_no"] == sl[3][0].slip_no
    wp = admin.post("/api/v1/co/FrmWCOPjtWipList/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM}})
    assert wp.status_code == 200, wp.text
    wtot = wp.json()["sheets"][next(iter(wp.json()["sheets"]))]
    assert wtot["total"]["end_wip"] == 1026225 and wtot["total"].get("balanced") is True, wtot["total"]
    fc = admin.post("/api/v1/co/FrmWCOFsCompareList/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM}})
    assert fc.status_code == 200, fc.text
    frows = fc.json()["sheets"][next(iter(fc.json()["sheets"]))]["rows"]
    assert frows and all(r["diff_amt"] == 0 for r in frows)
    ba = admin.post("/api/v1/co/FrmWCOPjtBudgetActual/query", json={"cond": {"yyyymm": YM, "include_done": True}})
    assert ba.status_code == 200, ba.text
    with db() as s:
        got = {r.pjt_seq: int(r.cost_cum or 0) for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM))
               if r.pjt_seq in (a.pjt_seq, b.pjt_seq) and r.cost_cum}
        tot = {}
        for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq.in_([a.pjt_seq, b.pjt_seq]))):
            tot[r.pjt_seq] = tot.get(r.pjt_seq, 0) + int(r.cost_cum or 0)
            assert not r.is_final  # 결산 완료 = 아직 잠정(확정은 마감)
        assert tot == {a.pjt_seq: 934525, b.pjt_seq: 790000} and got

    # 다시 돌리기(마지막 전표 단계부터. 앞 전표 단계는 뒤 단계의 전표가 있어 막힌다, 7.11절): 같은 결과, 전표·행이 겹치지 않는다
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                             "sheets": {"tab2": [{"_state": "U", "step_code": c, "sel": True} for c in
                                                                 ("T2_3_3_SLIP_COGS", "T2_4_1_POSTCHECK")]}})
    assert r.json()["result"]["error"] is None, r.text
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert _counts(s, run.run_seq) == before and len(_slips(s, run.run_seq)) == 3 and code_name(run.status) == "완료"
    # 7.11 결산 전표가 있으면 앞 단계를 다시 돌리지 못한다
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                             "sheets": {"tab2": [{"_state": "U", "step_code": "T2_2_1_CC_ALLOC", "sel": True}]}})
    assert r.json()["result"]["error"]["step_code"] == "T2_2_1_CC_ALLOC" and "결산 전표" in r.json()["result"]["error"]["message"]
    # 전표 단계부터 취소 → 단계 골라 재처리: 뒤 단계 완료 해제
    r = admin.post(f"{P}/actions/cancel", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                                "sheets": {"tab2": [{"_state": "U", "step_code": "T2_3_1_SLIP_MAT", "sel": True}]}})
    assert r.json()["result"]["error"] is None, r.text
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert _slips(s, run.run_seq) == {} and code_name(run.status) == "진행중"
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                             "sheets": {"tab2": [{"_state": "U", "step_code": "T2_2_1_CC_ALLOC", "sel": True}]}})
    assert r.json()["result"]["done"] == ["T2_2_1_CC_ALLOC"]
    rows2 = {x["step_code"]: x for x in admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM}}).json()["sheets"]["tab2"]["rows"]}
    assert rows2["T2_2_1_CC_ALLOC"]["is_done"] and not rows2["T2_2_3_UNIT_ALLOC"]["is_done"]
    # 취소: 시작처리부터 지우면 미실행, 결과·되쓰기 비움
    r = admin.post(f"{P}/actions/cancel", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                                "sheets": {"tab1": [{"_state": "U", "step_code": "T1_1_3_START", "sel": True}]}})
    assert r.status_code == 200 and r.json()["result"]["error"] is None, r.text
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert code_name(run.status) == "미실행" and _counts(s, run.run_seq) == (0, 0, 0, 0)
        assert {r.out_amt for r in s.scalars(select(PjMatOutRow).where(PjMatOutRow.pjt_seq == a.pjt_seq))} == {None}
    # 마감된 달은 막힌다
    with db() as s:
        s.add(CoClose(acc_unit_seq=m["acc"], yyyymm=YM, close_kind=code("8004", "PJT", session=s), is_closed=True))
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM, "select_all": True}})
    assert r.status_code == 409


CC = "/api/v1/co/FrmWCOCostClose"


def test_e2e_close_lock_and_reopen(admin, db, month):  # 5.15 마감·잠금·마감취소, 7.9 IF-PMS-07 확정/잠정
    m = month
    a = m["a"]
    assert _run_all(admin, m)["result"]["error"] is None
    q = admin.post(f"{CC}/query", json={"cond": {"acc_unit_seq": m["acc"], "year": 2026}})
    assert q.status_code == 200, q.text
    dec = next(r for r in q.json()["sheets"]["months"]["rows"] if r["yyyymm"] == YM)
    assert dec["run_status"] == "완료" and dec["diff_amt"] == 0 and not dec["is_closed"] and dec["check_result"].startswith("경고")
    r = admin.post(f"{CC}/actions/close", json={"rows": [{"acc_unit_seq": m["acc"], "yyyymm": YM}]})
    assert r.status_code == 200, r.text
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert code_name(run.status) == "마감" and s.get(CoClose, (m["acc"], YM, run.close_kind)).is_closed
        assert all(x.is_final for x in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == a.pjt_seq)))
    msgs = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{a.pjt_no}:{YM}"]
    assert msgs[-1]["payload"]["is_confirmed"] is True and msgs[-1]["state"] == code("1010", "대기")
    assert sum(x["cost_amt"] for x in msgs[-1]["payload"]["rows"]) == 934525
    # 5.15 ① 마감된 달의 잠금: 결산처리·취소, 배부방법·호기배부기준, 결산 전표 수정(05도 막는다)
    assert admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM, "select_all": True}}).status_code == 409
    assert admin.post(f"{P}/actions/cancel", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm": YM},
                                                   "sheets": {"tab2": [{"_state": "U", "step_code": "T2_3_1_SLIP_MAT", "sel": True}]}}).status_code == 409
    slip_cond = {"acc_unit_seq": m["acc"], "yyyymm": YM, "slip_kind": "프로젝트원가대체"}
    assert admin.post("/api/v1/co/FrmWCOCloseSlip/actions/refresh", json={"cond": slip_cond}).status_code == 409
    with db() as s:
        from erp.modules.co import alloc_services as al
        from erp.modules.ac import services as acs

        from erp.modules.pj.models import PjProject

        with pytest.raises(Conflict):
            al.assert_method_open(s, m["acc"], YM)  # 배부방법(5.9 ⑤, 저장·삭제·전월복사가 부른다)
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == a.pjt_seq, PjProject.is_current.is_(True))).one()
        with pytest.raises(Conflict):
            al.assert_unit_basis_open(s, p, YM)  # 호기배부기준(5.12 ⑤, 그 달 이전 적용분)
        sl = _slips(s, ce.get_run(s, m["acc"], YM).run_seq)[2][0]
        with pytest.raises(Conflict):
            acs.cancel_slip_approval(s, sl.slip_seq, user_seq=1)  # 05: 원가마감된 결산 전표
    # 마감취소(05 회계SuperUser 월마감 전) → 완료, 잠정으로 되돌려 다시 보낸다
    r = admin.post(f"{CC}/actions/reopen", json={"rows": [{"acc_unit_seq": m["acc"], "yyyymm": YM}]})
    assert r.status_code == 200, r.text
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert code_name(run.status) == "완료" and not s.get(CoClose, (m["acc"], YM, run.close_kind)).is_closed
        assert not any(x.is_final for x in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM)))
    msgs = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{a.pjt_no}:{YM}"]
    assert msgs[-1]["payload"]["is_confirmed"] is False and msgs[-1]["payload"]["send_seq"] > msgs[0]["payload"]["send_seq"]


def test_reopen_blocked_after_super_close(admin, db, month):  # 5.15 ③ 회계SuperUser 월마감 뒤에는 마감취소가 막힌다
    from erp.modules.ac.models import AcClose

    m = month
    assert _run_all(admin, m)["result"]["error"] is None
    assert admin.post(f"{CC}/actions/close", json={"rows": [{"acc_unit_seq": m["acc"], "yyyymm": YM}]}).status_code == 200
    with db() as s:
        row = s.get(AcClose, (m["acc"], YM))
        if row is None:
            s.add(AcClose(acc_unit_seq=m["acc"], yyyymm=YM, input_closed=True, approve_closed=True, super_closed=True))
        else:
            row.super_closed = True
    r = admin.post(f"{CC}/actions/reopen", json={"rows": [{"acc_unit_seq": m["acc"], "yyyymm": YM}]})
    assert r.status_code == 409 and "SuperUser" in r.json()["message"]


def test_close_requires_complete(admin, db, month):  # 5.15 ② 결산 실행이 완료여야 마감
    m = month
    r = admin.post(f"{CC}/actions/close", json={"rows": [{"acc_unit_seq": m["acc"], "yyyymm": YM}]})
    assert r.status_code == 409 and "완료" in r.json()["message"]
