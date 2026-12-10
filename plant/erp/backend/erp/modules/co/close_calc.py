"""결산 탭 2 `원가 계산`의 1·2 (ERP 06 5.10절 탭 2, 3.7절, 7.4~7.7절). 처리는 `close_engine.register_step`으로 등록한다.

- 2-1)·2-2) 코스트센터 배부(7.4절): 배부대상금액 = 자체발생 + 배부받은금액, 받는 쪽 배부액 = 배부대상 × 기준값 ÷ 기준값 합.
  원가계정마다 따로 계산하고, 끝전은 받는 쪽 마지막 행(배부한금액 = 배부대상금액). 비율은 소수 5자리로 보이기만 하고 금액은
  반올림하지 않은 비율로 계산한다. 결과는 `co_cc_cost`의 배부함(보내는 쪽)·배부받음(받는 쪽) 행(NEEDS 6절 표의 약속).
- 2-2) 프로젝트 원가계산(7.5절): 재료비(자재출고) + 직접 전표 + 배부받은 금액 → `co_pjt_cost`.
- 2-3) 장비호기별원가배부(7.6·7.7절): 공통 원가를 호기배부기준으로 호기에 나누고(끝전은 마지막 호기) 매출원가계상률·매출원가·기말재공을
  정해 `co_unit_cost`를 만든다. 호기배부는 공통에서 빠지는 음수 행 + 호기에 들어가는 양수 행 한 쌍(6.15절).
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import delete, select

from plant_common.codes import code, code_name

from . import alloc_services as al
from .close_data import (ZERO, CostAcctMap, activity_centers, budget_accts, cost_centers, labor_hours, pct, split_amount)
from .close_engine import MSG_DONE, StepContext, StepError, StepResult, prior_run, register_step
from .master_services import get_env
from .models import CoAllocBasis, CoAllocBasisValue, CoCcCost, CoPjtCost, CoUnitCost

ELEMS = ("재료비", "노무비", "경비")


def _kinds(s) -> dict[str, str]:
    return {k: code("8006", k, session=s) for k in ("자체발생", "배부받음", "배부함")}


# ------------------------------------------------------------------ 2-1-1) 코스트센터별 비용집계처리

def run_cc_cost(ctx: StepContext) -> StepResult:
    """회계단위별 집계를 원가계산단위로 다시 모은다. 원가계산체계의 프로젝트원가계산단위는 회계단위뿐(3.2절)이라 회계실적 집계(4-1)의
    자체발생 행이 그대로 원가계산단위의 자체발생액이다. 단위가 회계단위가 아니면 계산할 수 없어 오류다."""
    row = get_env(ctx.s, ctx.company_seq, "PJT_COST_UNIT")
    unit = row.env_value if row else None
    if unit != "회계단위":
        raise StepError(f"원가계산체계의 프로젝트원가계산단위가 '{unit or '(빈 값)'}'입니다. 1차는 회계단위만 계산합니다.")
    rows = list(ctx.s.scalars(select(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind == _kinds(ctx.s)["자체발생"])))
    own = sum(int(r.amt) for r in rows if r.pjt_seq is None)
    direct = sum(int(r.amt) for r in rows if r.pjt_seq is not None)
    return StepResult(f"자체발생액 {own:,}원(코스트센터 {len({r.cc_seq for r in rows if r.pjt_seq is None})}개), 프로젝트 직접 부과 {direct:,}원.")


# ------------------------------------------------------------------ 2-1-2) 배부기준집계처리

def _auto_basis(ctx: StepContext) -> CoAllocBasis:
    """환경설정 9번 `[제조원가] 배부기준자동생성사용`(배부방법이 없는 공통·간접 코스트센터의 기준, 5.9절 ④)."""
    row = get_env(ctx.s, ctx.company_seq, "AUTO_BASIS")
    name = row.env_value if row else None
    b = ctx.s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == name)).first() if name else None
    if b is None:
        raise StepError("환경설정(원가) 9번 '[제조원가] 배부기준자동생성사용'이 비었거나 없는 배부기준입니다. 배부방법이 없는 코스트센터를 배부할 수 없습니다.")
    return b


def _method_rows(ctx: StepContext, step: int) -> list[tuple]:
    out = []
    for m in al.methods_of(ctx.s, ctx.acc_unit_seq, ctx.yyyymm, step):
        name = code_name(m.method, session=ctx.s)
        for r in al.method_rows(ctx.s, m):
            out.append((m, name, r))
    return out


def run_basis_filter(ctx: StepContext) -> StepResult:
    """집계된 자동 배부기준 중 당월 배부방법(자원동인법)에 쓰인 것만 남긴다. 미등록 코스트센터가 있으면 환경설정 9번 기준도 남긴다.
    수기 값은 건드리지 않는다."""
    s = ctx.s
    used = {r.basis_seq for step in (1, 2) for _m, name, r in _method_rows(ctx, step) if name == "자원동인법" and r.basis_seq}
    if any(al.unregistered_centers(s, ctx.acc_unit_seq, ctx.yyyymm, step) for step in (1, 2)):
        used.add(_auto_basis(ctx).basis_seq)
    q = select(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == ctx.acc_unit_seq, CoAllocBasisValue.yyyymm == ctx.yyyymm,
                                        CoAllocBasisValue.is_manual.is_(False))
    dropped = 0
    for v in s.scalars(q):
        if v.basis_seq not in used:
            s.delete(v)
            dropped += 1
    s.flush()
    names = [b.basis_name for b in s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_seq.in_(used or {-1})).order_by(CoAllocBasis.sort_no))]
    return StepResult(f"쓰는 배부기준 {', '.join(names) or '없음'}. 쓰지 않는 자동 집계 값 {dropped}건을 뺐습니다.")


# ------------------------------------------------------------------ 2-2-1) 코스트센터 배부처리 (7.4절)

def run_cc_alloc(ctx: StepContext) -> StepResult:
    s = ctx.s
    k = _kinds(s)
    s.execute(delete(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind.in_([k["배부받음"], k["배부함"]])))
    ccs = cost_centers(s, ctx.acc_unit_seq)
    own: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    pjt_occ: dict[int, dict[tuple, int]] = defaultdict(lambda: defaultdict(int))  # 원가계정 → (활동센터, 프로젝트, 호기) 발생액
    act = activity_centers(s)
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind == k["자체발생"])):
        if r.pjt_seq is None:
            own[r.cc_seq][r.cost_acct_seq] += int(r.amt)
        else:
            pjt_occ[r.cost_acct_seq][(act.get(r.pjt_seq, r.cc_seq), r.pjt_seq, r.unit_seq)] += int(r.amt)
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind == code("8013", "자재출고", session=s))):
        if r.pjt_seq in act:
            pjt_occ[r.cost_acct_seq][(act[r.pjt_seq], r.pjt_seq, r.unit_seq)] += int(r.amt)
    values: dict[int, list[CoAllocBasisValue]] = defaultdict(list)
    for v in s.scalars(select(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == ctx.acc_unit_seq, CoAllocBasisValue.yyyymm == ctx.yyyymm)):
        values[v.basis_seq].append(v)
    recv: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    auto = None
    sent = n = 0
    left: list[str] = []
    for step in (1, 2):
        mrows = _method_rows(ctx, step)
        senders = sorted((c for c in ccs.values() if c.cls == al.SENDER_CLASS[step]), key=lambda c: c.cc_code)
        for snd in senders:
            pool: dict[int, int] = defaultdict(int)
            for a, v in own[snd.cc_seq].items():
                pool[a] += v
            for a, v in recv[snd.cc_seq].items():
                pool[a] += v
            for acct, amt in sorted(pool.items()):
                if amt == 0:
                    continue
                grp = ([x for x in mrows if x[2].from_cc_seq == snd.cc_seq and x[2].cost_acct_seq == acct]
                       or [x for x in mrows if x[2].from_cc_seq == snd.cc_seq and x[2].cost_acct_seq is None])
                if grp:
                    method, mname = grp[0][0], grp[0][1]
                    basis_seq = grp[0][2].basis_seq
                else:  # 5.9절 ④ 미등록: 환경설정 9번 기준의 자원동인법, 분류전체
                    auto = auto or _auto_basis(ctx)
                    method, mname, basis_seq = None, "자원동인법", auto.basis_seq
                recs = _receivers(s, ccs, step, snd.cc_seq, acct, mname, grp, basis_seq, values, own, recv, pjt_occ)
                if not recs:
                    left.append(f"{snd.cc_name} {acct}: {amt:,}원")
                    continue
                parts = split_amount(amt, [w for _k, w in recs])
                total_w = sum((w for _k, w in recs), ZERO)
                for (key, w), a_ in zip(recs, parts):
                    if a_ == 0:
                        continue
                    to, pjt, unit = key
                    common = dict(run_seq=ctx.run.run_seq, cost_acct_seq=acct, pjt_seq=pjt, unit_seq=unit, method_seq=method.method_seq if method else None,
                                  basis_value=w, rate=pct(w, total_w), amt=a_, is_pjt=pjt is not None)
                    s.add(CoCcCost(cc_seq=snd.cc_seq, amt_kind=k["배부함"], counter_cc_seq=to, **common))
                    s.add(CoCcCost(cc_seq=to, amt_kind=k["배부받음"], counter_cc_seq=snd.cc_seq, **common))
                    if pjt is None:
                        recv[to][acct] += a_
                    sent, n = sent + a_, n + 1
    s.flush()
    msg = f"배부 {n}건, 배부한금액 {sent:,}원."
    if left:
        msg += " 받는 쪽 기준값이 없어 배부하지 못한 금액(결산 후 체크의 배부 차액): " + "; ".join(left[:3]) + (" 외" if len(left) > 3 else "")
    return StepResult(msg)


def _receivers(s, ccs, step, sender, acct, mname, grp, basis_seq, values, own, recv, pjt_occ) -> list[tuple[tuple, Decimal]]:
    """받는 대상과 기준값. 키 (받는 코스트센터, 프로젝트, 호기). 받는 코스트센터 코드·프로젝트·호기 순으로 정렬(끝전은 마지막)."""
    classes = al.RECEIVER_CLASSES[step]
    allowed = None
    if grp and any(code_name(x[2].to_scope, session=s) == "지정목록" for x in grp):
        allowed = {x[2].to_cc_seq for x in grp}

    def ok(to) -> bool:
        c = ccs.get(to)
        return c is not None and c.use_yn and c.cls in classes and to != sender and (allowed is None or to in allowed)

    acc: dict[tuple, Decimal] = defaultdict(Decimal)
    if mname == "지정법":
        for _m, _n, r in grp:
            c = ccs.get(r.to_cc_seq)
            acc[(r.to_cc_seq, c.pjt_seq if c else None, None)] += Decimal(r.rate or 0)
    elif mname == "자원동인법":
        vals = values.get(basis_seq, [])
        cand = [v for v in vals if v.from_cc_seq == sender] or [v for v in vals if v.from_cc_seq is None]
        if any(v.is_manual for v in cand):  # [자체] 같은 보내는 범위에 수기 값이 있으면 수기 값을 쓴다
            cand = [v for v in cand if v.is_manual]
        for v in cand:
            if v.to_cc_seq is None or not ok(v.to_cc_seq):
                continue
            acc[(v.to_cc_seq, v.pjt_seq or ccs[v.to_cc_seq].pjt_seq, v.unit_seq)] += Decimal(v.basis_value or 0)
    elif mname == "직접원가법":  # 받는 쪽의 같은 원가계정 발생액
        for to, c in ccs.items():
            if ok(to) and c.pjt_seq is None:
                amt = own[to].get(acct, 0) + recv[to].get(acct, 0)
                if amt > 0:
                    acc[(to, None, None)] += Decimal(amt)
        for (to, pjt, unit), amt in pjt_occ.get(acct, {}).items():
            if ok(to) and amt > 0:
                acc[(to, pjt, unit)] += Decimal(amt)
    else:
        raise StepError(f"프로젝트 배부에 쓸 수 없는 배부방법입니다: {mname}")
    out = [(key, w) for key, w in acc.items() if w > 0]
    out.sort(key=lambda kv: (ccs[kv[0][0]].cc_code if kv[0][0] in ccs else "", kv[0][1] or 0, kv[0][2] or 0))
    return out


def cancel_cc_alloc(ctx: StepContext) -> None:
    k = _kinds(ctx.s)
    ctx.s.execute(delete(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind.in_([k["배부받음"], k["배부함"]])))


# ------------------------------------------------------------------ 2-2-2) 프로젝트 원가계산 (7.5절)

def _src(s, name: str) -> str:
    return code("8013", name, session=s)


def run_pjt_cost(ctx: StepContext) -> StepResult:
    s = ctx.s
    k = _kinds(s)
    src_d, src_a = _src(s, "직접전표"), _src(s, "코스트센터배부")
    s.execute(delete(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind.in_([src_d, src_a])))
    amap, bmap = CostAcctMap(s), budget_accts(s)
    groups: dict[tuple, int] = defaultdict(int)
    lost = 0
    direct_ccs = {c for c, i in cost_centers(s, ctx.acc_unit_seq).items() if i.cls == "프로젝트직접"}
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == ctx.run.run_seq, CoCcCost.amt_kind.in_([k["자체발생"], k["배부받음"]]))):
        if r.amt_kind == k["자체발생"]:
            if r.pjt_seq is not None:
                groups[(r.pjt_seq, r.unit_seq, r.cost_acct_seq, src_d, r.cc_seq)] += int(r.amt)
        elif r.pjt_seq is not None:
            groups[(r.pjt_seq, r.unit_seq, r.cost_acct_seq, src_a, r.counter_cc_seq)] += int(r.amt)
        elif r.cc_seq in direct_ccs:
            lost += int(r.amt)
    for (pjt, unit, ca, src, cc), amt in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        if amt == 0:
            continue
        c = amap.by_seq.get(ca)
        if c is None:
            raise StepError(f"원가계정 {ca}이(가) 없습니다.")
        s.add(CoPjtCost(run_seq=ctx.run.run_seq, yyyymm=ctx.yyyymm, is_provisional=False, pjt_seq=pjt, unit_seq=unit, budget_acct_seq=bmap.get(c.acct_seq),
                        cost_elem=c.cost_elem, cost_acct_seq=ca, src_kind=src, src_cc_seq=cc, amt=amt))
    s.flush()
    tot: dict[int, int] = defaultdict(int)
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind != _src(s, "호기배부"))):
        tot[r.pjt_seq] += int(r.amt)
    msg = f"프로젝트 {len(tot)}개, 당월 원가 {sum(tot.values()):,}원."
    if lost:
        msg += f" 프로젝트가 정해지지 않은 프로젝트직접 코스트센터 배부 {lost:,}원은 프로젝트 원가에 들지 않았습니다."
    return StepResult(msg)


def cancel_pjt_cost(ctx: StepContext) -> None:
    ctx.s.execute(delete(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq,
                                          CoPjtCost.src_kind.in_([_src(ctx.s, "직접전표"), _src(ctx.s, "코스트센터배부")])))


# ------------------------------------------------------------------ 2-2-3) 장비호기별원가배부 (7.6·7.7절)

def run_unit_alloc(ctx: StepContext) -> StepResult:
    from ..pj.models import PjProject, PjType, PjUnit

    s = ctx.s
    hogi = _src(s, "호기배부")
    _clear_unit_alloc(ctx)
    elem_name = {code("8003", n, session=s): n for n in ELEMS}
    elem_code = {n: c for c, n in elem_name.items()}
    costs: dict[int, list[CoPjtCost]] = defaultdict(list)
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.is_provisional.is_(False), CoPjtCost.src_kind != hogi)):
        costs[r.pjt_seq].append(r)
    prev = prior_run(s, ctx.acc_unit_seq, ctx.yyyymm)
    begin: dict[int, dict[tuple[int, str], int]] = defaultdict(lambda: defaultdict(int))
    if prev is not None:
        for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == prev.run_seq)):
            if int(u.end_wip or 0):
                begin[u.pjt_seq][(u.unit_seq, elem_name.get(u.cost_elem, ""))] += int(u.end_wip)
    hours: dict[tuple[int, int | None], Decimal] = defaultdict(Decimal)
    for lr in labor_hours(s, ctx.acc_unit_seq, ctx.yyyymm, ctx.first_day, ctx.last_day):
        hours[(lr.pjt_seq, lr.unit_seq)] += lr.hours
    basis_cd = {n: code("8012", n, session=s) for n in ("균등", "계약금액비율", "직접원가비율", "공수비율", "지정비율")}
    projects = n_units = 0
    for pjt_seq in sorted(set(costs) | set(begin)):
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current.is_(True))).first()
        if p is None:
            raise StepError(f"원가가 있는 프로젝트 {pjt_seq}을(를) 찾을 수 없습니다.")
        t = s.get(PjType, p.type_seq)
        point = (code_name(t.cogs_point_cd, session=s) if t and t.cogs_point_cd else None) or "매출액 발생시"
        units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq).order_by(PjUnit.unit_order)))
        managed = bool(units) and bool(t.unit_mgmt_yn if t else True)
        prior_dlv = {u.unit_seq for u in units if u.is_delivered and u.deliv_date and u.deliv_date < ctx.first_day}
        this_dlv = {u.unit_seq for u in units if u.is_delivered and u.deliv_date and ctx.first_day <= u.deliv_date <= ctx.last_day}
        targets = [u for u in units if u.unit_seq not in prior_dlv] if managed else []
        direct: dict[tuple[int, str], int] = defaultdict(int)
        common: dict[str, dict[tuple, int]] = {n: defaultdict(int) for n in ELEMS}
        for r in costs.get(pjt_seq, []):
            n = elem_name.get(r.cost_elem)
            if n is None:
                continue
            if r.unit_seq is not None and managed:
                direct[(r.unit_seq, n)] += int(r.amt)
            else:
                common[n][(r.cost_acct_seq, r.budget_acct_seq)] += int(r.amt)
        direct_total = defaultdict(int)
        for (u, _n), a in direct.items():
            direct_total[u] += a
        alloc: dict[tuple[int, str], int] = defaultdict(int)
        basis: dict[tuple[int, str], tuple[str, Decimal, Decimal]] = {}
        left0: dict[str, int] = defaultdict(int)
        for n in ELEMS:
            ctot = sum(common[n].values())
            if not targets:
                left0[n] += ctot
                continue
            if ctot == 0 and not any(common[n].values()):
                continue
            eff = al.effective_unit_basis(s, ctx.company_seq, pjt_seq, ctx.yyyymm, n)
            kind = eff["basis_kind"]
            weights = _unit_weights(s, p, kind, targets, eff["rates"], direct_total, hours)
            wsum = sum(weights, ZERO)
            if wsum == 0:
                raise StepError(f"프로젝트 {p.pjt_no}의 {n} 호기배부기준 '{kind}' 값이 배부 대상 호기에서 모두 0입니다. 프로젝트별호기배부기준등록을 확인하십시오.")
            for u, w in zip(targets, weights):
                basis[(u.unit_seq, n)] = (kind, w, pct(w, wsum))
            for (ca, ba), amt in sorted(common[n].items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or 0)):
                if amt == 0:
                    continue
                parts = split_amount(amt, weights)
                s.add(CoPjtCost(run_seq=ctx.run.run_seq, yyyymm=ctx.yyyymm, pjt_seq=pjt_seq, unit_seq=None, budget_acct_seq=ba, cost_elem=elem_code[n],
                                cost_acct_seq=ca, src_kind=hogi, amt=-amt))
                for u, a_ in zip(targets, parts):
                    if a_:
                        s.add(CoPjtCost(run_seq=ctx.run.run_seq, yyyymm=ctx.yyyymm, pjt_seq=pjt_seq, unit_seq=u.unit_seq, budget_acct_seq=ba,
                                        cost_elem=elem_code[n], cost_acct_seq=ca, src_kind=hogi, amt=a_))
                        alloc[(u.unit_seq, n)] += a_
        all_done = managed and all(u.unit_seq in prior_dlv or u.unit_seq in this_dlv for u in units)
        for u in units + [None]:
            useq = u.unit_seq if u is not None else 0
            if u is not None and not managed:
                continue
            for n in ELEMS:
                b0 = begin[pjt_seq].get((useq, n), 0)
                d0 = direct.get((useq, n), 0) if u is not None else left0[n]
                a0 = alloc.get((useq, n), 0)
                if b0 == 0 and d0 == 0 and a0 == 0:
                    continue
                if point == "매월":
                    rate = 1
                elif u is not None:  # 7.7절: 당월 납품 호기(전월까지 납품된 호기에 새로 생긴 원가도 바로)
                    rate = 1 if (useq in this_dlv or useq in prior_dlv) else 0
                else:  # 호기 0: 모든 호기가 납품된 뒤 생긴 원가는 바로 매출원가. 호기 없는 프로젝트는 재공으로 남긴다 [자체]
                    rate = 1 if all_done else 0
                total = b0 + d0 + a0
                bk = basis.get((useq, n))
                s.add(CoUnitCost(run_seq=ctx.run.run_seq, yyyymm=ctx.yyyymm, pjt_seq=pjt_seq, unit_seq=useq, cost_elem=elem_code[n], begin_wip=b0,
                                 direct_amt=d0, alloc_amt=a0, alloc_basis_kind=basis_cd[bk[0]] if bk else None, alloc_basis_value=bk[1] if bk else None,
                                 alloc_rate=bk[2] if bk else None, cogs_rate=Decimal(rate), cogs_amt=total * rate, end_wip=total - total * rate,
                                 deliv_date=u.deliv_date if u is not None and u.is_delivered else None))
                n_units += 1
        projects += 1
    s.flush()
    return StepResult(f"프로젝트 {projects}개의 호기별 원가 {n_units}행을 만들었습니다." if projects else MSG_DONE)


def _unit_weights(s, p, kind: str, targets, rates: dict, direct_total: dict, hours: dict) -> list[Decimal]:
    """7.6절 비율의 기준값: 계약금액, 당월 호기 직접원가, 당월 호기 공수, 지정비율, 또는 균등."""
    if kind == "균등":
        return [Decimal(1)] * len(targets)
    if kind == "계약금액비율":
        amounts = al.unit_contract_amounts(s, p)
        return [Decimal(amounts.get(u.unit_seq, 0)) for u in targets]
    if kind == "직접원가비율":
        return [Decimal(max(direct_total.get(u.unit_seq, 0), 0)) for u in targets]
    if kind == "공수비율":
        return [hours.get((p.pjt_seq, u.unit_seq), ZERO) for u in targets]
    if kind == "지정비율":
        return [Decimal(rates.get(u.unit_seq, 0)) for u in targets]
    raise StepError(f"알 수 없는 호기배부기준입니다: {kind}")


def _clear_unit_alloc(ctx: StepContext) -> None:
    ctx.s.execute(delete(CoUnitCost).where(CoUnitCost.run_seq == ctx.run.run_seq))
    ctx.s.execute(delete(CoPjtCost).where(CoPjtCost.run_seq == ctx.run.run_seq, CoPjtCost.src_kind == _src(ctx.s, "호기배부")))
    ctx.s.flush()


# ------------------------------------------------------------------ 등록

register_step("T2_1_1_CC_COST", run_cc_cost)
register_step("T2_1_2_BASIS", run_basis_filter)
register_step("T2_2_1_CC_ALLOC", run_cc_alloc, cancel_cc_alloc)
register_step("T2_2_2_PJT_COST", run_pjt_cost, cancel_pjt_cost)
register_step("T2_2_3_UNIT_ALLOC", run_unit_alloc, _clear_unit_alloc)
