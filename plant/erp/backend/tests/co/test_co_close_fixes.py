"""첫째 묶음 결산 실행에서 고친 것 (ERP 06 7.4·7.7·7.10·7.11절, 5.10절 재처리, 8절 금액 권한).

- 7.11 달 순서: 실행 행을 만들기 전에 막기, 원가계산시작처리의 전월 실행·마감.
- 동시 실행 막기(처리 중 표시), 단계 기록의 변경 이력.
- 7.11 마지막 항목: 결산 중 수불마감·프로젝트마감 취소 → 결산 전 데이터 체크부터 다시.
- 7.7: 호기관리를 하지 않는 프로젝트는 프로젝트 단위(거래명세서 출고), 출고취소의 반대 금액, 조용히 빠지는 금액은 오류.
- 7.4: 배부하지 못한 금액은 차액으로 남아 배부내역조회·결산 후 체크가 잡는다. 2-1-2는 값을 지우지 않는다.
- 7.10: 제조 범위 비용이 프로젝트 분류 밖 코스트센터에 걸린 것, 자료가 있는 사용중지 사업단위의 프로젝트마감.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict

from erp.modules.co import check_services as chk
from erp.modules.co import close_calc as cc
from erp.modules.co import close_engine as ce
from erp.modules.co import close_post as cpo
from erp.modules.co import close_prep as cpr
from erp.modules.co import close_slip as cs
from erp.modules.co import sum_report_services as srs
from erp.modules.co.models import (CoAllocBasis, CoAllocBasisValue, CoAllocMethod, CoAllocMethodRow, CoCloseRun, CoCloseStep, CoCostCenter,
                                   CoPjtCost, CoUnitCost)
from erp.modules.da.models import DaBizUnit
from erp.modules.pj.models import PjType, SlPjtInvoice, SlPjtInvoiceRow
from erp.modules.sy.models import SyDataChangeLog

from tests.co import closekit as ck
from tests.co.costkit import acc, biz_unit, cost_acct, project, system_ctx

YM = ck.YM


def _run(fn, ctx):
    with ctx.s.begin_nested():
        return fn(ctx)


def _next_ym() -> str:
    d = clock.today().replace(day=28) + timedelta(days=10)
    return d.strftime("%Y%m")


# ------------------------------------------------------------------ 7.11 달 순서

def test_711_month_order_blocks_before_creating_run(db):
    with system_ctx(), db() as s:
        a = acc(s)
        ck.restart_at(s, YM)
        for ym, word in (("202611", "재시작월"), (_next_ym(), "오지 않은")):
            with pytest.raises(Conflict) as e:
                ce.execute(s, acc_unit_seq=a, yyyymm=ym, codes=["T1_1_1_PRECHECK"], user_seq=1)
            assert word in e.value.message
        with pytest.raises(Conflict):
            ce.execute(s, acc_unit_seq=99999, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        ck.restart_at(s, "202601")
        ce.ensure_run(s, a, YM)  # 202612 실행이 있는데 한 번도 돌리지 않은 202611을 끼워 넣으면 막는다
        with pytest.raises(Conflict) as e:
            ce.execute(s, acc_unit_seq=a, yyyymm="202611", codes=["T1_1_1_PRECHECK"], user_seq=1)
        assert "202612" in e.value.message
        assert s.scalar(select(func.count()).select_from(CoCloseRun).where(CoCloseRun.yyyymm != YM)) == 0  # 실행 행이 남지 않는다


def test_711_start_needs_previous_run_after_restart_month(db):
    with system_ctx(), db() as s:
        with pytest.raises(ce.StepError) as e:  # 재시작월(202601) 뒤인데 전월 실행이 없다
            _run(cpr.run_start, ck.step_ctx(s, "T1_1_3_START"))
        assert "202611" in e.value.message and "재시작월" in e.value.message
        ck.restart_at(s, YM)  # 재시작월 그 달은 전월 없이 시작한다
        r = _run(cpr.run_start, ck.step_ctx(s, "T1_1_3_START"))
        assert "원가계산을 시작" in r.message


# ------------------------------------------------------------------ 동시 실행, 변경 이력

def test_concurrent_run_is_409_and_stale_marker_expires(db):
    with system_ctx(), db() as s:
        a = acc(s)
        ck.restart_at(s, YM)
        run = ce.ensure_run(s, a, YM)
        run.locked_at, run.locked_by = clock.now(), 99  # 다른 사용자가 처리 중
        s.flush()
        with pytest.raises(Conflict) as e:
            ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        assert e.value.message == ce.MSG_BUSY
        with pytest.raises(Conflict):
            ce.cancel(s, acc_unit_seq=a, yyyymm=YM, from_code="T1_1_1_PRECHECK", user_seq=1)
        run.locked_at = clock.now() - timedelta(minutes=ce.LOCK_EXPIRE_MIN + 1)  # 실행이 죽어 남은 표시는 만료
        s.flush()
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        assert r["error"] is not None  # 처리는 됐다(업무마감 안 됨 오류가 기록된다)
        assert run.locked_at is None and run.locked_by is None  # 끝나면 표시를 비운다


def test_step_records_keep_change_log(db):  # 단계 기록이 같은 키로 덮여도 누가 언제 했는지 남는다
    with system_ctx(), db() as s:
        a = acc(s)
        ck.restart_at(s, YM)
        ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        s.commit()
    with db() as s:
        n = s.scalar(select(func.count()).select_from(SyDataChangeLog).where(SyDataChangeLog.table_name == "co_close_step"))
        assert n >= 2
        assert s.scalar(select(func.count()).select_from(SyDataChangeLog).where(SyDataChangeLog.table_name == "co_close_run")) >= 1


# ------------------------------------------------------------------ 7.11 결산 중 선행 마감 취소

def _done_run(s) -> CoCloseRun:
    run = ce.ensure_run(s, acc(s), YM)
    for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq)):
        r.is_done = True
    run.status = ce.status_code(s, "완료")
    s.flush()
    return run


def test_711_reopen_ledger_marks_stale(db):
    from erp.modules.lg import services as lg

    with system_ctx(), db() as s:
        ck.close_month(s)
        run = _done_run(s)
        lg.reopen_ledger(s, acc_unit_seq=acc(s), ym=YM, close_kind=lg.CLOSE_KIND_MATERIAL)
        steps = {r.step_code: r for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq))}
        assert not any(r.is_done for r in steps.values())
        assert code_name(run.status) == "진행중"  # 미실행으로 되돌리지 않는다
        assert "수불마감 취소" in steps["T1_1_1_PRECHECK"].result_msg


def test_711_project_close_cancel_marks_stale(db):
    from erp.modules.pj import master_services as pms

    with system_ctx(), db() as s:
        ck.close_month(s)
        run = _done_run(s)
        pms.set_project_close(s, biz_unit(s).biz_unit_seq, YM, is_closed=False, is_mh_closed=True)
        assert code_name(run.status) == "진행중"
        pre = s.get(CoCloseStep, (run.run_seq, "T1_1_1_PRECHECK"))
        assert not pre.is_done and "프로젝트마감 취소" in pre.result_msg


# ------------------------------------------------------------------ 7.7 매출원가계상

def _cost(s, run, p, amt, *, unit=None, elem="경비", acct="(제)지급수수료(제조)"):
    s.add(CoPjtCost(run_seq=run.run_seq, yyyymm=run.yyyymm, is_provisional=False, pjt_seq=p.pjt_seq, unit_seq=unit, cost_elem=code("8003", elem),
                    cost_acct_seq=cost_acct(s, acct).cost_acct_seq, src_kind=code("8013", "직접전표"), amt=amt))
    s.flush()


def _ship(s, p, d: date):
    inv = SlPjtInvoice(inv_no=f"TINV{p.pjt_seq:05d}", inv_date=d, is_shipped=True, biz_unit_seq=biz_unit(s).biz_unit_seq)
    s.add(inv)
    s.flush()
    s.add(SlPjtInvoiceRow(inv_seq=inv.inv_seq, serl=1, pjt_seq=p.pjt_seq))
    s.flush()


def _ucost(s, run, p, unit=0) -> tuple[int, int]:
    rows = list(s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq, CoUnitCost.pjt_seq == p.pjt_seq, CoUnitCost.unit_seq == unit)))
    return sum(int(r.cogs_amt or 0) for r in rows), sum(int(r.end_wip or 0) for r in rows)


def test_77_unmanaged_project_uses_project_shipment(db):  # 호기관리를 하지 않는 프로젝트: 그 달 거래명세서 출고가 있으면 호기 0이 매출원가
    with system_ctx(), db() as s:
        p, _ = project(s, "TFX-NOUNIT", units=0)
        ctx = ck.step_ctx(s, "T2_2_3_UNIT_ALLOC")
        _cost(s, ctx.run, p, 1000)
        _run(cc.run_unit_alloc, ctx)
        assert _ucost(s, ctx.run, p) == (0, 1000)  # 출고 없음 → 재공
        _ship(s, p, date(2026, 12, 18))
        _run(cc.run_unit_alloc, ctx)
        assert _ucost(s, ctx.run, p) == (1000, 0)


def test_77_cancelled_delivery_reverses_next_month(db):  # 출고취소: 앞 달 매출원가를 반대 금액으로, 재공 복원, 매출원가전표도 반대
    with system_ctx(), db() as s:
        p, us = project(s, "TFX-REV", units=2)
        s.get(PjType, p.type_seq).unit_mgmt_yn = True
        prev = ck.prior_month(s)
        s.add(CoUnitCost(run_seq=prev.run_seq, yyyymm="202611", pjt_seq=p.pjt_seq, unit_seq=us[0].unit_seq, cost_elem=code("8003", "재료비"),
                         begin_wip=0, direct_amt=500, alloc_amt=0, cogs_rate=1, cogs_amt=500, end_wip=0))
        us[0].is_delivered = False  # 11월에 납품 → 12월에 출고취소(02가 납품 표시를 푼다)
        ctx = ck.step_ctx(s, "T2_2_3_UNIT_ALLOC")
        _run(cc.run_unit_alloc, ctx)
        assert _ucost(s, ctx.run, p, us[0].unit_seq) == (-500, 500)
        sctx = ck.step_ctx(s, "T2_3_3_SLIP_COGS")
        _run(cs._step(cs.COGS), sctx)
        sl = cs.slip_of(s, sctx.run, cs.COGS)
        from erp.modules.ac.models import AcAccount, AcSlipRow

        j = {(s.get(AcAccount, r.acct_seq).acct_code, int(r.dr_amt), int(r.cr_amt)) for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq))}
        assert j == {("45500", 0, 500), ("16900", 500, 0)}  # 매출원가 차감, 재공 복원
        _run(cc.run_unit_alloc, ck.step_ctx(s, "T2_2_3_UNIT_ALLOC"))  # 다시 돌려도 한 번만 되돌린다
        assert _ucost(s, ctx.run, p, us[0].unit_seq) == (-500, 500)


def test_silently_dropped_amounts_are_errors(db):  # 호기 목록에 없는 호기, 원가요소를 알 수 없는 행 → 단계 오류
    with system_ctx(), db() as s:
        p, us = project(s, "TFX-DROP1", units=1)
        q, qs = project(s, "TFX-DROP2", units=1)
        ctx = ck.step_ctx(s, "T2_2_3_UNIT_ALLOC")
        _cost(s, ctx.run, p, 100, unit=qs[0].unit_seq)
        with pytest.raises(ce.StepError) as e:
            _run(cc.run_unit_alloc, ctx)
        assert "호기가 아닌 호기" in e.value.message
        for x in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq)):
            s.delete(x)
        s.flush()
        s.add(CoPjtCost(run_seq=ctx.run.run_seq, yyyymm=YM, is_provisional=False, pjt_seq=p.pjt_seq, cost_elem="9999999",
                        cost_acct_seq=cost_acct(s, "(제)지급수수료(제조)").cost_acct_seq, src_kind=code("8013", "직접전표"), amt=100))
        s.flush()
        with pytest.raises(ce.StepError) as e:
            _run(cc.run_unit_alloc, ctx)
        assert "원가요소" in e.value.message


# ------------------------------------------------------------------ 7.4 배부 차액, 5.10 2-1-2 재처리

def test_74_unallocated_amount_is_diff_and_post_check_error(db):  # 직접원가법인데 받는 쪽에 같은 계정 발생액이 없다 → 차액
    with system_ctx(), db() as s:
        ck.restart_at(s, YM)
        d610 = ck.cc_by_code(s, "D610")
        ck.cost_slip(s, "T-FX-74", [("50300", 1000, d610.cc_seq, None, None)])
        m = CoAllocMethod(acc_unit_seq=acc(s), yyyymm=YM, scope=code("8004", "PJT"), step_no=1, alloc_name="FX 직접원가", method=code("8008", "직접원가법"),
                          sort_no=1)
        s.add(m)
        s.flush()
        s.add(CoAllocMethodRow(method_seq=m.method_seq, serl=1, from_cc_seq=d610.cc_seq, to_scope=code("8009", "분류전체")))
        s.flush()
        _run(cpr.run_acct_sum, ck.step_ctx(s, "T1_4_1_ACCT_SUM"))
        ctx = ck.step_ctx(s, "T2_2_1_CC_ALLOC")
        r = _run(cc.run_cc_alloc, ctx)
        assert "배부하지 못한" in r.message and "원" not in r.message.replace("원가계정", "")  # 금액은 문구에 넣지 않는다(8절)
        assert cpo.alloc_left(s, ctx.run) == [(d610.cc_seq, cost_acct(s, "(제)급여(제조)").cost_acct_seq, 1000)]
        top = {x["from_cc_seq"]: x for x in srs.alloc_top_rows(s, acc(s), YM, "N1")}
        assert top[d610.cc_seq]["diff_amt"] == 1000 and top[d610.cc_seq]["alloc_amt"] == 0  # 배부내역조회 위 시트의 차액
        assert {x["check_code"]: x for x in chk.run_checks(s, acc(s), YM, chk.POST)}["POST_ALLOC_DIFF"]["result"] == "오류"


def test_basis_filter_keeps_values(db):  # 5.10 재처리: 2-1-2는 값을 지우지 않는다(배부방법을 바꾸고 탭 2만 다시 돌려도 배부된다)
    with system_ctx(), db() as s:
        ck.restart_at(s, YM)
        p, us = project(s, "TFX-BAS", units=1)
        ck.labor(s, "WC150", p.pjt_seq, us[0].unit_seq, 10)
        _run(cpr.run_basis_sum, ck.step_ctx(s, "T1_4_3_BASIS_SUM"))
        before = s.scalar(select(func.count()).select_from(CoAllocBasisValue).where(CoAllocBasisValue.yyyymm == YM, CoAllocBasisValue.is_manual.is_(False)))
        r = _run(cc.run_basis_filter, ck.step_ctx(s, "T2_1_2_BASIS"))
        after = s.scalar(select(func.count()).select_from(CoAllocBasisValue).where(CoAllocBasisValue.yyyymm == YM, CoAllocBasisValue.is_manual.is_(False)))
        assert before == after > 0 and r.message.startswith("쓰는 배부기준")
        labor = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one()
        assert s.scalar(select(func.count()).select_from(CoAllocBasisValue).where(CoAllocBasisValue.basis_seq == labor.basis_seq)) >= 1


# ------------------------------------------------------------------ 7.10 결산 전 체크 보탬

def test_710_mfg_cost_on_non_project_class_center_is_error(db):
    with system_ctx(), db() as s:
        gen = s.scalars(select(CoCostCenter).where(CoCostCenter.cc_class == code("8001", "일반관리"), CoCostCenter.src_pjt_seq.is_(None))
                        .order_by(CoCostCenter.cc_code)).first()
        ck.cost_slip(s, "T-FX-CLS", [("50300", 700, gen.cc_seq, None, None)])
        row = {x["check_code"]: x for x in chk.run_checks(s, acc(s), YM, chk.PRE)}["PRE_CC_CLASS"]
        assert row["result"] == "오류" and gen.cc_name in row["detail"]


def test_710_project_close_checks_inactive_biz_unit_with_data(db):
    with system_ctx(), db() as s:
        ck.close_month(s)
        bu = DaBizUnit(biz_unit_cd="TFXOLD", biz_unit_name="사용중지 사업단위", acc_unit_seq=acc(s), use_yn=False)
        s.add(bu)
        s.flush()
        sl = ck.cost_slip(s, "T-FX-BU", [("50300", 10, ck.cc_by_code(s, "WC150").cc_seq, None, None)])
        sl.biz_unit_seq = bu.biz_unit_seq
        s.flush()
        row = {x["check_code"]: x for x in chk.run_checks(s, acc(s), YM, chk.PRE)}["PRE_PJT_CLOSE"]
        assert row["result"] == "오류" and "TFXOLD" in row["detail"]


def test_messages_have_no_amounts(db):  # 8절: 처리결과 문구에는 금액을 넣지 않는다
    with system_ctx(), db() as s:
        ck.restart_at(s, YM)
        ck.cost_slip(s, "T-FX-MSG", [("50300", 123456, ck.cc_by_code(s, "WC150").cc_seq, None, None)])
        r1 = _run(cpr.run_acct_sum, ck.step_ctx(s, "T1_4_1_ACCT_SUM"))
        r2 = _run(cc.run_cc_cost, ck.step_ctx(s, "T2_1_1_CC_COST"))
        assert all("123,456" not in r.message and "123456" not in r.message for r in (r1, r2))
