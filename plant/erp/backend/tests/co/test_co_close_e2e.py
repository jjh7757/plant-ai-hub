"""끝에서 끝까지: 실제 처리로 만든 한 달을 [결산처리] 전체선택으로 2-3)까지 돌린다 (ERP 06 4.1절, 5.10절, 7.1~7.7절, 7.11절).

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

from erp.modules.co import close_engine as ce
from erp.modules.co.models import (CoAllocBasis, CoAllocMethod, CoAllocMethodRow, CoCcCost, CoClose, CoCostCenter, CoEnv,
                                   CoPjtCost, CoPjtStockPrice, CoUnitCost)
from erp.modules.lg import services as lg
from erp.modules.pj.models import PjMatOutRow, PjUnit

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


def test_e2e_month(admin, db, month):
    m = month
    a, b = m["a"], m["b"]
    res = _run_all(admin, m)
    assert res["result"]["error"] == {"step_code": "T2_3_1_SLIP_MAT", "message": ce.MSG_NO_HANDLER}  # 전표 단계는 둘째 묶음
    assert res["result"]["done"][-1] == "T2_2_3_UNIT_ALLOC"
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert code_name(run.status) == "진행중"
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
        before = _counts(s, run.run_seq)
    # 조회 화면: 프로젝트별원가조회, 프로젝트재고금액상세조회
    cl = admin.post("/api/v1/co/FrmWCOPjtCostList/query", json={"cond": {"acc_unit_seq": m["acc"], "ym_from": YM, "ym_to": YM}})
    assert cl.status_code == 200, cl.text
    rows = {r["pjt_no"]: r for r in cl.json()["sheets"][next(iter(cl.json()["sheets"]))]["rows"]}
    ra = rows[a.pjt_no]
    assert (ra["input_amt"], ra["cogs_amt"], ra["end_wip"]) == (934525, 698300, 236225)
    st = admin.post("/api/v1/co/FrmWCOPjtStockList/query", json={"cond": {"acc_unit_seq": m["acc"], "yyyymm_from": YM, "yyyymm_to": YM}})
    assert st.status_code == 200, st.text
    srow = next(r for r in st.json()["sheets"]["list"]["rows"] if r["pjt_no"] == a.pjt_no and r["item_seq"] == m["it_a"])
    assert srow["out_amt"] == 14525 and srow["end_amt"] == 2075 and srow["stock_amt"] == 2075 and srow["diff_amt"] == 0 and Decimal(srow["diff_qty"]) == 0

    # 다시 돌리기: 같은 결과, 행이 겹치지 않는다
    _run_all(admin, m)
    with db() as s:
        run = ce.get_run(s, m["acc"], YM)
        assert _counts(s, run.run_seq) == before
        assert _unit_totals(s, run.run_seq, a.pjt_seq, a.unit_seqs[0])["cogs"] == 698300
    # 단계 골라 재처리: 뒤 단계 완료 해제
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


