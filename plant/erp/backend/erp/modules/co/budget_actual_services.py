"""예산 대비 실적 집계 (ERP 06 7.9절, 6.19절 `co_pjt_budget_actual`, 5.26절)와 일일 잠정 원가(7.9절 IF-PMS-07 매일 밤).

두 단계(7.9절 표):
- 품의 단계: 확정된 구매품의 행(03 `pu_appro_row`, 품의일 기준)의 원화금액에서 중단된 행의 미발주 잔량 금액을 뺀 것. 예산과목은 품의 행의 것
  (03 7.8절 예산 통제와 같은 금액 정의). 외주계약·프로젝트비용입력은 2차라 넣지 않는다.
- 원가 단계: 결산 확정된 프로젝트 원가(`co_pjt_cost`, 결산 실행 행)를 예산과목(3.8절 대응, `budget_acct_seq`)별로. 예산구조에 없는 원가계정은 0(기타금액).

언제 채우는가(7.9절, [자체]):
- 결산 후 데이터 체크(단계 4-1)가 오류 없이 끝날 때 그 달 결산 결과로 채운다(`is_final = 0`). 프로젝트제조원가마감이 `is_final = 1`로 다시 쓰고
  IF-PMS-07 확정(Y)을 보낸다. 마감취소는 `is_final = 0`으로 되돌리고 잠정(N)으로 다시 보낸다(5.15절 ④).
- 매일 밤 예약 작업 `IF-PMS-07.DAILY`(`jobs/`)가 그 달 잠정 원가를 `co_pjt_cost`의 잠정 행(`is_provisional = 1`, `run_seq` NULL)으로 만들고
  예산 대비 실적의 그 달 행을 잠정값으로 채워 보낸다. 잠정값 = 당월 프로젝트출고 수량 × (전월 기말 단가, 없으면 최근 입고단가) + 승인된 직접 전표.
  배부분은 들어가지 않는다. 결산 실행이 완료·마감인 달은 결과를 덮지 않는다(결산 결과와 섞이지 않게).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ..pj import services as pj
from ..pj.models import PjProject
from .close_data import CostAcctMap, biz_units_of, budget_accts, cost_centers, round_won
from .close_engine import get_run, prior_run, run_status
from .master_services import cost_scope_accounts, month_end, restart_ym
from .models import CoCloseRun, CoPjtBudgetActual, CoPjtCost, CoPjtStockPrice

Key = tuple[int, int]  # (프로젝트, 예산과목(0 = 기타금액))


def _rev2(rev) -> str:
    """예산 차수를 2자리 글자로(`0` → `00`). 02의 실행예산 차수는 정수이고, IF-PMS-07의 `budget_degree`와 프로젝트 차수는 2자리 글자다."""
    t = str(rev).strip()
    return t.zfill(2)[:2] if t.isdigit() else t[:2]


def _first(ym: str) -> date:
    return date(int(ym[:4]), int(ym[4:]), 1)


def projects_of(s: Session, acc_unit_seq: int) -> dict[int, PjProject]:
    """회계단위에 속한 사업단위의 프로젝트(현재 차수)."""
    biz = biz_units_of(s, acc_unit_seq)
    return {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.biz_unit_seq.in_(biz or [-1]), PjProject.is_current.is_(True)))}


# ------------------------------------------------------------------ 품의 단계 (03 `pu_appro_row`)

def appro_amounts(s: Session, pjt_seqs: set[int], ym: str) -> tuple[dict[Key, int], dict[Key, int]]:
    """(당월, 누계). 확정된 품의, 품의일이 그 달 말일 이전(누계)·그 달 안(당월). 중단된 행은 미발주 잔량 금액을 뺀다."""
    from ..pu.models import PuAppro, PuApproRow

    month: dict[Key, int] = defaultdict(int)
    cum: dict[Key, int] = defaultdict(int)
    if not pjt_seqs:
        return month, cum
    first, last = _first(ym), month_end(ym)
    q = (select(PuApproRow, PuAppro).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
         .where(PuAppro.is_confirmed.is_(True), PuAppro.appro_date <= last, PuApproRow.pjt_seq.in_(pjt_seqs)))
    for row, head in s.execute(q):
        amt = Decimal(row.krw_amt or 0)
        if row.is_stopped and Decimal(row.appro_qty or 0) > 0:
            left = max(Decimal(row.appro_qty) - Decimal(row.po_qty or 0), Decimal(0))
            amt -= amt * left / Decimal(row.appro_qty)
        v = round_won(amt)
        k = (row.pjt_seq, row.budget_acct_seq or 0)
        cum[k] += v
        if head.appro_date >= first:
            month[k] += v
    return month, cum


# ------------------------------------------------------------------ 원가 단계 (`co_pjt_cost`)

def cost_amounts(s: Session, pjt_seqs: set[int], ym: str, *, run_seq: int | None, provisional: bool) -> tuple[dict[Key, int], dict[Key, int]]:
    """(당월, 누계). 당월은 그 결산 실행의 행(`run_seq`) 또는 그 달 잠정 행(`provisional`). 누계 = 앞 달까지의 결산 행 + 당월."""
    month: dict[Key, int] = defaultdict(int)
    cum: dict[Key, int] = defaultdict(int)
    if not pjt_seqs:
        return month, cum
    if run_seq is not None:
        q = select(CoPjtCost).where(CoPjtCost.run_seq == run_seq, CoPjtCost.is_provisional.is_(False), CoPjtCost.pjt_seq.in_(pjt_seqs))
    else:
        q = select(CoPjtCost).where(CoPjtCost.yyyymm == ym, CoPjtCost.is_provisional.is_(True), CoPjtCost.pjt_seq.in_(pjt_seqs))
    for r in s.scalars(q):
        month[(r.pjt_seq, r.budget_acct_seq or 0)] += int(r.amt or 0)
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.yyyymm < ym, CoPjtCost.is_provisional.is_(False), CoPjtCost.run_seq.is_not(None),
                                               CoPjtCost.pjt_seq.in_(pjt_seqs))):
        cum[(r.pjt_seq, r.budget_acct_seq or 0)] += int(r.amt or 0)
    for k, v in month.items():
        cum[k] += v
    return month, cum


def write_rows(s: Session, ym: str, pjt_seqs: set[int], *, appro: tuple[dict, dict], cost: tuple[dict, dict], final: bool) -> int:
    """프로젝트 × 예산과목 행을 다시 쓴다(키 6.19절). 예산금액·차수는 확정 최종 차수(02 `confirmed_budget_amounts`). 쓴 행 수."""
    now = clock.now()
    n = 0
    for pjt in sorted(pjt_seqs):
        conf = pj.confirmed_budget_amounts(s, pjt)
        budget = (conf or {}).get("rows") or {}
        accts = {ba or 0 for ba in budget} | {k[1] for d in (*appro, *cost) for k in d if k[0] == pjt}
        old = {r.budget_acct_seq: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == ym, CoPjtBudgetActual.pjt_seq == pjt))}
        for ba, r in old.items():
            if ba not in accts:
                s.delete(r)
        for ba in sorted(accts):
            r = old.get(ba)
            if r is None:
                r = CoPjtBudgetActual(yyyymm=ym, pjt_seq=pjt, budget_acct_seq=ba)
                s.add(r)
            k = (pjt, ba)
            r.budget_rev = _rev2(conf["rev"]) if conf else None
            r.budget_amt = int(budget.get(ba, 0) or 0) if ba else 0
            r.appro_amt, r.appro_cum = appro[0].get(k, 0), appro[1].get(k, 0)
            r.cost_amt, r.cost_cum = cost[0].get(k, 0), cost[1].get(k, 0)
            r.is_final, r.calc_at = final, now
            n += 1
    s.flush()
    return n


def _close_targets(s: Session, run: CoCloseRun) -> set[int]:
    """결산 달의 대상 프로젝트: 그 실행에 원가가 있거나, 품의 누계가 있거나, 확정된 예산이 있는 프로젝트(회계단위의 사업단위)."""
    scope = projects_of(s, run.acc_unit_seq)
    with_cost = set(s.scalars(select(CoPjtCost.pjt_seq).where(CoPjtCost.run_seq == run.run_seq).distinct()))
    _m, cum = appro_amounts(s, set(scope), run.yyyymm)
    with_appro = {k[0] for k, v in cum.items() if v}
    with_budget = {p for p in scope if pj.confirmed_budget_amounts(s, p) is not None}
    return with_cost | with_appro | with_budget


def fill_closing(s: Session, run: CoCloseRun, *, final: bool = False) -> int:
    """결산 결과로 그 달의 예산 대비 실적을 채운다(결산 후 데이터 체크·마감·마감취소)."""
    pjts = _close_targets(s, run)
    return write_rows(s, run.yyyymm, pjts, appro=appro_amounts(s, pjts, run.yyyymm),
                      cost=cost_amounts(s, pjts, run.yyyymm, run_seq=run.run_seq, provisional=False), final=final)


def month_rows(s: Session, acc_unit_seq: int, ym: str) -> list[CoPjtBudgetActual]:
    scope = projects_of(s, acc_unit_seq)
    return list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == ym, CoPjtBudgetActual.pjt_seq.in_(list(scope) or [-1]))))


# ------------------------------------------------------------------ 일일 잠정 집계 (7.9절)

def _prev_price(s: Session, prev: CoCloseRun | None, item_seq: int, pjt_seq: int) -> Decimal | None:
    if prev is None:
        return None
    for pool in (pjt_seq, 0):
        r = s.get(CoPjtStockPrice, (prev.run_seq, item_seq, pool))
        if r is None or r.is_qty_only:
            continue
        if r.unit_price is not None:
            return Decimal(str(r.unit_price))
        if r.end_qty and Decimal(str(r.end_qty)) != 0:
            return Decimal(int(r.end_amt or 0)) / Decimal(str(r.end_qty))
    return None


def _last_in_price(s: Session, item_seq: int, upto: date) -> Decimal | None:
    from ..lg.models import LgStockLedger

    kind = code("6020", "구매입고", session=s)
    r = s.scalars(select(LgStockLedger).where(LgStockLedger.item_seq == item_seq, LgStockLedger.io_kind == kind, LgStockLedger.io_dir == 1,
                                              LgStockLedger.unit_price.is_not(None), LgStockLedger.io_date <= upto)
                  .order_by(LgStockLedger.io_date.desc(), LgStockLedger.ledger_seq.desc())).first()
    return Decimal(str(r.unit_price)) if r is not None else None


def provisional_costs(s: Session, acc_unit_seq: int, today: date) -> tuple[set[int], int, list[str]]:
    """그 달(오늘이 든 달)의 잠정 원가를 `co_pjt_cost` 잠정 행으로 다시 만든다. (원가가 생긴 프로젝트, 행 수, 경고 문구)."""
    from ..ac.models import AcAccount, AcSlip, AcSlipRow
    from ..da.models import DaItem, DaItemAsset
    from ..lg.models import LgStockLedger
    from ..pj.models import PjUnit

    ym = today.strftime("%Y%m")
    first = _first(ym)
    scope = projects_of(s, acc_unit_seq)
    s.execute(delete(CoPjtCost).where(CoPjtCost.yyyymm == ym, CoPjtCost.is_provisional.is_(True), CoPjtCost.pjt_seq.in_(list(scope) or [-1])))
    amap, bmap = CostAcctMap(s), budget_accts(s)
    src_m, src_d = code("8013", "자재출고", session=s), code("8013", "직접전표", session=s)
    groups: dict[tuple, int] = defaultdict(int)
    warns: list[str] = []
    prev = prior_run(s, acc_unit_seq, ym)
    biz = biz_units_of(s, acc_unit_seq)
    q = select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == ym, LgStockLedger.io_date <= today,
                                    LgStockLedger.src_kind == "PJOUT", LgStockLedger.io_dir == -1, LgStockLedger.pjt_seq.is_not(None),
                                    LgStockLedger.is_valued.is_(True))
    for r in s.scalars(q.order_by(LgStockLedger.ledger_seq)):
        price = _prev_price(s, prev, r.item_seq, r.pjt_seq) or _last_in_price(s, r.item_seq, today)
        it = s.get(DaItem, r.item_seq)
        asset = s.get(DaItemAsset, it.asset_seq) if it and it.asset_seq else None
        a = s.get(AcAccount, asset.material_acc_seq) if asset and asset.material_acc_seq else None
        ca = amap.find(a.acct_seq, a.cost_type) if a else None
        if price is None or ca is None:
            warns.append(f"품목 {it.item_no if it else r.item_seq}: " + ("단가 없음" if price is None else "재료비 원가계정 없음"))
            continue
        groups[(r.pjt_seq, r.unit_seq, ca.cost_acct_seq, src_m)] += round_won(Decimal(str(r.qty)) * price)
    scope_accts = list(cost_scope_accounts(s))
    ccs = cost_centers(s, acc_unit_seq)
    q2 = (select(AcSlipRow, AcSlip, AcAccount).join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
          .where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlip.is_approved.is_(True), AcSlip.acct_date >= first, AcSlip.acct_date <= today,
                 AcSlip.close_run_seq.is_(None), AcSlipRow.acct_seq.in_(scope_accts or [-1])))
    for r, sl, a in s.execute(q2):  # 7.3절 ①② 직접 부과 행만(배부분은 잠정값에 넣지 않는다)
        pjt, unit = r.pjt_seq, r.unit_seq
        if unit is not None:
            u = s.get(PjUnit, unit)
            pjt = u.pjt_seq if u else pjt
        if pjt is None and r.cc_seq in ccs and ccs[r.cc_seq].pjt_seq:
            pjt = ccs[r.cc_seq].pjt_seq
        if pjt is None or pjt not in scope:
            continue
        ca = amap.find(r.acct_seq, r.cost_type or a.cost_type)
        if ca is None:
            warns.append(f"{sl.slip_no}-{r.serl}: 원가계정 없음")
            continue
        groups[(pjt, unit, ca.cost_acct_seq, src_d)] += int(r.dr_amt or 0) - int(r.cr_amt or 0)
    n = 0
    for (pjt, unit, ca, src), amt in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        if amt == 0:
            continue
        c = amap.by_seq[ca]
        s.add(CoPjtCost(run_seq=None, yyyymm=ym, is_provisional=True, pjt_seq=pjt, unit_seq=unit, budget_acct_seq=bmap.get(c.acct_seq),
                        cost_elem=c.cost_elem, cost_acct_seq=ca, src_kind=src, amt=amt))
        n += 1
    s.flush()
    return {k[0] for k, v in groups.items() if v}, n, warns


def daily(s: Session, today: date) -> tuple[int, int, list[str]]:
    """예약 작업 본문: 회계단위마다 잠정 원가를 만들고 진행 중 프로젝트의 그 달 예산 대비 실적을 잠정값으로 쓰고 IF-PMS-07(잠정)을 쌓는다.
    반환: (보낸 프로젝트 수, 잠정 원가 행 수, 경고)."""
    from ..da.models import DaAccUnit
    from .interfaces.pms_budget import send

    ym = today.strftime("%Y%m")
    sent = rows = 0
    warns: list[str] = []
    for acc in s.scalars(select(DaAccUnit.acc_unit_seq).where(DaAccUnit.use_yn.is_(True)).order_by(DaAccUnit.acc_unit_seq)):
        run = get_run(s, acc, ym)
        if run is not None and run_status(s, run) in ("완료", "마감"):
            continue  # 결산 결과가 있는 달은 잠정값으로 덮지 않는다
        # 원가 재시작월보다 앞선 달은 결산 대상이 아니라 값이 더 바뀌지 않는다. 그 달의 행은 확정으로 쓴다(잠정 = 결산 전이라 바뀔 수 있는 달)
        pjts, n, w = write_provisional(s, acc, today, final=ym < restart_ym(s))
        rows += n
        warns += w
        for p in sorted(pjts):
            if send(s, p, ym):
                sent += 1
    return sent, rows, warns


def write_provisional(s: Session, acc_unit_seq: int, today: date, extra: set[int] | None = None, *,
                      final: bool = False) -> tuple[set[int], int, list[str]]:
    """그 달(오늘이 든 달)의 잠정 원가를 만들고 예산 대비 실적의 그 달 행을 잠정값으로 다시 쓴다(`is_final = 0`). 보내지는 않는다.
    `extra`는 잠정 대상이 아니어도 행을 다시 써야 하는 프로젝트(결산 값이 남아 있는 프로젝트). (행을 쓴 프로젝트, 잠정 원가 행 수, 경고)."""
    ym = today.strftime("%Y%m")
    with_cost, n, warns = provisional_costs(s, acc_unit_seq, today)
    scope = projects_of(s, acc_unit_seq)
    active = {p for p, x in scope.items() if code_name(x.status_cd, session=s) not in ("완료", "중단", "작성")}
    pjts = (active & {p for p in scope if pj.confirmed_budget_amounts(s, p) is not None}) | with_cost
    _m, cum = appro_amounts(s, set(scope), ym)
    pjts |= {k[0] for k, v in _m.items() if v}
    pjts |= (extra or set()) & set(scope)
    write_rows(s, ym, pjts, appro=appro_amounts(s, pjts, ym), cost=cost_amounts(s, pjts, ym, run_seq=None, provisional=True), final=final)
    return pjts, n, warns


def _snapshot(s: Session, ym: str, pjts: set[int]) -> dict[tuple[int, int], tuple]:
    return {(r.pjt_seq, r.budget_acct_seq): (r.budget_amt, r.appro_amt, r.appro_cum, r.cost_amt, r.cost_cum, bool(r.is_final))
            for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == ym, CoPjtBudgetActual.pjt_seq.in_(pjts or {-1})))}


def restore_provisional(s: Session, run: CoCloseRun) -> tuple[int, int]:
    """결산 후 데이터 체크를 취소할 때(7.9절): 그 달 행에 남은 결산 값을 일일 잠정 계산으로 다시 쓰고, 값이 바뀐 프로젝트만 IF-PMS-07(잠정)으로 다시 쌓는다.
    (다시 쓴 프로젝트 수, 보낸 프로젝트 수). 오늘이 그 달이 아니면 그 달 말일 기준으로 계산한다."""
    from .interfaces.pms_budget import send

    ym = run.yyyymm
    last = month_end(ym)
    today = clock.today() if _first(ym) <= clock.today() <= last else last
    old_pjts = {r.pjt_seq for r in month_rows(s, run.acc_unit_seq, ym)}
    before = _snapshot(s, ym, old_pjts)
    pjts, _n, _w = write_provisional(s, run.acc_unit_seq, today, extra=old_pjts)
    after = _snapshot(s, ym, old_pjts | pjts)
    changed = {k[0] for k in set(before) | set(after) if before.get(k) != after.get(k)}
    sent = sum(1 for p in sorted(changed) if send(s, p, ym))
    return len(old_pjts | pjts), sent
