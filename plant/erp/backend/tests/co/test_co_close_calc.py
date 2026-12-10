"""결산 탭 2의 1·2 (ERP 06 7.4 코스트센터 배부, 7.5 프로젝트 원가계산, 7.6 호기 배부, 7.7 매출원가계상) — 설계서 7절 계산 예를 1원까지.

설계서의 2026년 12월 두 프로젝트를 만든다. P1(납품기준, 매출액 발생시, 호기 4기, 계약금액 12·12·8·8억, 1호기 12/15 납품),
P2(매월, 호기 없음). 생산관리팀(프로젝트공통) (제)급여 20,000,000 지정법 30/20/20/15/15, 용접WC 54,000,000 자원동인법(프로젝트 공수).
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.co import close_engine as ce
from erp.modules.co import close_calc as cc
from erp.modules.co import close_prep as cpr
from erp.modules.co.models import (CoAllocBasis, CoAllocMethod, CoAllocMethodRow, CoCcCost, CoCostAcct, CoCostCenter, CoPjtCost, CoPjtStockPrice,
                                   CoUnitCost)
from erp.modules.pj.models import PjContractItem, PjType

from tests.co import closekit as ck
from tests.co.costkit import acc, project, system_ctx

ELEMS = ("재료비", "노무비", "경비")


def _run(fn, ctx):
    with ctx.s.begin_nested():
        return fn(ctx)


def _act(s, p) -> CoCostCenter:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == p.pjt_seq)).one()


def _method(s, step, name, method, rows):
    m = CoAllocMethod(acc_unit_seq=acc(s), yyyymm=ck.YM, scope=code("8004", "PJT", session=s), step_no=step, alloc_name=name,
                      method=code("8008", method, session=s), sort_no=1)
    s.add(m)
    s.flush()
    for i, r in enumerate(rows, start=1):
        s.add(CoAllocMethodRow(method_seq=m.method_seq, serl=i, **r))
    s.flush()
    return m


def build(s):
    """7절 예의 한 달."""
    p1, u = project(s, "TCL-HRS", units=4)
    p2, _ = project(s, "TCL-BLR", units=0)
    s.get(PjType, p1.type_seq).unit_mgmt_yn = True
    s.get(PjType, p2.type_seq).cogs_point_cd = code("7007", "매월", session=s)
    for i, (unit, amt) in enumerate(zip(u, (1200000000, 1200000000, 800000000, 800000000)), start=1):
        s.add(PjContractItem(pjt_seq=p1.pjt_seq, rev=p1.rev, serl=i, unit_seq=unit.unit_seq, krw_amt=amt))
    u[0].is_delivered, u[0].deliv_date = True, date(2026, 12, 15)
    prev = ck.prior_month(s)
    for unit, wip in zip(u, (300000000, 250000000, 120000000, 40000000)):  # 7.7 전월재공(원가요소는 재료비로 둔다)
        s.add(CoUnitCost(run_seq=prev.run_seq, yyyymm="202611", pjt_seq=p1.pjt_seq, unit_seq=unit.unit_seq, cost_elem=code("8003", "재료비", session=s),
                         begin_wip=0, direct_amt=wip, alloc_amt=0, cogs_rate=0, cogs_amt=0, end_wip=wip))
    # 7.1 강판: 1호기 24,502,857 · 2호기 18,377,143
    it = ck.mat_item(s, "TCL-PL70")
    ck.ledger(s, "기초재고", it, 10, pjt=p1.pjt_seq, unit=u[1].unit_seq, price=1500000, d=date(2026, 11, 2))
    s.add(CoPjtStockPrice(run_seq=prev.run_seq, item_seq=it.item_seq, pool_pjt_seq=p1.pjt_seq, eval_method="프로젝트개별법", is_qty_only=False,
                          end_qty=Decimal(10), end_amt=15000000, unit_price=Decimal(1500000)))
    ck.ledger(s, "구매입고", it, 16, pjt=p1.pjt_seq, unit=u[0].unit_seq, price=1560000)
    ck.ledger(s, "구매입고", it, 4, pjt=p1.pjt_seq, unit=u[1].unit_seq, price=1560000)
    ck.ledger(s, "구매입고", it, 10, price=1480000)
    ck.transfer(s, it, 5, to_pjt=p1.pjt_seq, to_unit=u[1].unit_seq)
    ck.pj_out(s, it, 16, p1.pjt_seq, u[0].unit_seq)
    ck.pj_out(s, it, 12, p1.pjt_seq, u[1].unit_seq)
    sup = ck.mat_item(s, "TCL-SUP")  # 배관 서포트, 호기 미지정 출고 10,000,000
    ck.ledger(s, "구매입고", sup, 10, pjt=p1.pjt_seq, price=1000000)
    ck.pj_out(s, sup, 10, p1.pjt_seq)
    # 7.3 전표
    a1, a2 = _act(s, p1), _act(s, p2)
    wc150, wc110, wc140, d610 = (ck.cc_by_code(s, c) for c in ("WC150", "WC110", "WC140", "D610"))
    ck.cost_slip(s, "T-74-1", [("52500", 50000000, a1.cc_seq, p1.pjt_seq, None), ("51200", 1200000, a1.cc_seq, p1.pjt_seq, None),
                               ("50300", 40000000, wc150.cc_seq, None, None), ("51600", 8000000, wc150.cc_seq, None, None),
                               ("51800", 6000000, wc150.cc_seq, None, None), ("50300", 20000000, d610.cc_seq, None, None)])
    # 7.4 배부방법
    _method(s, 1, "생산관리 지정", "지정법", [dict(from_cc_seq=d610.cc_seq, to_cc_seq=t, rate=Decimal(r)) for t, r in
                                         ((wc150.cc_seq, 30), (wc110.cc_seq, 20), (wc140.cc_seq, 20), (a1.cc_seq, 15), (a2.cc_seq, 15))])
    labor = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one()
    _method(s, 2, "간접 공수", "자원동인법", [dict(from_cc_seq=c.cc_seq, basis_seq=labor.basis_seq, to_scope=code("8009", "분류전체", session=s))
                                         for c in (wc150, wc110, wc140)])
    ck.labor(s, "WC150", p1.pjt_seq, u[0].unit_seq, 600)
    ck.labor(s, "WC150", p1.pjt_seq, u[1].unit_seq, 400)
    ck.labor(s, "WC150", p2.pjt_seq, None, 1000)
    ck.labor(s, "WC110", p2.pjt_seq, None, 10)
    ck.labor(s, "WC140", p2.pjt_seq, None, 10)
    return {"p1": p1, "p2": p2, "u": u, "a1": a1, "a2": a2, "wc150": wc150, "d610": d610}


def compute(s):
    for code_, fn in (("T1_1_4_SUM_MAT", cpr._sum("자재")), ("T1_2_2_PRICE_MAT", cpr._price("자재")), ("T1_4_1_ACCT_SUM", cpr.run_acct_sum),
                      ("T1_4_2_PJT_SUM", cpr.run_pjt_sum), ("T1_4_3_BASIS_SUM", cpr.run_basis_sum), ("T2_1_1_CC_COST", cc.run_cc_cost),
                      ("T2_1_2_BASIS", cc.run_basis_filter), ("T2_2_1_CC_ALLOC", cc.run_cc_alloc), ("T2_2_2_PJT_COST", cc.run_pjt_cost),
                      ("T2_2_3_UNIT_ALLOC", cc.run_unit_alloc)):
        _run(fn, ck.step_ctx(s, code_))
    return ce.get_run(s, acc(s), ck.YM)


@pytest.fixture()
def case(db):
    with system_ctx(), db() as s:
        e = build(s)
        e["run"] = compute(s).run_seq
        e = {k: (v.pjt_seq if hasattr(v, "pjt_seq") and k in ("p1", "p2") else v) for k, v in e.items()}
        e["u"] = [x.unit_seq for x in e["u"]]
        e["a1"], e["a2"], e["wc150"], e["d610"] = e["a1"].cc_seq, e["a2"].cc_seq, e["wc150"].cc_seq, e["d610"].cc_seq
    return e


def _acct(s, name):
    return s.scalars(select(CoCostAcct).where(CoCostAcct.cost_acct_name == name)).one().cost_acct_seq


def test_74_step1_designated_rate(db, case):  # 7.4 1단계 지정법
    with db() as s:
        rows = list(s.scalars(select(CoCcCost).where(CoCcCost.run_seq == case["run"], CoCcCost.cc_seq == case["d610"],
                                                     CoCcCost.amt_kind == code("8006", "배부함", session=s))))
        got = {r.counter_cc_seq: int(r.amt) for r in rows}
        assert sum(got.values()) == 20000000
        assert got[case["wc150"]] == 6000000 and got[case["a1"]] == 3000000 and got[case["a2"]] == 3000000
        a1 = next(r for r in rows if r.counter_cc_seq == case["a1"])
        assert a1.pjt_seq == case["p1"] and a1.is_pjt and a1.method_seq is not None and a1.rate == Decimal("15.00000")
        recv = s.scalars(select(CoCcCost).where(CoCcCost.run_seq == case["run"], CoCcCost.cc_seq == case["a1"], CoCcCost.counter_cc_seq == case["d610"],
                                                CoCcCost.amt_kind == code("8006", "배부받음", session=s))).one()
        assert int(recv.amt) == 3000000 and recv.counter_cc_seq == case["d610"]


def test_74_step2_resource_driver_by_account(db, case):  # 7.4 2단계 자원동인법(프로젝트 공수), 원가계정마다
    with db() as s:
        rows = list(s.scalars(select(CoCcCost).where(CoCcCost.run_seq == case["run"], CoCcCost.cc_seq == case["wc150"],
                                                     CoCcCost.amt_kind == code("8006", "배부함", session=s))))
        assert sum(int(r.amt) for r in rows) == 60000000  # 배부한금액 = 배부대상금액(54,000,000 + 6,000,000)
        by = {}
        for r in rows:
            by.setdefault((r.pjt_seq, r.unit_seq), {}).setdefault(r.cost_acct_seq, 0)
            by[(r.pjt_seq, r.unit_seq)][r.cost_acct_seq] += int(r.amt)
        sal = _acct(s, "(제)급여(제조)")
        u1, u2 = case["u"][0], case["u"][1]
        assert by[(case["p1"], u1)][sal] == 13800000 and by[(case["p1"], u2)][sal] == 9200000 and by[(case["p2"], None)][sal] == 23000000
        exp = lambda k: sum(v for a, v in by[k].items() if a != sal)  # noqa: E731
        assert (exp((case["p1"], u1)), exp((case["p1"], u2)), exp((case["p2"], None))) == (4200000, 2800000, 7000000)
        r1 = next(r for r in rows if r.unit_seq == u1 and r.cost_acct_seq == sal)
        assert r1.basis_value == Decimal(600) and r1.rate == Decimal("30.00000")


def _pjt_elem(s, run, pjt, unit_filter):
    out = {n: 0 for n in ELEMS}
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run, CoPjtCost.pjt_seq == pjt, CoPjtCost.src_kind != code("8013", "호기배부", session=s))):
        if unit_filter(r.unit_seq):
            out[code_name(r.cost_elem)] += int(r.amt)
    return out


def test_75_project_cost(db, case):  # 7.5 P1 당월 원가 표
    with db() as s:
        run, p1, u = case["run"], case["p1"], case["u"]
        assert _pjt_elem(s, run, p1, lambda x: x == u[0]) == {"재료비": 24502857, "노무비": 13800000, "경비": 4200000}
        assert _pjt_elem(s, run, p1, lambda x: x == u[1]) == {"재료비": 18377143, "노무비": 9200000, "경비": 2800000}
        assert _pjt_elem(s, run, p1, lambda x: x is None) == {"재료비": 10000000, "노무비": 3000000, "경비": 51200000}
        assert sum(_pjt_elem(s, run, p1, lambda x: True).values()) == 137080000
        srcs = {code_name(r.src_kind) for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run, CoPjtCost.pjt_seq == p1))}
        assert srcs == {"자재출고", "직접전표", "코스트센터배부", "호기배부"}


def _unit(s, run, pjt, unit, elem):
    return s.get(CoUnitCost, (run, pjt, unit, code("8003", elem, session=s)))


def test_76_unit_allocation_contract_ratio(db, case):  # 7.6 공통을 계약금액비율로, 끝전은 마지막 호기
    with db() as s:
        run, p1, u = case["run"], case["p1"], case["u"]
        exp = {"재료비": (3000000, 3000000, 2000000, 2000000), "노무비": (900000, 900000, 600000, 600000),
               "경비": (15360000, 15360000, 10240000, 10240000)}
        for n, amts in exp.items():
            assert tuple(int(_unit(s, run, p1, x, n).alloc_amt) for x in u) == amts
        r = _unit(s, run, p1, u[0], "경비")
        assert code_name(r.alloc_basis_kind) == "계약금액비율" and r.alloc_basis_value == Decimal(1200000000) and r.alloc_rate == Decimal("30.00000")
        pairs = list(s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run, CoPjtCost.pjt_seq == p1, CoPjtCost.src_kind == code("8013", "호기배부", session=s))))
        assert sum(int(x.amt) for x in pairs) == 0  # 음수(공통) + 양수(호기) 한 쌍
        assert sum(int(x.amt) for x in pairs if x.unit_seq is not None) == 64200000
        assert s.get(CoUnitCost, (run, p1, 0, code("8003", "경비", session=s))) is None  # 공통이 다 나뉘어 호기 0 잔여 없음


def test_77_cogs_and_wip(db, case):  # 7.7 매출액 발생시: 납품 호기만 매출원가, P2 매월: 전부
    with db() as s:
        run, p1, u = case["run"], case["p1"], case["u"]

        def tot(unit, f):
            return sum(int(getattr(_unit(s, run, p1, unit, n), f) or 0) for n in ELEMS if _unit(s, run, p1, unit, n))

        assert [tot(x, "begin_wip") for x in u] == [300000000, 250000000, 120000000, 40000000]
        assert [tot(x, "cogs_amt") for x in u] == [361762857, 0, 0, 0]
        assert [tot(x, "end_wip") for x in u] == [0, 299637143, 132840000, 52840000]
        assert _unit(s, run, p1, u[0], "재료비").cogs_rate == 1 and _unit(s, run, p1, u[0], "재료비").deliv_date == date(2026, 12, 15)
        assert _unit(s, run, p1, u[1], "재료비").cogs_rate == 0
        p2 = list(s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run, CoUnitCost.pjt_seq == case["p2"])))
        assert {r.unit_seq for r in p2} == {0}
        total = sum(int(r.direct_amt) for r in p2)
        assert total == 3000000 + 30000000 + 4000000 + 4000000  # 생산관리 15% + 용접WC 50% + 절단·조립WC 공수 전부
        assert sum(int(r.cogs_amt) for r in p2) == total and all(int(r.end_wip) == 0 for r in p2)


def test_rerun_tab2_same_result(db, case):  # 다시 돌려도 결과 행이 겹치지 않는다
    with system_ctx(), db() as s:
        before = s.scalars(select(CoCcCost).where(CoCcCost.run_seq == case["run"])).all()
        n_cc, n_pc, n_uc = len(before), len(s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == case["run"])).all()), \
            len(s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == case["run"])).all())
        compute(s)
        assert len(s.scalars(select(CoCcCost).where(CoCcCost.run_seq == case["run"])).all()) == n_cc
        assert len(s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == case["run"])).all()) == n_pc
        assert len(s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == case["run"])).all()) == n_uc


def test_unit_alloc_zero_basis_is_error(db):  # 7.6 기준값이 모두 0이면 조용히 넘기지 않는다
    from erp.modules.co.models import CoEnv

    with system_ctx(), db() as s:
        e = build(s)
        s.get(CoEnv, (1, "UNIT_ALLOC_DEFAULT")).env_value = "공수비율"
        s.flush()
        compute_until = [("T1_1_4_SUM_MAT", cpr._sum("자재")), ("T1_2_2_PRICE_MAT", cpr._price("자재")), ("T1_4_1_ACCT_SUM", cpr.run_acct_sum),
                         ("T1_4_2_PJT_SUM", cpr.run_pjt_sum), ("T1_4_3_BASIS_SUM", cpr.run_basis_sum), ("T2_2_1_CC_ALLOC", cc.run_cc_alloc),
                         ("T2_2_2_PJT_COST", cc.run_pjt_cost)]
        for code_, fn in compute_until:
            _run(fn, ck.step_ctx(s, code_))
        r = _run(cc.run_unit_alloc, ck.step_ctx(s, "T2_2_3_UNIT_ALLOC"))  # 1·2호기에 공수가 있어 공수비율로 나뉜다
        assert "프로젝트" in r.message
        p1 = e["p1"].pjt_seq
        run = ce.get_run(s, acc(s), ck.YM).run_seq
        alloc = [int(_unit(s, run, p1, x.unit_seq, "경비").alloc_amt or 0) if _unit(s, run, p1, x.unit_seq, "경비") else 0 for x in e["u"]]
        assert alloc[2:] == [0, 0] and sum(alloc) == 51200000 and alloc[0] == 30720000  # 600:400
        s.get(CoEnv, (1, "UNIT_ALLOC_DEFAULT")).env_value = "직접원가비율"
        for x in e["u"]:
            x.is_delivered = False
        s.execute(CoPjtCost.__table__.delete().where(CoPjtCost.unit_seq.is_not(None)))
        with pytest.raises(ce.StepError):
            _run(cc.run_unit_alloc, ck.step_ctx(s, "T2_2_3_UNIT_ALLOC"))
