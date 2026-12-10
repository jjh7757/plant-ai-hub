"""결산 탭 1 단계 (ERP 06 5.10절 탭 1, 7.1·7.2·7.3·7.10·7.11절, 4.5절 되쓰기·사용중지).

단계 처리 함수를 결산 실행 문맥(`closekit.step_ctx`)으로 직접 부른다. [결산처리] 전체 흐름은 끝에서 끝까지 테스트가 본다.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name

from erp.modules.ac.models import AcSlip, AcSlipRow
from erp.modules.co import check_services as chk
from erp.modules.co import close_engine as ce
from erp.modules.co import close_prep as cpr
from erp.modules.co.models import (CoAllocBasis, CoAllocBasisValue, CoCcCost, CoCostCenter, CoPjtCost, CoPjtStockPrice, CoUnitCost)
from erp.modules.lg.models import LgEtcInout, LgEtcInoutRow, LgStockLedger
from erp.modules.pj.models import PjMatOutRow

from tests.co import closekit as ck
from tests.co.costkit import acc, project, system_ctx


def _run(fn, ctx):
    with ctx.s.begin_nested():
        return fn(ctx)


def _stock(s, run_seq, item, pool):
    return s.get(CoPjtStockPrice, (run_seq, item.item_seq, pool))


def _pricing_case(s):
    """7.1절 계산 예: P1 강판. 기초 10t 15,000,000(앞 달 결과) + 구매입고 20t 31,200,000 + 공용에서 대체입고 5t(공용 당월 단가 1,480,000)
    → 1호기 16t, 2호기 12t 출고."""
    p, us = project(s, "TCL-P1")
    it = ck.mat_item(s, "TCL-SA516")
    prev = ck.prior_month(s)
    ck.ledger(s, "기초재고", it, 10, pjt=p.pjt_seq, unit=us[1].unit_seq, price=1500000, d=date(2026, 11, 2))  # 실물 재고(앞 달)
    s.add(CoPjtStockPrice(run_seq=prev.run_seq, item_seq=it.item_seq, pool_pjt_seq=p.pjt_seq, eval_method="프로젝트개별법", is_qty_only=False,
                          end_qty=Decimal(10), end_amt=15000000, unit_price=Decimal(1500000)))
    s.flush()
    ck.ledger(s, "구매입고", it, 16, pjt=p.pjt_seq, unit=us[0].unit_seq, price=1560000)
    ck.ledger(s, "구매입고", it, 4, pjt=p.pjt_seq, unit=us[1].unit_seq, price=1560000)
    ck.ledger(s, "구매입고", it, 10, price=1480000)  # 공용
    ck.transfer(s, it, 5, to_pjt=p.pjt_seq, to_unit=us[1].unit_seq)
    o1 = ck.pj_out(s, it, 16, p.pjt_seq, us[0].unit_seq, d=date(2026, 12, 12))
    o2 = ck.pj_out(s, it, 12, p.pjt_seq, us[1].unit_seq, d=date(2026, 12, 13))
    return p, us, it, o1, o2


# ------------------------------------------------------------------ 7.1 자재단가계산(프로젝트개별법)

def test_71_project_pool_price_example(db):  # 7.1 계산 예를 1원까지
    with system_ctx(), db() as s:
        p, us, it, o1, o2 = _pricing_case(s)
        ctx = ck.step_ctx(s, "T1_1_4_SUM_MAT")
        r = _run(cpr._sum("자재"), ctx)
        row = _stock(s, ctx.run.run_seq, it, p.pjt_seq)
        assert row.out_qty == Decimal(28) and row.out_amt == 0 and row.end_amt is None  # 단가계산 전: 수량만
        assert row.begin_amt == 15000000 and row.in_amt == 31200000 and "실적집계" in r.message
        r = _run(cpr._price("자재"), ck.step_ctx(s, "T1_2_2_PRICE_MAT"))
        assert r.message.startswith("단가계산이(가) 완료되었습니다")
        common = _stock(s, ctx.run.run_seq, it, 0)
        assert common.unit_price == Decimal("1480000") and common.trans_out_amt == 7400000 and common.end_qty == 5 and common.end_amt == 7400000
        row = _stock(s, ctx.run.run_seq, it, p.pjt_seq)
        assert row.trans_in_qty == 5 and row.trans_in_amt == 7400000
        assert row.unit_price == Decimal("1531428.5714")
        assert row.out_amt == 42880000 and row.end_qty == 7 and row.end_amt == 10720000
        assert row.eval_method == "프로젝트개별법" and common.eval_method == "월총평균"
        # 출고 행별: 반올림, 끝전은 마지막 행
        a1 = s.get(PjMatOutRow, o1)
        a2 = s.get(PjMatOutRow, o2)
        assert (a1.out_amt, a2.out_amt) == (24502857, 18377143)
        assert a1.out_price == Decimal("1531428.5714")
        led = {r_.src_seq: r_ for r_ in s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PJOUT", LgStockLedger.src_seq.in_([o1[0], o2[0]])))}
        assert led[o1[0]].amount == 24502857 and led[o2[0]].amount == 18377143  # 04 수불 되쓰기
        trf_in = s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "LGTRF", LgStockLedger.io_dir == 1, LgStockLedger.item_seq == it.item_seq)).one()
        assert trf_in.amount == 7400000


def test_71_rerun_same_result_and_cancel_clears_write_back(db):  # 다시 돌려도 같은 결과, 취소는 되쓰기를 빈 값으로
    with system_ctx(), db() as s:
        p, us, it, o1, o2 = _pricing_case(s)
        _run(cpr._sum("자재"), ck.step_ctx(s, "T1_1_4_SUM_MAT"))
        ctx = ck.step_ctx(s, "T1_2_2_PRICE_MAT")
        _run(cpr._price("자재"), ctx)
        _run(cpr._price("자재"), ctx)
        assert s.scalar(select(func.count()).select_from(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == ctx.run.run_seq)) == 2
        assert _stock(s, ctx.run.run_seq, it, p.pjt_seq).out_amt == 42880000
        _run(cpr._price_cancel("자재"), ctx)
        assert s.get(PjMatOutRow, o1).out_amt is None and s.get(PjMatOutRow, o1).out_price is None
        assert s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PJOUT", LgStockLedger.src_seq == o1[0])).one().amount is None
        row = _stock(s, ctx.run.run_seq, it, p.pjt_seq)
        assert row.out_amt == 0 and row.unit_price is None and row.out_qty == 28


def test_72_in_house_item_is_quantity_only(db):  # 7.2 사내제작 품목: 수량만, 금액을 채우지 않는다
    with system_ctx(), db() as s:
        p, us = project(s, "TCL-P2")
        it = ck.mat_item(s, "TCL-MOD", valued=False)
        ck.ledger(s, "생산입고", it, 2, pjt=p.pjt_seq, unit=us[0].unit_seq)
        o = ck.pj_out(s, it, 1, p.pjt_seq, us[0].unit_seq)
        _run(cpr._sum("자재"), ck.step_ctx(s, "T1_1_4_SUM_MAT"))
        ctx = ck.step_ctx(s, "T1_2_2_PRICE_MAT")
        _run(cpr._price("자재"), ctx)
        row = _stock(s, ctx.run.run_seq, it, p.pjt_seq)
        assert row.is_qty_only and row.prod_in_qty == 2 and row.out_qty == 1 and row.end_qty == 1
        assert row.out_amt is None and row.unit_price is None
        assert s.get(PjMatOutRow, o).out_amt in (None, 0)


def test_71_eval_method_must_be_project_specific(db):  # 3.2 평가법: 1차는 프로젝트개별법만 계산
    from erp.modules.co.models import CoEnv

    with system_ctx(), db() as s:
        s.get(CoEnv, (1, "MAT_EVAL_METHOD")).env_value = "선입선출법"
        with pytest.raises(ce.StepError):
            _run(cpr._price("자재"), ck.step_ctx(s, "T1_2_2_PRICE_MAT"))


def test_goods_steps_skip_without_target(db):  # 4.3 조건 단계는 대상이 없으면 건너뜀
    with system_ctx(), db() as s:
        r = _run(cpr._sum("제상품"), ck.step_ctx(s, "T1_1_4_SUM_GDS"))
        assert r.skipped and r.message == ce.MSG_SKIP
        r = _run(cpr._etc("자재"), ck.step_ctx(s, "T1_3_1_ETC_MAT"))
        assert r.skipped


# ------------------------------------------------------------------ 3-1) 기타입출고전표처리 (05 7.2절 5번)

def _etc_out(s, it, qty, *, kind="불량폐기", pjt=None):
    from erp.modules.da.models import DaDept

    dept = s.scalars(select(DaDept).where(DaDept.dept_cd == "D610")).one()
    d = LgEtcInout(etc_no=f"TCLETC{it.item_seq}", io_date=ck.D, io_dir=-1, etc_kind=code("6023", kind, session=s), use_dept_seq=dept.dept_seq,
                   biz_unit_seq=ck.wh(s).biz_unit_seq)
    s.add(d)
    s.flush()
    s.add(LgEtcInoutRow(etc_seq=d.etc_seq, serl=1, item_seq=it.item_seq, qty=Decimal(qty), wh_seq=ck.wh(s).wh_seq, pjt_seq=pjt,
                        biz_unit_seq=d.biz_unit_seq))
    s.flush()
    ck.ledger(s, "기타출고", it, qty, pjt=pjt, src=("LGETC", d.etc_seq, 1))
    return d


def test_etc_slip_made_approved_and_cancelled(db):  # 5.10 3-1): 전표 만들고 승인, 전표 키 되쓰기. 취소는 지우고 비운다
    with system_ctx(), db() as s:
        it = ck.mat_item(s, "TCL-ETC")
        ck.ledger(s, "구매입고", it, 10, price=1000)
        d = _etc_out(s, it, 3)
        _run(cpr._sum("자재"), ck.step_ctx(s, "T1_1_4_SUM_MAT"))
        _run(cpr._price("자재"), ck.step_ctx(s, "T1_2_2_PRICE_MAT"))
        assert s.get(LgEtcInoutRow, (d.etc_seq, 1)).amount == 3000
        ctx = ck.step_ctx(s, "T1_3_1_ETC_MAT")
        r = _run(cpr._etc("자재"), ctx)
        assert r.message.startswith("전표번호 : ") and r.message.endswith("(승인)")
        sl = s.get(AcSlip, s.get(LgEtcInout, d.etc_seq).slip_seq)
        assert sl.is_approved and sl.origin_kind == cpr.ETC_ORIGIN and sl.acct_date == date(2026, 12, 31)
        rows = list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq).order_by(AcSlipRow.serl)))
        assert sum(x.dr_amt for x in rows) == 3000 and sum(x.cr_amt for x in rows) == 3000
        assert ce.later_slips(s, ctx.run, "T1_2_2_PRICE_MAT")  # 7.11 앞 단계 재처리를 막는 판정
        _run(cpr._etc("자재"), ctx)  # 다시 돌리면 지우고 다시 만든다(전표 하나)
        assert s.scalar(select(func.count()).select_from(AcSlip).where(AcSlip.origin_kind == cpr.ETC_ORIGIN, AcSlip.origin_seq == d.etc_seq)) == 1
        _run(cpr._etc_cancel("자재"), ctx)
        assert s.get(LgEtcInout, d.etc_seq).slip_seq is None
        assert s.scalar(select(func.count()).select_from(AcSlip).where(AcSlip.origin_kind == cpr.ETC_ORIGIN)) == 0


# ------------------------------------------------------------------ 4-1) 회계실적 집계 (7.3절)

def test_73_destinations(db):  # 7.3 ① 호기 ② 프로젝트·활동센터 ③ 코스트센터
    with system_ctx(), db() as s:
        p, us = project(s, "TCL-P3")
        act = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == p.pjt_seq)).one()
        wc = ck.cc_by_code(s, "WC150")
        ck.cost_slip(s, "T-73-1", [("52500", 50000000, act.cc_seq, p.pjt_seq, None), ("51200", 1200000, act.cc_seq, None, None),
                                   ("50300", 40000000, wc.cc_seq, None, None), ("51600", 8000000, wc.cc_seq, None, None),
                                   ("51800", 6000000, wc.cc_seq, None, None), ("52400", 700, wc.cc_seq, None, us[0].unit_seq)])
        ck.cost_slip(s, "T-73-2", [("50300", 999, wc.cc_seq, None, None)], approved=False)  # 미승인은 빠진다
        ctx = ck.step_ctx(s, "T1_4_1_ACCT_SUM")
        r = _run(cpr.run_acct_sum, ctx)
        rows = list(s.scalars(select(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq)))
        own = {(x.cc_seq, x.pjt_seq, x.unit_seq): 0 for x in rows}
        for x in rows:
            own[(x.cc_seq, x.pjt_seq, x.unit_seq)] += int(x.amt)
        assert own[(act.cc_seq, p.pjt_seq, None)] == 51200000  # 둘 다 P1 공통(활동센터·원가항목 프로젝트)
        assert own[(wc.cc_seq, None, None)] == 54000000  # 용접WC 자체발생
        assert own[(wc.cc_seq, p.pjt_seq, us[0].unit_seq)] == 700  # 원가항목 호기 → 호기 직접
        assert all(x.is_pjt == (x.pjt_seq is not None) for x in rows)
        # 처리결과에는 금액을 넣지 않는다(금액 권한 없는 사용자에게 보이므로, 8절). 건수만
        assert all(code_name(x.amt_kind) == "자체발생" for x in rows) and f"{len(rows)}건" in r.message and "원" not in r.message
        _run(cpr.run_acct_sum, ctx)  # 다시 돌려도 겹치지 않는다
        assert s.scalar(select(func.count()).select_from(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq)) == len(rows)


# ------------------------------------------------------------------ 4-2)·4-3) 프로젝트실적집계·배부기준 집계

def test_pjt_sum_and_basis_sum(db):  # 4.2 자재출고 재료비, 3.6 자동 배부기준(수기 값은 남긴다)
    with system_ctx(), db() as s:
        p, us, it, o1, o2 = _pricing_case(s)
        _run(cpr._sum("자재"), ck.step_ctx(s, "T1_1_4_SUM_MAT"))
        _run(cpr._price("자재"), ck.step_ctx(s, "T1_2_2_PRICE_MAT"))
        ctx = ck.step_ctx(s, "T1_4_2_PJT_SUM")
        _run(cpr.run_pjt_sum, ctx)
        got = {x.unit_seq: int(x.amt) for x in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq))}
        assert got == {us[0].unit_seq: 24502857, us[1].unit_seq: 18377143}
        assert {code_name(x.cost_elem) for x in s.scalars(select(CoPjtCost))} == {"재료비"}
        ck.labor(s, "WC150", p.pjt_seq, us[0].unit_seq, 600)
        ck.labor(s, "WC150", p.pjt_seq, us[1].unit_seq, 400)
        labor_basis = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one()
        s.add(CoAllocBasisValue(acc_unit_seq=acc(s), yyyymm=ck.YM, basis_seq=labor_basis.basis_seq, target_kind=code("8007", "코스트센터", session=s),
                                to_cc_seq=1, basis_value=Decimal(7), is_manual=True))
        s.flush()
        b = ck.step_ctx(s, "T1_4_3_BASIS_SUM")
        _run(cpr.run_basis_sum, b)
        _run(cpr.run_basis_sum, b)
        vals = list(s.scalars(select(CoAllocBasisValue).where(CoAllocBasisValue.basis_seq == labor_basis.basis_seq, CoAllocBasisValue.yyyymm == ck.YM)))
        auto = {(v.from_cc_seq, v.unit_seq): v.basis_value for v in vals if not v.is_manual}
        wc = ck.cc_by_code(s, "WC150").cc_seq
        assert auto == {(wc, us[0].unit_seq): Decimal(600), (wc, us[1].unit_seq): Decimal(400)}
        assert sum(1 for v in vals if v.is_manual) == 1  # 수기 값은 지우거나 덮지 않는다
        direct = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 직접비")).one()
        dv = {v.unit_seq: v.basis_value for v in s.scalars(select(CoAllocBasisValue).where(CoAllocBasisValue.basis_seq == direct.basis_seq))}
        assert dv == {us[0].unit_seq: Decimal(24502857), us[1].unit_seq: Decimal(18377143)}


# ------------------------------------------------------------------ 1-1) 결산 전 데이터 체크 (7.10절)

def test_710_precheck_errors_then_ok(db):
    with system_ctx(), db() as s:
        ctx = ck.step_ctx(s, "T1_1_1_PRECHECK")
        with pytest.raises(ce.StepError) as e:
            _run(cpr.run_precheck, ctx)
        assert "업무마감 5종" in e.value.message and "프로젝트마감" in e.value.message
        ck.close_month(s)
        wc = ck.cc_by_code(s, "WC150")
        ck.cost_slip(s, "T-710-1", [("50300", 100, None, None, None)], d=date(2026, 12, 5))  # 코스트센터 없는 비용 행 → 오류
        rows = {r["check_code"]: r for r in chk.run_checks(s, acc(s), ck.YM, chk.PRE)}
        assert rows["PRE_BIZ_CLOSE"]["result"] == "정상" and rows["PRE_NO_CC"]["result"] == "오류"
        s.get(AcSlipRow, (s.scalars(select(AcSlip).where(AcSlip.slip_no == "T-710-1")).one().slip_seq, 1)).cc_seq = wc.cc_seq
        s.flush()
        r = _run(cpr.run_precheck, ctx)
        assert r.message.startswith("오류 0건")
        unreg = {x["check_code"]: x for x in chk.run_checks(s, acc(s), ck.YM, chk.PRE)}["PRE_UNREG_CC"]
        assert unreg["result"] == "경고" and "용접" in unreg["detail"]  # 배부방법이 없는 간접 코스트센터에 비용 → 경고


# ------------------------------------------------------------------ 1-3) 원가계산시작처리 (7.11절, 4.5절)

def test_start_requires_previous_month_closed(db):  # 7.11 달 순서대로, 전월이 마감돼야
    with system_ctx(), db() as s:
        ck.prior_month(s, closed=False)
        with pytest.raises(ce.StepError) as e:
            _run(cpr.run_start, ck.step_ctx(s, "T1_1_3_START"))
        assert "202611" in e.value.message


def test_start_clears_results_and_sets_running(db):  # 4.3 진행중, 7.11 이전 결과 지움
    from erp.modules.pj.models import PjProject

    with system_ctx(), db() as s:
        ck.restart_at(s)  # 원가 재시작월 = 202612: 전월 없이 시작한다(7.11절)
        ctx = ck.step_ctx(s, "T1_1_3_START")
        p, us = project(s, "TCL-P4", status="완료")
        p.done_date = date(2026, 10, 31)
        s.add(CoUnitCost(run_seq=ctx.run.run_seq, yyyymm=ck.YM, pjt_seq=p.pjt_seq, unit_seq=0, cost_elem=code("8003", "재료비", session=s), direct_amt=5))
        s.flush()
        r = _run(cpr.run_start, ctx)
        assert code_name(ctx.run.status) == "진행중" and ctx.run.started_at is not None
        assert s.scalar(select(func.count()).select_from(CoUnitCost).where(CoUnitCost.run_seq == ctx.run.run_seq)) == 0
        act = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == p.pjt_seq)).one()
        assert not act.use_yn and "사용중지 1개" in r.message  # 4.5 전월 이전 완료 + 재공 0 → 사용중지
        s.scalars(select(PjProject).where(PjProject.pjt_seq == p.pjt_seq)).one().status_cd = code("7003", "확정", session=s)  # 완료취소
        r = _run(cpr.run_start, ctx)
        assert act.use_yn and "재사용 1개" in r.message
