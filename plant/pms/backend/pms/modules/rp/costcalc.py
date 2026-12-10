"""비용 계산 (PMS 06 7.4절). 06-06·06-07 화면과 `services.ct_pjt_summary`가 쓴다. 저장하지 않고 `ct_*`를 읽어 조회 때 더한다(6.2절 "누계는 저장하지 않는다").

```
예산(p,a)        = ct_pjt_budget.budget_amt
품의 누계(p,a,E) = Σ ct_cost_month.appro_amt  (ym ≤ E)
원가 누계(p,a,E) = Σ ct_cost_month.cost_amt   (ym ≤ E)
잔액(p,a)        = 예산 − max(품의 누계, 원가 누계)
잔액 비율        = 잔액 ÷ 예산 × 100            (예산이 0이면 None)
```

금액은 정수(원), 비율은 소수 첫째 자리로 반올림한 `float`(%). 집행 기준(`basis`)은 `원가 단계`(기본)·`품의 단계`.
**권한은 이 파일이 보지 않는다.** 부르는 쪽이 `can(…, "CT_VIEW")`를 확인한다(`ct_pjt_summary`·화면 06-06·06-07).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from .cost import STATE_LOW, STATE_OK, STATE_OVER, balance_state
from .models import CtBudgetAcct, CtCostMonth, CtPjtBudget

BASIS_COST, BASIS_APPRO = "원가 단계", "품의 단계"
BASES = (BASIS_COST, BASIS_APPRO)
STATE_NAME = {STATE_OK: "정상", STATE_LOW: "미만", STATE_OVER: "초과"}


# ---------------------------------------------------------------- 연월 도우미


def this_ym() -> str:
    return clock.today().strftime("%Y%m")


def ym_of(d: date) -> str:
    return d.strftime("%Y%m")


def add_months(ym: str, n: int) -> str:
    i = int(ym[:4]) * 12 + int(ym[4:]) - 1 + n
    return f"{i // 12:04d}{i % 12 + 1:02d}"


def ym_range(a: str, b: str) -> list[str]:
    """`a`부터 `b`까지(둘 다 포함) 모든 달. `a > b`면 빈 목록."""
    out, cur = [], a
    while cur <= b:
        out.append(cur)
        cur = add_months(cur, 1)
    return out


def ym_text(ym: str) -> str:
    return f"{ym[:4]}-{ym[4:]}"


def check_basis(basis: str | None) -> str:
    b = (basis or BASIS_COST).strip()
    if b not in BASES:
        from plant_common.errors import Invalid

        raise Invalid(f"집행 기준은 {', '.join(BASES)} 중 하나여야 합니다: {b}")
    return b


def threshold(s: Session) -> float:
    from ..sy.services import config

    return float(config("CT_LOW_BAL_RATE", 10, session=s))


def _rate(num: int | float, den: int | float) -> float | None:
    return None if not den else round(num / den * 100, 1)


# ---------------------------------------------------------------- 과목별 표


def account_rows(s: Session, pjt_seq: int, ym_to: str | None = None, *, thr: float | None = None) -> list[dict[str, Any]]:
    """프로젝트 하나의 예산과목별 줄(과목 순서 `sort_no` 순). `ym_to`(기본 이번 달)까지의 누계.

    줄 = `{budget_acct_seq, erp_acct_cd, acct_name, group_cd, group_name, sort_no, budget_amt, budget_degree, appro_cum, cost_cum, appro_rate,
    cost_rate, balance, bal_rate, bal_state(0 정상·1 미만·2 초과), bal_state_name, no_budget(예산 0인데 집행이 있다), month_appro, month_cost(`ym_to` 달 당월),
    month_prov(그 달 행이 잠정), has_provisional(`ym_to`까지 잠정 달이 있다)}`.
    """
    end = ym_to or this_ym()
    thr = threshold(s) if thr is None else thr
    budgets = s.execute(select(CtPjtBudget, CtBudgetAcct).join(CtBudgetAcct, CtBudgetAcct.budget_acct_seq == CtPjtBudget.budget_acct_seq)
                        .where(CtPjtBudget.pjt_seq == pjt_seq).order_by(CtBudgetAcct.sort_no, CtBudgetAcct.budget_acct_seq)).all()
    appro: dict[int, int] = defaultdict(int)
    cost: dict[int, int] = defaultdict(int)
    prov: dict[int, bool] = defaultdict(bool)
    month: dict[int, CtCostMonth] = {}
    for c in s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq == pjt_seq, CtCostMonth.ym <= end)):
        appro[c.budget_acct_seq] += int(c.appro_amt)
        cost[c.budget_acct_seq] += int(c.cost_amt)
        prov[c.budget_acct_seq] = prov[c.budget_acct_seq] or not c.is_confirmed
        if c.ym == end:
            month[c.budget_acct_seq] = c
    out = []
    for pb, a in budgets:
        ap, co, budget = appro[a.budget_acct_seq], cost[a.budget_acct_seq], int(pb.budget_amt)
        state, bal, bal_rate = balance_state(budget, ap, co, thr)
        m = month.get(a.budget_acct_seq)
        out.append({"budget_acct_seq": a.budget_acct_seq, "erp_acct_cd": a.erp_acct_cd, "acct_name": a.acct_name, "group_cd": a.group_cd,
                    "group_name": a.group_name, "sort_no": a.sort_no, "budget_amt": budget, "budget_degree": pb.budget_degree,
                    "appro_cum": ap, "cost_cum": co, "appro_rate": _rate(ap, budget), "cost_rate": _rate(co, budget), "balance": bal,
                    "bal_rate": None if bal_rate is None else round(bal_rate, 1), "bal_state": state, "bal_state_name": STATE_NAME[state],
                    "no_budget": budget == 0 and max(ap, co) > 0, "month_appro": int(m.appro_amt) if m else 0,
                    "month_cost": int(m.cost_amt) if m else 0, "month_prov": bool(m is not None and not m.is_confirmed),
                    "has_provisional": prov[a.budget_acct_seq]})
    return out


def month_status(s: Session, pjt_seq: int, ym_from: str | None, ym_to: str) -> dict[str, bool]:
    """받은 달 → 잠정이면 True(그 달에 `is_confirmed = 0`인 행이 하나라도 있다, 7.4절 "잠정"). 받은 적 없는 달은 들어 있지 않다."""
    q = select(CtCostMonth.ym, CtCostMonth.is_confirmed).where(CtCostMonth.pjt_seq == pjt_seq, CtCostMonth.ym <= ym_to)
    if ym_from:
        q = q.where(CtCostMonth.ym >= ym_from)
    out: dict[str, bool] = {}
    for ym, conf in s.execute(q):
        out[ym] = out.get(ym, False) or not conf
    return out


def summarize(rows: list[dict[str, Any]], months: dict[str, bool], basis: str = BASIS_COST) -> dict[str, Any]:
    """과목 줄과 달별 잠정 표시로 프로젝트 합계를 낸다(7.4절 "프로젝트 합계").

    `{budget_total, appro_cum, cost_cum, exec_cum(집행 기준 누계), other_cum(다른 단계 누계), exec_rate(집행 기준 누계 ÷ 총 예산), appro_rate, cost_rate,
    balance(과목별 잔액의 합), low_bal_cnt(문턱 미만 과목 수, 초과 포함), over_budget_cnt, last_confirmed_ym(전부 확정인 가장 늦은 달), has_provisional,
    first_provisional_ym}`. `months`는 `month_status`의 결과다.
    """
    budget = sum(r["budget_amt"] for r in rows)
    ap, co = sum(r["appro_cum"] for r in rows), sum(r["cost_cum"] for r in rows)
    confirmed = sorted(ym for ym, p in months.items() if not p)
    prov = sorted(ym for ym, p in months.items() if p)
    ex, ot = (co, ap) if basis == BASIS_COST else (ap, co)
    return {"budget_total": budget, "appro_cum": ap, "cost_cum": co, "exec_cum": ex, "other_cum": ot, "exec_rate": _rate(ex, budget),
            "appro_rate": _rate(ap, budget), "cost_rate": _rate(co, budget), "balance": sum(r["balance"] for r in rows),
            "low_bal_cnt": sum(1 for r in rows if r["bal_state"] in (STATE_LOW, STATE_OVER)),
            "over_budget_cnt": sum(1 for r in rows if r["bal_state"] == STATE_OVER),
            "last_confirmed_ym": confirmed[-1] if confirmed else None, "has_provisional": bool(prov),
            "first_provisional_ym": prov[0] if prov else None}


def project_summary(s: Session, *, pjt_seq: int, ym: str | None = None, viewer_user_seq: int) -> dict[str, Any]:
    """`services.ct_pjt_summary`의 본문. 조회자가 `CT_VIEW`가 아니면 숫자를 채우지 않는다(`forbidden`)."""
    from ..sy.access import can

    end = ym or this_ym()
    empty = {"forbidden": True, "reason": "forbidden", "pjt_seq": pjt_seq, "ym": end, "budget_total": None, "appro_cum": None, "cost_cum": None,
             "appro_rate": None, "cost_rate": None, "balance": None, "last_confirmed_ym": None, "has_provisional": False, "low_bal_cnt": 0,
             "over_budget_cnt": 0}
    if not viewer_user_seq or not can(s, viewer_user_seq, pjt_seq, "CT_VIEW"):
        return empty
    rows = account_rows(s, pjt_seq, end)
    t = summarize(rows, month_status(s, pjt_seq, None, end))
    return {"forbidden": False, "reason": None, "pjt_seq": pjt_seq, "ym": end, "budget_total": t["budget_total"], "appro_cum": t["appro_cum"],
            "cost_cum": t["cost_cum"], "appro_rate": t["appro_rate"], "cost_rate": t["cost_rate"], "balance": t["balance"],
            "last_confirmed_ym": t["last_confirmed_ym"], "has_provisional": t["has_provisional"], "low_bal_cnt": t["low_bal_cnt"],
            "over_budget_cnt": t["over_budget_cnt"]}


# ---------------------------------------------------------------- 월별 추이


def month_series(s: Session, pjt_seqs: list[int], ym_from: str, ym_to: str, basis: str = BASIS_COST) -> list[dict[str, Any]]:
    """달마다 `{ym, amt(집행 기준 월 집행액), appro, cost, cum_amt(누적: `ym_from` 앞의 집행을 시작값으로 센 누계), is_provisional, received(그 달 행이 있다)}`.
    `ym_from`~`ym_to`의 모든 달을 준다(받은 적 없는 달은 0, 5.2절 규칙 2). 여러 프로젝트면 합친다."""
    if not pjt_seqs:
        return []
    ap: dict[str, int] = defaultdict(int)
    co: dict[str, int] = defaultdict(int)
    prov: dict[str, bool] = defaultdict(bool)
    seen: set[str] = set()
    opening = 0
    for c in s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq.in_(pjt_seqs), CtCostMonth.ym <= ym_to)):
        amt = int(c.cost_amt if basis == BASIS_COST else c.appro_amt)
        if c.ym < ym_from:
            opening += amt
            continue
        ap[c.ym] += int(c.appro_amt)
        co[c.ym] += int(c.cost_amt)
        prov[c.ym] = prov[c.ym] or not c.is_confirmed
        seen.add(c.ym)
    out, cum = [], opening
    for ym in ym_range(ym_from, ym_to):
        amt = co[ym] if basis == BASIS_COST else ap[ym]
        cum += amt
        out.append({"ym": ym, "amt": amt, "appro": ap[ym], "cost": co[ym], "cum_amt": cum, "is_provisional": prov[ym], "received": ym in seen})
    return out


def account_month_matrix(s: Session, pjt_seq: int, ym_from: str, ym_to: str, basis: str = BASIS_COST) -> tuple[list[str], list[dict[str, Any]], dict[str, bool]]:
    """06-07 `월별` 표: `(달 목록(최근 12개월), 과목마다 {budget_acct_seq, group_name, acct_name, 달별 값 `m_YYYYMM`, sum}, 달 → 잠정 여부)`.
    달 목록은 `ym_to`에서 거꾸로 12개월을 넘지 않게 `ym_from`부터 자른다."""
    start = max(ym_from, add_months(ym_to, -11))
    months = ym_range(start, ym_to)
    accts = {a.budget_acct_seq: a for a in s.scalars(select(CtBudgetAcct).join(CtPjtBudget, CtPjtBudget.budget_acct_seq == CtBudgetAcct.budget_acct_seq)
                                                      .where(CtPjtBudget.pjt_seq == pjt_seq).order_by(CtBudgetAcct.sort_no, CtBudgetAcct.budget_acct_seq))}
    vals: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    prov: dict[str, bool] = {}
    for c in s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq == pjt_seq, CtCostMonth.ym >= start, CtCostMonth.ym <= ym_to)):
        vals[c.budget_acct_seq][c.ym] += int(c.cost_amt if basis == BASIS_COST else c.appro_amt)
        prov[c.ym] = prov.get(c.ym, False) or not c.is_confirmed
    rows = []
    for seq, a in accts.items():
        row = {"budget_acct_seq": seq, "group_name": a.group_name, "acct_name": a.acct_name}
        for ym in months:
            row[f"m_{ym}"] = vals[seq][ym]
        row["sum"] = sum(vals[seq][ym] for ym in months)
        rows.append(row)
    return months, rows, prov


def last_received(s: Session, pjt_seqs: list[int]) -> dict[int, Any]:
    """프로젝트 → 마지막 IF-PMS-07 수신 시각."""
    from sqlalchemy import func

    if not pjt_seqs:
        return {}
    return {p: t for p, t in s.execute(select(CtCostMonth.pjt_seq, func.max(CtCostMonth.received_at)).where(CtCostMonth.pjt_seq.in_(pjt_seqs))
                                       .group_by(CtCostMonth.pjt_seq))}
