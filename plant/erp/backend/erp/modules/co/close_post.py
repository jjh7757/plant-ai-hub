"""결산 탭 2의 4. 결산 후 데이터 체크 (ERP 06 7.10절 결산 후 항목, 5.10절 단계 4-1), 4.3절 완료, 5.17절 결산데이터체크조회).

체크 항목은 `check_services.register_check("결산 후", …)`로 등록해 결산데이터체크조회가 그대로 보인다. 읽기만 하고 그때그때 계산한다.
단계 4-1)은 오류가 하나라도 있으면 단계 오류로 끝나고, 없으면 예산 대비 실적의 원가 단계 값(7.9절)을 채운 뒤 결산 실행을 완료로 둔다.

| 코드 | 체크항목(7.10절) | 무엇과 무엇을 | 수준 |
|---|---|---|---|
| POST_WIP | 재공품 계정 잔액 = 프로젝트재공현황 합 | 원가전표대체계정 `프로젝트 재공품계정`의 승인 전표 누계(말일까지) ↔ `co_unit_cost.end_wip` 합 | 오류 |
| POST_COGS | 당월 제품매출원가 계정 = 프로젝트 매출원가 합 | `프로젝트 매출원가계정`의 그 달 승인 전표 ↔ `co_unit_cost.cogs_amt` 합 | 오류 |
| POST_INV | 원재료·부재료·상품 계정 잔액 = 단가계산 기말금액 합 | 단가 풀 품목의 품목자산분류 재고 계정 잔액(승인 누계) ↔ `co_pjt_stock_price.end_amt` 합 | 오류 |
| POST_STOCK | (보탬) 단가계산 기말금액 = 수불 원장 재고금액 | 풀마다 `co_pjt_stock_price.end_amt` ↔ 04 수불 원장 금액 누계 | 오류 |
| POST_FS_DIFF | 재무/원가계정별 차이금액 = 0 | 재무/원가계정별금액비교조회와 같은 계산(원가 범위 계정 승인 전표 ↔ `co_cc_cost` 자체발생) | 오류 |
| POST_ALLOC_DIFF | 프로젝트공통·간접 코스트센터의 배부 차액 = 0 | 코스트센터 × 원가계정마다 자체발생 + 배부받음 ↔ 배부함 | 오류 |
| POST_PJT_SLIP | (보탬) 프로젝트 원가 합 = 프로젝트원가전표 | `co_pjt_cost` 합 ↔ 프로젝트원가전표의 재공품 차변 | 오류 |
| POST_UNIT_COGS | 납품한 호기인데 매출원가가 0, 또는 매출원가인데 납품이 없는 호기 | 02 `pj_unit` 납품 ↔ `co_unit_cost.cogs_amt` (매출액 발생시 유형) | 오류 |
| POST_PROGRESS | 진행률이 100%를 넘은 프로젝트 | 진행률매출여부 과목의 원가 누계 ↔ 확정 최종 차수 예산 | 경고 |
| POST_UNIT_SALES | 당월 납품 호기인데 같은 달 매출 전표가 없는 호기 | 02 `pj_unit` 납품일 ↔ 05 승인 전표의 수익 계정 행(그 호기) | 경고 |

내용(`detail`)에는 이름·건수만 넣고 금액은 금액 칸(`diff_amt`, 금액 권한)에만 둔다(8절).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name

from ..ac.models import AcAccount, AcSlip, AcSlipRow
from . import check_services as chk
from .check_services import POST, CheckOutcome, register_check
from .close_data import cost_centers
from .close_engine import StepContext, StepError, StepResult, get_run, mark_run_complete, register_step
from .master_services import month_end
from .models import CoCcCost, CoCloseRun, CoPjtCost, CoPjtStockPrice, CoSlipAcct, CoUnitCost


def _run(s: Session, acc: int, ym: str) -> CoCloseRun | None:
    return get_run(s, acc, ym)


def _first(ym: str) -> date:
    return date(int(ym[:4]), int(ym[4:]), 1)


def _acct(s: Session, item_code: str) -> int | None:
    r = s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == item_code, CoSlipAcct.use_yn.is_(True))).first()
    return r.acct_seq if r else None


def _balance(s: Session, acc: int, acct_seq: int, *, frm: date | None, to: date) -> int:
    """승인 전표의 차변 − 대변(회계일 `frm`~`to`, `frm`이 없으면 처음부터)."""
    q = (select(func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0))
         .join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq)
         .where(AcSlip.acc_unit_seq == acc, AcSlip.is_approved.is_(True), AcSlipRow.acct_seq == acct_seq, AcSlip.acct_date <= to))
    if frm is not None:
        q = q.where(AcSlip.acct_date >= frm)
    dr, cr = s.execute(q).one()
    return int(dr) - int(cr)


def _no_acct(name: str) -> CheckOutcome:
    return CheckOutcome(1, detail=f"원가전표대체계정 '{name}'이(가) 없어 대조할 수 없습니다.")


def _no_run() -> CheckOutcome:
    return CheckOutcome(1, detail="결산 실행이 없습니다.")


def _diff(diff: int, what: str) -> CheckOutcome:
    return CheckOutcome(1 if diff else 0, diff_amt=diff, detail=what if diff else None)


# ------------------------------------------------------------------ 항목

def _wip(s: Session, acc: int, ym: str) -> CheckOutcome:
    run, a = _run(s, acc, ym), _acct(s, "프로젝트 재공품계정")
    if run is None:
        return _no_run()
    if a is None:
        return _no_acct("프로젝트 재공품계정")
    wip = int(s.scalar(select(func.coalesce(func.sum(CoUnitCost.end_wip), 0)).where(CoUnitCost.run_seq == run.run_seq)) or 0)
    return _diff(_balance(s, acc, a, frm=None, to=month_end(ym)) - wip, "재공품 계정 잔액과 프로젝트재공현황 합이 다릅니다(재무 − 원가).")


def _cogs(s: Session, acc: int, ym: str) -> CheckOutcome:
    run, a = _run(s, acc, ym), _acct(s, "프로젝트 매출원가계정")
    if run is None:
        return _no_run()
    if a is None:
        return _no_acct("프로젝트 매출원가계정")
    cogs = int(s.scalar(select(func.coalesce(func.sum(CoUnitCost.cogs_amt), 0)).where(CoUnitCost.run_seq == run.run_seq)) or 0)
    return _diff(_balance(s, acc, a, frm=_first(ym), to=month_end(ym)) - cogs, "당월 제품매출원가 계정과 프로젝트 매출원가 합이 다릅니다(재무 − 원가).")


def _valued_pools(s: Session, run: CoCloseRun) -> list[CoPjtStockPrice]:
    return [r for r in s.scalars(select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == run.run_seq)) if not r.is_qty_only]


def _inv(s: Session, acc: int, ym: str) -> CheckOutcome:
    """원재료·부재료·상품: 단가 풀 품목의 품목자산분류 재고 계정(재공품 계정은 뺀다) 잔액 합 ↔ 단가계산 기말금액 합."""
    from ..da.models import DaItem, DaItemAsset

    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    pools = _valued_pools(s, run)
    wip = _acct(s, "프로젝트 재공품계정")
    accts: set[int] = set()
    for item_seq in {p.item_seq for p in pools}:
        it = s.get(DaItem, item_seq)
        asset = s.get(DaItemAsset, it.asset_seq) if it and it.asset_seq else None
        if asset is None or not asset.inv_acc_seq:
            return CheckOutcome(1, detail=f"품목 {it.item_no if it else item_seq}의 품목자산분류 재고 계정이 없습니다.")
        if asset.inv_acc_seq != wip:
            accts.add(asset.inv_acc_seq)
    end = sum(int(p.end_amt or 0) for p in pools)
    gl = sum(_balance(s, acc, a, frm=None, to=month_end(ym)) for a in accts)
    names = ", ".join(sorted(s.get(AcAccount, a).acct_name for a in accts))
    return _diff(gl - end, f"재고 계정({names}) 잔액과 단가계산 기말금액 합이 다릅니다(재무 − 원가).")


def _stock(s: Session, acc: int, ym: str) -> CheckOutcome:
    """단가 풀마다 기말금액 ↔ 수불 원장 금액 누계(프로젝트재고금액상세조회의 C − D와 같은 대조)."""
    from .sum_report_services import _ledger_stock

    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    pools = _valued_pools(s, run)
    led = _ledger_stock(s, acc, ym, {(p.item_seq, p.pool_pjt_seq or 0) for p in pools})
    bad, diff = [], 0
    for p in pools:
        amt = int((led.get((p.item_seq, p.pool_pjt_seq or 0)) or (0, 0))[1] or 0)
        d = amt - int(p.end_amt or 0)
        if d:
            bad.append(f"품목 {p.item_seq}/{p.pool_pjt_seq or '공용'}")
            diff += d
    return CheckOutcome(len(bad), diff_amt=diff if bad else 0, detail=chk._list(bad))


def _fs_diff(s: Session, acc: int, ym: str) -> CheckOutcome:
    from .cost_report_services import compare_account_rows

    rows = [r for r in compare_account_rows(s, acc_unit_seq=acc, yyyymm=ym) if r["diff_amt"]]
    return CheckOutcome(len(rows), diff_amt=sum(r["diff_amt"] for r in rows), detail=chk._list(r["acct_name"] for r in rows),
                        jump_cond={"acc_unit_seq": acc, "yyyymm": ym})


def fs_diff_amount(s: Session, acc: int, ym: str) -> int:
    """재무/원가 차이금액(마감 조건, 5.15절 ②): 계정마다의 차이 절대값 합. 0이어야 마감된다."""
    from .cost_report_services import compare_account_rows

    return sum(abs(int(r["diff_amt"])) for r in compare_account_rows(s, acc_unit_seq=acc, yyyymm=ym))


def alloc_left(s: Session, run: CoCloseRun) -> list[tuple[int, int, int]]:
    """배부 차액(7.4절): 프로젝트공통·간접 코스트센터 × 원가계정마다 (자체발생 + 배부받음) − 배부함 ≠ 0인 것 `(cc, 원가계정, 차액)`."""
    from .alloc_services import SENDER_CLASS

    k = {n: code("8006", n, session=s) for n in ("자체발생", "배부받음", "배부함")}
    ccs = cost_centers(s, run.acc_unit_seq)
    senders = {c for c, i in ccs.items() if i.cls in SENDER_CLASS.values()}
    left: dict[tuple[int, int], int] = defaultdict(int)
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == run.run_seq, CoCcCost.cc_seq.in_(senders or {-1}))):
        if r.amt_kind == k["배부함"]:
            left[(r.cc_seq, r.cost_acct_seq)] -= int(r.amt or 0)
        elif r.pjt_seq is None:  # 자체발생·배부받음 가운데 프로젝트로 바로 간 것은 배부 대상이 아니다
            left[(r.cc_seq, r.cost_acct_seq)] += int(r.amt or 0)
    return [(c, a, v) for (c, a), v in sorted(left.items()) if v]


def _alloc_diff(s: Session, acc: int, ym: str) -> CheckOutcome:
    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    rows = alloc_left(s, run)
    ccs = cost_centers(s, acc)
    names = sorted({ccs[c].cc_name if c in ccs else str(c) for c, _a, _v in rows})
    return CheckOutcome(len(rows), diff_amt=sum(v for _c, _a, v in rows) if rows else 0, detail=chk._list(names),
                        jump_cond={"acc_unit_seq": acc, "yyyymm": ym})


def _pjt_slip(s: Session, acc: int, ym: str) -> CheckOutcome:
    from .close_slip import PJT, slip_of

    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    cost = int(s.scalar(select(func.coalesce(func.sum(CoPjtCost.amt), 0)).where(CoPjtCost.run_seq == run.run_seq,
                                                                                CoPjtCost.is_provisional.is_(False))) or 0)
    sl = slip_of(s, run, PJT)
    slipped = 0
    if sl is not None and sl.is_approved:
        wip = _acct(s, "프로젝트 재공품계정")
        slipped = sum(int(r.dr_amt or 0) - int(r.cr_amt or 0) for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq,
                                                                                                         AcSlipRow.acct_seq == wip)))
    return _diff(slipped - cost, "프로젝트원가전표(승인)의 재공품 금액과 프로젝트 원가 합이 다릅니다(전표 − 원가).")


def _unit_cogs(s: Session, acc: int, ym: str) -> CheckOutcome:
    """매출액 발생시 유형의 호기: 이 달 납품했는데 매출원가가 0이거나, 납품하지 않았는데 매출원가가 있는(양수) 호기. 출고취소의 반대 금액(음수)은 정상."""
    from ..pj.models import PjProject, PjType, PjUnit

    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    first, last = _first(ym), month_end(ym)
    cogs: dict[int, int] = defaultdict(int)
    pjts: set[int] = set()
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq)):
        pjts.add(r.pjt_seq)
        if r.unit_seq:
            cogs[r.unit_seq] += int(r.cogs_amt or 0)
    bad = []
    for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(pjts or {-1}), PjProject.is_current.is_(True))):
        t = s.get(PjType, p.type_seq)
        point = (code_name(t.cogs_point_cd, session=s) if t and t.cogs_point_cd else None) or "매출액 발생시"
        if point == "매월" or not (t.unit_mgmt_yn if t else True):
            continue
        for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)):
            delivered_now = bool(u.is_delivered and u.deliv_date and first <= u.deliv_date <= last)
            if (delivered_now and cogs.get(u.unit_seq, 0) == 0) or (not u.is_delivered and cogs.get(u.unit_seq, 0) > 0):
                bad.append(f"{p.pjt_no} {u.unit_name or u.unit_seq}")
    return CheckOutcome(len(bad), detail=chk._list(bad))


def _progress(s: Session, acc: int, ym: str) -> CheckOutcome:
    """진행률 = 진행률매출여부 예산과목의 원가 누계 ÷ 그 과목들의 확정 최종 차수 예산(7.8절 식). 100%를 넘으면 경고."""
    from ..pj import services as pj
    from ..pj.models import PjBudgetAcct, PjProject

    run = _run(s, acc, ym)
    if run is None:
        return _no_run()
    prog = {a.budget_acct_seq for a in s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.progress_sales_yn.is_(True)))}
    if not prog:
        return CheckOutcome(0)
    pjts = set(s.scalars(select(CoPjtCost.pjt_seq).where(CoPjtCost.run_seq == run.run_seq).distinct()))
    bad = []
    for pjt in sorted(pjts):
        conf = pj.confirmed_budget_amounts(s, pjt)
        budget = sum(v for k, v in ((conf or {}).get("rows") or {}).items() if k in prog)
        if budget <= 0:
            continue
        cum = int(s.scalar(select(func.coalesce(func.sum(CoPjtCost.amt), 0)).where(
            CoPjtCost.pjt_seq == pjt, CoPjtCost.is_provisional.is_(False), CoPjtCost.run_seq.is_not(None), CoPjtCost.yyyymm <= ym,
            CoPjtCost.budget_acct_seq.in_(prog))) or 0)
        if cum > budget:
            p = pj.current_project(s, pjt)
            bad.append(p.pjt_no if p else str(pjt))
    return CheckOutcome(len(bad), detail=chk._list(bad))


def _unit_sales(s: Session, acc: int, ym: str) -> CheckOutcome:
    """당월 납품한 호기인데 같은 달 승인된 매출 전표(수익 계정 행, 그 호기)가 없는 호기 [자체, 7.7절 02 요청]."""
    from ..pj.models import PjProject, PjUnit
    from .close_data import biz_units_of

    first, last = _first(ym), month_end(ym)
    biz = biz_units_of(s, acc) or [-1]
    rev = code("3009", "수익", session=s)
    sold = set(s.scalars(select(AcSlipRow.unit_seq).join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq)
                         .join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
                         .where(AcSlip.acc_unit_seq == acc, AcSlip.is_approved.is_(True), AcSlip.acct_date >= first, AcSlip.acct_date <= last,
                                AcAccount.acct_class == rev, AcSlipRow.unit_seq.is_not(None))))
    bad = []
    q = (select(PjUnit, PjProject).join(PjProject, (PjProject.pjt_seq == PjUnit.pjt_seq) & PjProject.is_current.is_(True))
         .where(PjProject.biz_unit_seq.in_(biz), PjUnit.is_delivered.is_(True), PjUnit.deliv_date >= first, PjUnit.deliv_date <= last))
    for u, p in s.execute(q):
        if u.unit_seq not in sold:
            bad.append(f"{p.pjt_no} {u.unit_name or u.unit_seq}")
    return CheckOutcome(len(bad), detail=chk._list(bad), jump_cond={"acc_unit_seq": acc, "acct_date_from": first.isoformat(),
                                                                     "acct_date_to": last.isoformat()})


register_check(POST, "POST_WIP", "재공품 계정 잔액 = 프로젝트재공현황 합", "오류", _wip, "FrmWCOPjtWipList")
register_check(POST, "POST_COGS", "당월 제품매출원가 계정 = 프로젝트 매출원가 합", "오류", _cogs, "FrmWCOPjtCogsList")
register_check(POST, "POST_INV", "원재료·부재료·상품 계정 잔액 = 단가계산 기말금액 합", "오류", _inv, "FrmWCOPjtStockList")
register_check(POST, "POST_STOCK", "단가계산 기말금액 = 수불 원장 재고금액", "오류", _stock, "FrmWCOPjtStockList")
register_check(POST, "POST_FS_DIFF", "재무/원가계정별 차이금액 = 0", "오류", _fs_diff, "FrmWCOFsCompareList")
register_check(POST, "POST_ALLOC_DIFF", "프로젝트공통·간접 코스트센터의 배부 차액 = 0", "오류", _alloc_diff, "FrmWCOAllocList")
register_check(POST, "POST_PJT_SLIP", "프로젝트 원가 합 = 프로젝트원가전표", "오류", _pjt_slip, "FrmWACSlipList")
register_check(POST, "POST_UNIT_COGS", "납품한 호기인데 매출원가 0, 또는 매출원가인데 납품이 없는 호기", "오류", _unit_cogs, "FrmWCOPjtCogsList")
register_check(POST, "POST_PROGRESS", "진행률이 100%를 넘은 프로젝트", "경고", _progress, "FrmWCOPjtBudgetActual")
register_check(POST, "POST_UNIT_SALES", "당월 납품한 호기인데 같은 달 매출 전표가 없는 호기", "경고", _unit_sales, "FrmWACSlipList")


# ------------------------------------------------------------------ 단계 4-1) 결산 후 데이터 체크

def run_postcheck(ctx: StepContext) -> StepResult:
    from .budget_actual_services import fill_closing

    rows = chk.run_checks(ctx.s, ctx.acc_unit_seq, ctx.yyyymm, POST)
    errs = [r for r in rows if r["result"] == "오류"]
    warns = [r for r in rows if r["result"] == "경고"]
    if errs:
        raise StepError("결산 후 데이터 체크 오류 " + "; ".join(f"{r['check_name']} {r['count']}건" for r in errs)
                        + ". 결산데이터체크조회(결산 후)에서 내용을 보십시오.")
    n = fill_closing(ctx.s, ctx.run)  # 7.9절 원가 단계 값(결산 결과). 확정 표시(is_final)는 프로젝트제조원가마감이 한다
    mark_run_complete(ctx.s, ctx.run)
    return StepResult(f"오류 0건, 경고 {len(warns)}건" + (f"({', '.join(r['check_name'] for r in warns)})" if warns else "")
                      + f". 예산 대비 실적 {n}행. 결산 실행을 완료로 두었습니다.")


def cancel_postcheck(ctx: StepContext) -> None:
    """[결산처리취소]: 이 단계가 쓴 그 달 예산 대비 실적(결산 값)을 일일 잠정 계산으로 다시 쓰고 PMS로 잠정 재전송한다(7.9절).
    남겨 두면 취소된 결산 값이 다음 `IF-PMS-07.DAILY`까지 조회·PMS에 보인다."""
    from .budget_actual_services import restore_provisional

    restore_provisional(ctx.s, ctx.run)


register_step("T2_4_1_POSTCHECK", run_postcheck, cancel_postcheck)
