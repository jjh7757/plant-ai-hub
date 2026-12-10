"""결산 탭 1 `원가계산준비(마감 및 집계)`의 단계 처리 (ERP 06 5.10절 탭 1, 4.5·7.1~7.3·7.10·7.11절).

단계마다 `close_engine.register_step`으로 등록한다. 처리는 그 단계의 이전 결과를 먼저 지우고 다시 만든다(다시 돌려도 같은 결과).
단가계산 본문은 `close_price.py`, 체크 항목은 `check_services.py`에 있다.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import delete, select

from plant_common.codes import code, code_name

from ..ac.models import AcAccount, AcSlip, AcSlipRow
from ..da.models import DaItem, DaItemAsset
from ..lg import services as lg
from ..lg.models import LgEtcInout, LgEtcInoutRow, LgStockLedger
from . import check_services as chk
from . import close_price as cp
from .close_data import (CostAcctMap, activity_centers, biz_units_of, budget_accts, cost_centers, dept_cost_centers, labor_hours)
from .close_engine import (MSG_SKIP, START_CODE, StepContext, StepError, StepResult, later_slips, prior_run, register_slip_probe,
                           register_step, slip_block_message, status_code)
from .master_services import prev_ym, restart_ym
from .models import (CoAllocBasis, CoAllocBasisValue, CoCcCost, CoClose, CoCogsSlip, CoCostCenter, CoPjtCost, CoPjtStockPrice, CoUnitCost)

ETC_ORIGIN = "COETC"  # 기타입출고전표의 원천 종류(05 `ac_slip.origin_kind`, 10자). 원천 키는 `lg_etc_inout.etc_seq` [자체]
ETC_SLIP_TYPE = "기타입출고전표_자재"  # 05 3.5절. 상품용 유형은 05 seed에 없어 같은 유형을 쓴다(보고)


# ------------------------------------------------------------------ 1-1) 결산 전 데이터 체크 (7.10절)

def run_precheck(ctx: StepContext) -> StepResult:
    rows = chk.run_checks(ctx.s, ctx.acc_unit_seq, ctx.yyyymm, chk.PRE)
    errs = [r for r in rows if r["result"] == "오류"]
    warns = [r for r in rows if r["result"] == "경고"]
    if errs:
        raise StepError("결산 전 데이터 체크 오류 " + "; ".join(f"{r['check_name']} {r['count']}건" for r in errs)
                        + ". 결산데이터체크조회에서 내용을 보십시오.")
    return StepResult(f"오류 0건, 경고 {len(warns)}건" + (f"({', '.join(r['check_name'] for r in warns)})" if warns else "") + ".")


# ------------------------------------------------------------------ 1-2) 수불마감 처리 (04 7.10절)

def _ledger_close(kind: str):
    def fn(ctx: StepContext) -> StepResult:
        if kind == lg.CLOSE_KIND_GOODS and not _has_ledger(ctx, kind):
            return StepResult(MSG_SKIP, skipped=True)
        res = lg.close_ledger(ctx.s, acc_unit_seq=ctx.acc_unit_seq, ym=ctx.yyyymm, close_kind=kind)
        return StepResult("이미 수불마감되어 있습니다." if res.already else f"수불마감 처리했습니다(사업단위 {len(res.biz_units)}개).")
    return fn


def _has_ledger(ctx: StepContext, kind: str) -> bool:
    biz = biz_units_of(ctx.s, ctx.acc_unit_seq)
    items = set(ctx.s.scalars(select(LgStockLedger.item_seq).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == ctx.yyyymm)))
    return any(lg.item_close_kind(ctx.s, i) == kind for i in items)


# ------------------------------------------------------------------ 1-3) 원가계산시작처리 (7.11절, 4.5절 사용중지)

def clear_results(ctx: StepContext) -> None:
    """그 달의 계산 결과를 지운다(7.11절: `co_cc_cost`, `co_pjt_stock_price`, `co_pjt_cost`, `co_unit_cost`, `co_cogs_slip`).
    자동 집계 배부기준값도 지우고(수기 값은 남긴다), 단가 되쓰기를 빈 값으로 되돌린다."""
    s, rs = ctx.s, ctx.run.run_seq
    for kind in (cp.MAT, cp.GDS):
        cp.clear_write_back(ctx, kind)
    for m in (CoCcCost, CoPjtStockPrice, CoPjtCost, CoUnitCost, CoCogsSlip):
        s.execute(delete(m).where(m.run_seq == rs))
    s.execute(delete(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == ctx.acc_unit_seq, CoAllocBasisValue.yyyymm == ctx.yyyymm,
                                              CoAllocBasisValue.is_manual.is_(False)))
    s.flush()


def run_start(ctx: StepContext) -> StepResult:
    s = ctx.s
    prev = prior_run(s, ctx.acc_unit_seq, ctx.yyyymm)
    rs = restart_ym(s)
    if ctx.yyyymm > rs:  # 7.11절: 달 순서대로. 재시작월 뒤의 달은 전월 실행과 전월 마감이 있어야 한다(재시작월은 전월 없이 시작)
        pk = prev_ym(ctx.yyyymm)
        if prev is None or prev.yyyymm != pk:
            last = f"(마지막 결산 {prev.yyyymm})" if prev is not None else ""
            raise StepError(f"전월({pk}) 결산이 없습니다{last}. 결산은 원가 재시작월({rs})부터 달 순서대로 합니다.")
        c = s.get(CoClose, (ctx.acc_unit_seq, pk, ctx.run.close_kind))
        if not (c and c.is_closed):
            raise StepError(f"전월({pk}) 프로젝트 제조원가가 마감되지 않아 원가계산을 시작할 수 없습니다.")
    found = later_slips(s, ctx.run, START_CODE)
    if found:
        raise StepError(slip_block_message(found))
    clear_results(ctx)
    stopped, reused = _activity_center_use(ctx, prev)
    run = ctx.run
    if code_name(run.status, session=s) in ("미실행", "완료"):
        run.status = status_code(s, "진행중")
    if run.started_at is None:
        from plant_common import clock

        run.started_at = clock.now()
    s.flush()
    return StepResult(f"이전 계산 결과를 지우고 원가계산을 시작했습니다(활동센터 사용중지 {stopped}개, 재사용 {reused}개).")


def _activity_center_use(ctx: StepContext, prev) -> tuple[int, int]:
    """4.5절 사용중지: 전월 이전에 완료·중단된 프로젝트 중 전월 기말재공이 0인 것의 활동센터를 사용중지하고,
    완료취소·중단취소된 프로젝트의 활동센터는 다시 사용으로 바꾼다."""
    from ..pj.models import PjProject

    s = ctx.s
    kind = code("8002", "프로젝트", session=s)
    wip: dict[int, int] = defaultdict(int)
    if prev is not None:
        for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == prev.run_seq)):
            wip[u.pjt_seq] += int(u.end_wip or 0)
    biz = set(biz_units_of(s, ctx.acc_unit_seq))
    stopped = reused = 0
    for cc in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == kind, CoCostCenter.src_pjt_seq.is_not(None))):
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == cc.src_pjt_seq, PjProject.is_current.is_(True))).first()
        if p is None or p.biz_unit_seq not in biz:
            continue
        done = code_name(p.status_cd, session=s) in ("완료", "중단")
        if done and p.done_date is not None and p.done_date < ctx.first_day and wip[p.pjt_seq] == 0:
            if cc.use_yn:
                cc.use_yn, stopped = False, stopped + 1
        elif not done and not cc.use_yn:
            cc.use_yn, reused = True, reused + 1
    s.flush()
    return stopped, reused


def cancel_start(ctx: StepContext) -> None:
    clear_results(ctx)


# ------------------------------------------------------------------ 1-4) 실적집계 · 2-1)·2-2) 단가계산 (7.1·7.2절)

def _sum(kind: str):
    def fn(ctx: StepContext) -> StepResult:
        cp.check_methods(ctx, kind)
        pools = cp.build_pools(ctx, kind)
        if kind == cp.GDS and not pools:
            cp.delete_rows(ctx, kind)
            return StepResult(MSG_SKIP, skipped=True)
        n = cp.write_rows(ctx, kind, pools, priced=False)
        return StepResult(f"실적집계가 완료되었습니다(단가 풀 {n}개)." if n else "집계할 수불이 없습니다.")
    return fn


def _sum_cancel(kind: str):
    def fn(ctx: StepContext) -> None:
        cp.delete_rows(ctx, kind)
    return fn


def _price(kind: str):
    def fn(ctx: StepContext) -> StepResult:
        cp.check_methods(ctx, kind)
        pools = cp.build_pools(ctx, kind)
        if kind == cp.GDS and not pools:
            return StepResult(MSG_SKIP, skipped=True)
        cp.clear_write_back(ctx, kind)
        cp.price_pools(pools)
        n = cp.write_rows(ctx, kind, pools, priced=True)
        w = cp.write_back(ctx, pools)
        return StepResult(f"단가계산이(가) 완료되었습니다(단가 풀 {n}개, 수불 되쓰기 {w}행).")
    return fn


def _price_cancel(kind: str):
    def fn(ctx: StepContext) -> None:
        cp.clear_write_back(ctx, kind)
        rows = list(ctx.s.scalars(select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == ctx.run.run_seq)))
        for r in rows:
            if lg.item_close_kind(ctx.s, r.item_seq) != kind or r.is_qty_only:
                continue
            r.out_amt = r.other_out_amt = r.trans_out_amt = r.trans_in_amt = 0
            r.unit_price = r.end_amt = r.rounding_amt = None
        ctx.s.flush()
    return fn


# ------------------------------------------------------------------ 3-1)·3-2) 기타입출고전표처리 (05 7.2절 5번)

def _etc_docs(ctx: StepContext, kind: str) -> list[tuple[LgEtcInout, list[LgEtcInoutRow]]]:
    """그 달 기타출고 문서. 자재 단계는 자재 품목 행이 하나라도 있는 문서, 상품 단계는 제상품 행만 있는 문서(한 문서 = 전표 하나)."""
    s = ctx.s
    docs = list(s.scalars(select(LgEtcInout).where(LgEtcInout.io_dir == -1, LgEtcInout.biz_unit_seq.in_(biz_units_of(s, ctx.acc_unit_seq) or [-1]),
                                                   LgEtcInout.io_date >= ctx.first_day, LgEtcInout.io_date <= ctx.last_day)
                          .order_by(LgEtcInout.etc_no)))
    out = []
    for d in docs:
        rows = list(s.scalars(select(LgEtcInoutRow).where(LgEtcInoutRow.etc_seq == d.etc_seq).order_by(LgEtcInoutRow.serl)))
        kinds = {lg.item_close_kind(s, r.item_seq) for r in rows}
        if (kind == cp.MAT and cp.MAT in kinds) or (kind == cp.GDS and cp.MAT not in kinds and cp.GDS in kinds):
            out.append((d, rows))
    return out


def _etc_slip_nos(kind: str):
    def probe(s, run) -> list[str]:
        ctx = StepContext(s=s, run=run, acc_unit_seq=run.acc_unit_seq, yyyymm=run.yyyymm, company_seq=1, user_seq=None, step=None)
        nos = []
        for d, _rows in _etc_docs(ctx, kind):
            sl = s.get(AcSlip, d.slip_seq) if d.slip_seq else None
            if sl is not None and sl.origin_kind == ETC_ORIGIN:
                nos.append(sl.slip_no)
        return nos
    return probe


def _remove_etc_slip(ctx: StepContext, d: LgEtcInout) -> None:
    from ..ac import services as ac

    sl = ctx.s.get(AcSlip, d.slip_seq) if d.slip_seq else None
    if sl is not None and sl.origin_kind == ETC_ORIGIN:
        if sl.is_approved:
            ac.cancel_slip_approval(ctx.s, sl.slip_seq, user_seq=ctx.user_seq)
        res = ac.delete_auto_slip(ctx.s, sl.slip_seq, origin_kind=ETC_ORIGIN, origin_seq=d.etc_seq, user_seq=ctx.user_seq)
        if not res.ok:
            raise StepError(f"기타출고 {d.etc_no}의 전표 {res.slip_no}를 지울 수 없습니다: {res.reason}")
    if d.slip_seq is not None:
        lg.set_etc_slip(ctx.s, etc_seq=d.etc_seq, slip_seq=None)


def _etc(kind: str):
    def fn(ctx: StepContext) -> StepResult:
        from ..ac import services as ac
        from ..lg.etc_services import kind_account

        s = ctx.s
        docs = _etc_docs(ctx, kind)
        made = []
        for d, rows in docs:
            _remove_etc_slip(ctx, d)
            lines = []
            for r in rows:
                it = s.get(DaItem, r.item_seq)
                if not (it and it.is_valued and it.is_stock):
                    continue
                if r.amount is None:
                    raise StepError(f"기타출고 {d.etc_no}-{r.serl}에 출고금액이 없습니다. 단가계산을 먼저 하십시오.")
                if int(r.amount) == 0:
                    continue
                acct = kind_account(s, d.etc_kind)
                if acct is None:
                    raise StepError(f"기타출고구분 '{code_name(d.etc_kind, session=s)}'의 처리계정이 비어 있습니다(04 6023 추가 열).")
                lines.append(ac.AutoSlipLine(amounts={"COST": int(r.amount)}, acct_seq=acct, item_seq=r.item_seq, use_dept_seq=d.use_dept_seq,
                                             cc_seq=d.cc_seq, pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, origin_serl=r.serl,
                                             summary_vars={"원천일": d.io_date.isoformat(), "입출고구분": code_name(d.etc_kind, session=s) or "기타출고"}))
            if not lines:
                continue
            req = ac.AutoSlipRequest(slip_type=ETC_SLIP_TYPE, acc_unit_seq=ctx.acc_unit_seq, acct_date=ctx.last_day, origin_kind=ETC_ORIGIN,
                                     origin_seq=d.etc_seq, lines=lines, biz_unit_seq=d.biz_unit_seq, remark=f"기타출고 {d.etc_no} 원가 결산")
            res = ac.create_auto_slip(s, req, user_seq=ctx.user_seq)
            if not res.is_approved:
                ac.approve_slip(s, res.slip_seq, user_seq=ctx.user_seq, approve_date=ctx.last_day)
            lg.set_etc_slip(s, etc_seq=d.etc_seq, slip_seq=res.slip_seq)
            made.append(res.slip_no)
        if not made:
            return StepResult(MSG_SKIP, skipped=True)
        return StepResult(f"전표번호 : {', '.join(made[:3])}{' 외' if len(made) > 3 else ''} (승인)")
    return fn


def _etc_cancel(kind: str):
    def fn(ctx: StepContext) -> None:
        for d, _rows in _etc_docs(ctx, kind):
            _remove_etc_slip(ctx, d)
    return fn


# ------------------------------------------------------------------ 4-1) 회계실적 집계 (7.3절)

def run_acct_sum(ctx: StepContext) -> StepResult:
    """승인된 원가 범위 전표 행을 코스트센터 × 원가계정 × 프로젝트 × 호기로 모아 `co_cc_cost` 자체발생 행으로 둔다.

    행선지(7.3절): ① 원가항목 = 호기 → 그 호기 ② 원가항목 = 프로젝트 또는 코스트센터가 프로젝트 활동센터 → 그 프로젝트 공통
    (둘 다 `is_pjt = 1`, `pjt_seq`·`unit_seq`, 배부를 타지 않는다) ③ 그 밖 → 코스트센터 자체발생(배부를 탄다).
    """
    from ..pj.models import PjUnit

    s = ctx.s
    kind = code("8006", "자체발생", session=s)
    s.execute(delete(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind == kind))
    amap, act, ccs = CostAcctMap(s), activity_centers(s), cost_centers(s, ctx.acc_unit_seq)
    groups: dict[tuple, int] = defaultdict(int)
    errs: list[str] = []
    for r, sl, a in chk.cost_rows(s, ctx.acc_unit_seq, ctx.yyyymm):
        ca = amap.find(r.acct_seq, r.cost_type or a.cost_type)
        if ca is None:
            errs.append(f"{sl.slip_no}-{r.serl}: 계정 {a.acct_name}의 원가계정이 없습니다")
            continue
        pjt, unit = r.pjt_seq, r.unit_seq
        if unit is not None:
            u = s.get(PjUnit, unit)
            pjt = u.pjt_seq if u else pjt
        cc = r.cc_seq
        if pjt is None and cc is not None and cc in ccs and ccs[cc].pjt_seq:
            pjt = ccs[cc].pjt_seq
        if cc is None:
            cc = act.get(pjt) if pjt else None
            if cc is None:
                errs.append(f"{sl.slip_no}-{r.serl}: 코스트센터가 없습니다")
                continue
        groups[(cc, ca.cost_acct_seq, pjt, unit if pjt else None)] += int(r.dr_amt or 0) - int(r.cr_amt or 0)
    if errs:
        raise StepError("회계실적을 집계할 수 없습니다: " + "; ".join(errs[:5]) + (f" 외 {len(errs) - 5}건" if len(errs) > 5 else ""))
    n = 0
    for (cc, ca, pjt, unit), amt in sorted(groups.items(), key=lambda kv: tuple(x or 0 for x in kv[0])):
        if amt == 0:
            continue
        s.add(CoCcCost(run_seq=ctx.run.run_seq, cc_seq=cc, cost_acct_seq=ca, amt_kind=kind, pjt_seq=pjt, unit_seq=unit, amt=amt, is_pjt=pjt is not None))
        n += 1
    s.flush()
    # 처리결과에는 건수만(금액은 금액 권한이 있어야 보이는 조회화면의 금액 칸에서 본다, 8절)
    return StepResult(f"회계실적 {n}건을 집계했습니다.")


def cancel_acct_sum(ctx: StepContext) -> None:
    ctx.s.execute(delete(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind == code("8006", "자체발생", session=ctx.s)))


# ------------------------------------------------------------------ 4-2) 프로젝트실적집계 (4.2절 자재 출고, 7.5절 재료비)

def mat_out_rows(ctx: StepContext) -> list[LgStockLedger]:
    biz = biz_units_of(ctx.s, ctx.acc_unit_seq)
    return list(ctx.s.scalars(select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == ctx.yyyymm,
                                                          LgStockLedger.src_kind == "PJOUT", LgStockLedger.io_dir == -1,
                                                          LgStockLedger.pjt_seq.is_not(None), LgStockLedger.is_valued.is_(True))
                              .order_by(LgStockLedger.ledger_seq)))


def run_pjt_sum(ctx: StepContext) -> StepResult:
    """단가가 정해진 프로젝트 출고 금액을 재료비(`co_pjt_cost` 원천 자재출고)로 모은다. 재료비 계정은 품목자산분류의 재료비 처리계정."""
    s = ctx.s
    src = code("8013", "자재출고", session=s)
    s.execute(delete(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind == src))
    amap, bmap = CostAcctMap(s), budget_accts(s)
    groups: dict[tuple, int] = defaultdict(int)
    for r in mat_out_rows(ctx):
        it = s.get(DaItem, r.item_seq)
        asset = s.get(DaItemAsset, it.asset_seq) if it and it.asset_seq else None
        if r.amount is None:
            raise StepError(f"프로젝트출고(원장 {r.ledger_seq}, 품목 {it.item_no if it else r.item_seq})의 출고금액이 없습니다. 단가계산을 먼저 하십시오.")
        if asset is None or not asset.material_acc_seq:
            raise StepError(f"품목자산분류 '{asset.asset_name if asset else '-'}'의 재료비 계정이 비어 있습니다(품목 {it.item_no if it else r.item_seq}).")
        a = s.get(AcAccount, asset.material_acc_seq)
        ca = amap.find(a.acct_seq, a.cost_type)
        if ca is None:
            raise StepError(f"재료비 계정 {a.acct_name}의 원가계정이 없습니다.")
        groups[(r.pjt_seq, r.unit_seq, ca.cost_acct_seq)] += int(r.amount)
    for (pjt, unit, ca), amt in sorted(groups.items(), key=lambda kv: tuple(x or 0 for x in kv[0])):
        c = amap.by_seq[ca]
        s.add(CoPjtCost(run_seq=ctx.run.run_seq, yyyymm=ctx.yyyymm, is_provisional=False, pjt_seq=pjt, unit_seq=unit, budget_acct_seq=bmap.get(c.acct_seq),
                        cost_elem=c.cost_elem, cost_acct_seq=ca, src_kind=src, amt=amt))
    labor = labor_hours(s, ctx.acc_unit_seq, ctx.yyyymm, ctx.first_day, ctx.last_day)
    hours = sum((x.hours for x in labor), Decimal(0))
    s.flush()
    return StepResult(f"프로젝트 재료비 {len(groups)}건({len({k[0] for k in groups})}개 프로젝트), 공수 {hours.normalize():f}시간을 집계했습니다.")


def cancel_pjt_sum(ctx: StepContext) -> None:
    ctx.s.execute(delete(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind == code("8013", "자재출고", session=ctx.s)))


# ------------------------------------------------------------------ 4-3) 배부기준 집계 (3.6절 자동계산 기준)

def run_basis_sum(ctx: StepContext) -> StepResult:
    """자동계산 + 프로젝트배부사용 기준의 값을 `co_alloc_basis_value`(수기 아님)로 만든다. 수기 값(`is_manual`)은 지우거나 덮지 않는다."""
    s = ctx.s
    s.execute(delete(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == ctx.acc_unit_seq, CoAllocBasisValue.yyyymm == ctx.yyyymm,
                                              CoAllocBasisValue.is_manual.is_(False)))
    act = activity_centers(s)
    tk = {k: code("8007", k, session=s) for k in ("코스트센터", "프로젝트", "호기")}
    counts = {}
    for b in s.scalars(select(CoAllocBasis).where(CoAllocBasis.is_auto.is_(True), CoAllocBasis.use_pjt.is_(True)).order_by(CoAllocBasis.sort_no)):
        fn = BASIS_SOURCES.get(b.basis_source or "")
        if fn is None:
            raise StepError(f"배부기준 '{b.basis_name}'의 배부기준원천 '{b.basis_source}'을 집계하는 처리가 없습니다.")
        vals: dict[tuple, Decimal] = defaultdict(Decimal)
        for from_cc, target, to_cc, pjt, unit, v in fn(ctx):
            vals[(from_cc, target, to_cc, pjt, unit)] += Decimal(v)
        n = 0
        for (from_cc, target, to_cc, pjt, unit), v in sorted(vals.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            if v == 0:
                continue
            if target != "코스트센터":
                to_cc = act.get(pjt)
                if to_cc is None:
                    raise StepError(f"프로젝트 {pjt}에 활동센터가 없어 배부기준 '{b.basis_name}'의 받는 대상을 정할 수 없습니다.")
            s.add(CoAllocBasisValue(acc_unit_seq=ctx.acc_unit_seq, yyyymm=ctx.yyyymm, basis_seq=b.basis_seq, from_cc_seq=from_cc,
                                    target_kind=tk[target], to_cc_seq=to_cc, pjt_seq=pjt, unit_seq=unit, basis_value=v, is_manual=False,
                                    run_seq=ctx.run.run_seq))
            n += 1
        counts[b.basis_name] = n
    s.flush()
    return StepResult("배부기준 집계: " + ", ".join(f"{k} {v}건" for k, v in counts.items()) + ".")


def cancel_basis_sum(ctx: StepContext) -> None:
    ctx.s.execute(delete(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == ctx.acc_unit_seq, CoAllocBasisValue.yyyymm == ctx.yyyymm,
                                                  CoAllocBasisValue.is_manual.is_(False)))


def _target(pjt, unit) -> str:
    return "호기" if unit else "프로젝트"


def _basis_labor(ctx: StepContext):
    """프로젝트 공수: 보내는 코스트센터(공수의 워크센터·근무부서) × 프로젝트·호기. 코스트센터를 못 찾은 공수는 빠진다(결산 전 체크 경고)."""
    for r in labor_hours(ctx.s, ctx.acc_unit_seq, ctx.yyyymm, ctx.first_day, ctx.last_day):
        if r.from_cc is not None:
            yield r.from_cc, _target(r.pjt_seq, r.unit_seq), None, r.pjt_seq, r.unit_seq, r.hours


def _basis_direct(ctx: StepContext):
    """프로젝트 직접비: 당월 자재출고 금액 + 직접 전표(원가항목 프로젝트·호기). 보내는 코스트센터와 상관없는 공통 값."""
    s = ctx.s
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind == code("8013", "자재출고", session=s))):
        yield None, _target(r.pjt_seq, r.unit_seq), None, r.pjt_seq, r.unit_seq, int(r.amt or 0)
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind == code("8006", "자체발생", session=s),
                                              CoCcCost.pjt_seq.is_not(None))):
        yield None, _target(r.pjt_seq, r.unit_seq), None, r.pjt_seq, r.unit_seq, int(r.amt or 0)


def _basis_sales(ctx: StepContext):
    """프로젝트 매출액: 그 달 승인 전표의 매출액 계정(원가관리계정유형 매출액) 행 중 프로젝트가 있는 것(대변 − 차변)."""
    s = ctx.s
    kind = code("3010", "매출액", session=s)
    q = (select(AcSlipRow).join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
         .where(AcSlip.acc_unit_seq == ctx.acc_unit_seq, AcSlip.is_approved.is_(True), AcSlip.acct_date >= ctx.first_day,
                AcSlip.acct_date <= ctx.last_day, AcAccount.cost_acct_kind == kind, AcSlipRow.pjt_seq.is_not(None)))
    for r in s.scalars(q):
        yield None, _target(r.pjt_seq, r.unit_seq), None, r.pjt_seq, r.unit_seq, int(r.cr_amt or 0) - int(r.dr_amt or 0)


def _basis_headcount(ctx: StepContext):
    """인원수: 부서 코스트센터의 그 달 말 재직 인원(입사일 ≤ 말일, 퇴사일 없음 또는 말일 뒤)."""
    from ..hr.models import HrEmp

    ccs = cost_centers(ctx.s, ctx.acc_unit_seq)
    for dept, cc in dept_cost_centers(ctx.s).items():
        if cc not in ccs or not ccs[cc].use_yn:
            continue
        n = 0
        for e in ctx.s.scalars(select(HrEmp).where(HrEmp.dept_seq == dept)):
            if (e.join_date is None or e.join_date <= ctx.last_day) and (e.retire_date is None or e.retire_date > ctx.last_day):
                n += 1
        if n:
            yield None, "코스트센터", cc, None, None, n


BASIS_SOURCES = {"PJT_LABOR": _basis_labor, "PJT_DIRECT": _basis_direct, "PJT_SALES": _basis_sales, "HEADCOUNT": _basis_headcount}


# ------------------------------------------------------------------ 등록

register_step("T1_1_1_PRECHECK", run_precheck)
register_step("T1_1_2_LEDGER_MAT", _ledger_close(lg.CLOSE_KIND_MATERIAL))
register_step("T1_1_2_LEDGER_GDS", _ledger_close(lg.CLOSE_KIND_GOODS))
register_step("T1_1_3_START", run_start, cancel_start)
register_step("T1_1_4_SUM_MAT", _sum(cp.MAT), _sum_cancel(cp.MAT))
register_step("T1_1_4_SUM_GDS", _sum(cp.GDS), _sum_cancel(cp.GDS))
register_step("T1_2_1_PRICE_GDS", _price(cp.GDS), _price_cancel(cp.GDS))
register_step("T1_2_2_PRICE_MAT", _price(cp.MAT), _price_cancel(cp.MAT))
register_step("T1_3_1_ETC_MAT", _etc(cp.MAT), _etc_cancel(cp.MAT))
register_step("T1_3_2_ETC_GDS", _etc(cp.GDS), _etc_cancel(cp.GDS))
register_slip_probe("T1_3_1_ETC_MAT", _etc_slip_nos(cp.MAT))
register_slip_probe("T1_3_2_ETC_GDS", _etc_slip_nos(cp.GDS))
register_step("T1_4_1_ACCT_SUM", run_acct_sum, cancel_acct_sum)
register_step("T1_4_2_PJT_SUM", run_pjt_sum, cancel_pjt_sum)
register_step("T1_4_3_BASIS_SUM", run_basis_sum, cancel_basis_sum)

