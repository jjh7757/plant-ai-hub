"""결산 결과 조회 화면 여섯 개가 함께 쓰는 읽기 전용 계산 (ERP 06 5.21~5.26절, 7.5·7.7·7.9절).

대상 화면: 프로젝트별원가조회(`FrmWCOPjtCostList`), 프로젝트재공현황(`FrmWCOPjtWipList`), 프로젝트매출원가조회(`FrmWCOPjtCogsList`),
재무/원가계정별금액비교조회(`FrmWCOFsCompareList`), 재무제표조회(`FrmWCOFsList`), 프로젝트예산대비실적현황(`FrmWCOPjtBudgetActual`).

- 이 파일은 **읽기만 한다.** 계산(결산 처리)은 다른 묶음이 같은 6절 표대로 결과 테이블(`co_unit_cost`, `co_pjt_cost`, `co_cc_cost`,
  `co_cogs_slip`, `co_pjt_budget_actual`)을 채운다. 여기서는 그 칸을 6절 설명 그대로 읽어 모은다.
- 프로젝트가 나오는 화면은 프로젝트 데이터 권한(02 8.3절 `pj.services.accessible_pjt_seqs`)으로 거른다.
- 프로젝트가 속한 회계단위는 프로젝트의 사업단위(`da_biz_unit.acc_unit_seq`)로 정한다(결과 테이블 가운데 `co_pjt_cost`·`co_unit_cost`에는 회계단위 칸이 없다).
- 금액은 원화 정수다. 결과 테이블이 비어 있으면(결산 전) 행이 없거나 0이다.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid
from plant_common.web.principal import Principal

from ..ac import report_services as rs
from ..ac.models import AcAccount, AcSlip, AcSlipRow
from ..da.models import DaBizUnit
from ..pj import services as pj
from ..pj.models import PjBudgetAcct, PjProject, PjType, PjUnit
from .models import (CoCcCost, CoCloseRun, CoCogsSlip, CoCostAcct, CoCostCenter, CoPjtBudgetActual, CoPjtCost, CoProfitStruct,
                     CoProfitStructRow, CoSlipAcct, CoUnitCost)

ELEMS = ("재료비", "노무비", "경비")
COGS_SLIP_KIND = "프로젝트매출원가"  # co_cogs_slip.slip_kind (5.14절 전표처리구분)
DEFAULT_COGS_POINT = "매출액 발생시"  # 7.7절: 매출원가계상시점이 비어 있으면
ALL_UNITS = -1  # 호기별로보기를 끈 행의 `unit_seq` 표시. 0은 프로젝트 공통(호기 없음)
UNIT_COMMON_NAME = "(공통)"


# ------------------------------------------------------------------ 연월

def check_ym(ym: str | None, label: str) -> str:
    if not ym or len(ym) != 6 or not ym.isdigit() or not 1 <= int(ym[4:]) <= 12:
        raise Invalid(f"{label}은(는) YYYYMM 형식이어야 합니다.")
    return ym


def check_period(ym_from: str | None, ym_to: str | None) -> tuple[str, str]:
    a, b = check_ym(ym_from, "시작 원가연월"), check_ym(ym_to, "끝 원가연월")
    if a > b:
        raise Invalid("시작 원가연월이 끝 원가연월보다 늦습니다.")
    return a, b


def ym_add(ym: str, months: int) -> str:
    n = int(ym[:4]) * 12 + int(ym[4:]) - 1 + months
    return f"{n // 12:04d}{n % 12 + 1:02d}"


def months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[4:]) - int(a[4:])


# ------------------------------------------------------------------ 프로젝트 범위 (프로젝트 데이터 권한)

def project_scope(s: Session, user: Principal, *, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None,
                  type_seq: int | None = None, pjt_seq: int | None = None, pjt_no: str | None = None,
                  resp_dept_seq: int | None = None, resp_emp_seq: int | None = None, pm_emp_seq: int | None = None,
                  plan_from: date | None = None, plan_to: date | None = None, include_done: bool = True,
                  only_confirmed: bool = False) -> dict[int, PjProject]:
    """조건에 맞고 **볼 권한이 있는** 현재 차수 프로젝트(`pjt_seq` → 행, 프로젝트번호 순).

    `pjt_seq`를 콕 집었는데 권한이 없으면 `Forbidden`(02 8.3절). 그 밖에는 권한 없는 프로젝트를 조용히 뺀다.
    `include_done`이 거짓이면 완료·중단 프로젝트를 뺀다.
    """
    if pjt_seq and not pj.has_project_access(s, int(pjt_seq), user):
        raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
    q = select(PjProject).where(PjProject.is_current == True).order_by(PjProject.pjt_no)  # noqa: E712
    allowed = pj.accessible_pjt_seqs(s, user)
    if allowed is not None:
        q = q.where(PjProject.pjt_seq.in_(allowed or [-1]))
    if acc_unit_seq:
        q = q.where(PjProject.biz_unit_seq.in_(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == int(acc_unit_seq))))
    if biz_unit_seq:
        q = q.where(PjProject.biz_unit_seq == int(biz_unit_seq))
    for col, v in ((PjProject.type_seq, type_seq), (PjProject.pjt_seq, pjt_seq), (PjProject.resp_dept_seq, resp_dept_seq),
                   (PjProject.resp_emp_seq, resp_emp_seq), (PjProject.pm_emp_seq, pm_emp_seq)):
        if v not in (None, ""):
            q = q.where(col == int(v))
    if pjt_no:
        pat = pjt_no.strip()
        q = q.where(PjProject.pjt_no.like(pat) if "%" in pat else PjProject.pjt_no.like(pat + "%"))
    if plan_from:
        q = q.where(PjProject.plan_to >= plan_from)
    if plan_to:
        q = q.where(PjProject.plan_from <= plan_to)
    if not include_done:
        done = [code("7003", "완료", session=s), code("7003", "중단", session=s)]
        q = q.where(or_(PjProject.status_cd.is_(None), PjProject.status_cd.not_in(done)))
    if only_confirmed:
        q = q.where(PjProject.is_confirmed == True)  # noqa: E712
    return {p.pjt_seq: p for p in s.scalars(q)}


def _units_of(s: Session, pjt_seqs: list[int]) -> dict[int, PjUnit]:
    if not pjt_seqs:
        return {}
    return {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq.in_(pjt_seqs)).order_by(PjUnit.pjt_seq, PjUnit.unit_order))}


def unit_label(units: dict[int, PjUnit], unit_seq: int | None) -> str | None:
    if unit_seq is None or unit_seq == ALL_UNITS:
        return None
    if unit_seq == 0:
        return UNIT_COMMON_NAME
    u = units.get(unit_seq)
    return (u.unit_name or u.unit_no) if u else None


def _unit_order(units: dict[int, PjUnit], unit_seq: int) -> int:
    u = units.get(unit_seq)
    return -1 if unit_seq <= 0 else (u.unit_order if u else 10**6)


# ------------------------------------------------------------------ 프로젝트별원가조회 (5.21)

def outsourcing_cost_accts(s: Session) -> set[int]:
    """`그중 외주가공비`: 구분 칸 `co_cost_acct.is_outsource`가 켜진 원가계정(05 계정과목 `(제)외주가공비`에서 만든 것이 처음에 켜진다). 이름을 보지 않는다."""
    return set(s.scalars(select(CoCostAcct.cost_acct_seq).where(CoCostAcct.is_outsource.is_(True))))


def pjt_cost_rows(s: Session, scope: dict[int, PjProject], *, ym_from: str, ym_to: str, by_unit: bool) -> list[dict]:
    """위 시트. 호기별로보기가 꺼지면 프로젝트 한 줄(`unit_seq` = -1), 켜지면 호기마다 한 줄(공통 잔여는 `unit_seq` = 0).

    출처는 `co_unit_cost`(6.17절)다.
    - 전월재공금액 = 기간의 **첫 달**(그 프로젝트·호기가 결과를 가진 가장 이른 달) `begin_wip`의 합, 기말재공금액 = 기간의 **마지막 달** `end_wip`의 합.
    - 당월투입금액 = 기간 `direct_amt + alloc_amt`(원가요소별 재료비·노무비·경비), 그중 호기직접 = `direct_amt`, 그중 공통배부 = `alloc_amt`.
    - 매출원가 = 기간 `cogs_amt`, 누계투입금액 = 끝 달까지(처음부터) `direct_amt + alloc_amt`.
    - 그중 외주가공비 = 같은 기간 `co_pjt_cost`(잠정 집계 제외) 가운데 외주가공비 원가계정 금액.
    - `balanced` = 전월재공금액 + 당월투입금액 − 매출원가 = 기말재공금액(검증식).
    """
    if not scope:
        return []
    seqs = list(scope)
    elem_of = {code("8003", n, session=s): n for n in ELEMS}
    units = _units_of(s, seqs)
    groups: dict[tuple[int, int], list[CoUnitCost]] = defaultdict(list)
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.pjt_seq.in_(seqs), CoUnitCost.yyyymm <= ym_to)):
        groups[(r.pjt_seq, (r.unit_seq or 0) if by_unit else ALL_UNITS)].append(r)
    out_acc = outsourcing_cost_accts(s)
    ext: dict[tuple[int, int], int] = defaultdict(int)
    if out_acc:
        for r in s.scalars(select(CoPjtCost).where(CoPjtCost.pjt_seq.in_(seqs), CoPjtCost.yyyymm >= ym_from, CoPjtCost.yyyymm <= ym_to,
                                                   CoPjtCost.is_provisional == False,  # noqa: E712
                                                   CoPjtCost.cost_acct_seq.in_(out_acc))):
            ext[(r.pjt_seq, (r.unit_seq or 0) if by_unit else ALL_UNITS)] += int(r.amt or 0)
    rows = []
    for (pjt, unit), rs_ in groups.items():
        per = [r for r in rs_ if r.yyyymm >= ym_from]
        if not per:
            continue
        first, last = min(r.yyyymm for r in per), max(r.yyyymm for r in per)
        inp = {n: 0 for n in ELEMS}
        for r in per:
            n = elem_of.get(r.cost_elem)
            if n:
                inp[n] += int(r.direct_amt or 0) + int(r.alloc_amt or 0)
        input_amt = sum(inp.values())
        begin = sum(int(r.begin_wip or 0) for r in per if r.yyyymm == first)
        end = sum(int(r.end_wip or 0) for r in per if r.yyyymm == last)
        cogs = sum(int(r.cogs_amt or 0) for r in per)
        p = scope[pjt]
        rows.append({"pjt_seq": pjt, "unit_seq": unit, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "unit_name": unit_label(units, unit) if by_unit else None,
                     "begin_wip": begin, "input_amt": input_amt, "mat_amt": inp["재료비"], "labor_amt": inp["노무비"], "exp_amt": inp["경비"],
                     "outsrc_amt": ext.get((pjt, unit), 0), "direct_amt": sum(int(r.direct_amt or 0) for r in per),
                     "alloc_amt": sum(int(r.alloc_amt or 0) for r in per), "cogs_amt": cogs, "end_wip": end,
                     "cum_amt": sum(int(r.direct_amt or 0) + int(r.alloc_amt or 0) for r in rs_),
                     "balanced": begin + input_amt - cogs == end, "_order": _unit_order(units, unit)})
    rows.sort(key=lambda r: (r["pjt_no"], r["_order"]))
    for r in rows:
        r.pop("_order")
    return rows


def pjt_cost_detail(s: Session, pjt_seq: int, unit_seq: int, *, ym_from: str, ym_to: str) -> list[dict]:
    """아래 시트(위 행을 고르면). `unit_seq` -1은 프로젝트 전체, 0은 호기 없는 공통, 그 밖은 그 호기.

    `co_pjt_cost`(6.15절)를 예산과목 × 원가계정 × 원가요소 × 원천으로 모은다. 당월금액 = 기간, 누계금액 = 끝 달까지.
    일일 잠정 집계(`is_provisional`)는 결산 확정 값이 아니라 뺀다. 호기배부의 짝(공통에서 빠지는 음수 행 + 호기에 들어가는 양수 행)은
    프로젝트 전체로 보면 합이 0이라 두 금액이 모두 0인 줄은 내지 않는다.
    """
    q = select(CoPjtCost).where(CoPjtCost.pjt_seq == pjt_seq, CoPjtCost.yyyymm <= ym_to, CoPjtCost.is_provisional == False)  # noqa: E712
    if unit_seq == 0:
        q = q.where(or_(CoPjtCost.unit_seq.is_(None), CoPjtCost.unit_seq == 0))
    elif unit_seq > 0:
        q = q.where(CoPjtCost.unit_seq == unit_seq)
    acc: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for r in s.scalars(q):
        k = (r.budget_acct_seq, r.cost_acct_seq, r.cost_elem, r.src_kind)
        acc[k][1] += int(r.amt or 0)
        if r.yyyymm >= ym_from:
            acc[k][0] += int(r.amt or 0)
    budget = {b.budget_acct_seq: b for b in s.scalars(select(PjBudgetAcct))}
    cost_names = {c.cost_acct_seq: c.cost_acct_name for c in s.scalars(select(CoCostAcct))}
    rows = []
    for (ba, ca, elem, src), (cur, cum) in acc.items():
        if cur == 0 and cum == 0:
            continue
        b = budget.get(ba) if ba else None
        rows.append({"budget_acct_seq": ba, "budget_acct_nm": b.acct_name if b else "기타금액", "cost_acct_seq": ca,
                     "cost_acct_nm": cost_names.get(ca), "cost_elem": elem, "cost_elem_nm": code_name(elem, session=s),
                     "src_kind": src, "src_kind_nm": code_name(src, session=s), "cur_amt": cur, "cum_amt": cum,
                     "_o": (b.sort_no or 0, b.budget_acct_seq) if b else (10**9, 0)})
    rows.sort(key=lambda r: (r["_o"], r["cost_acct_nm"] or "", r["src_kind"] or ""))
    for i, r in enumerate(rows, start=1):
        r.pop("_o")
        r["serl"] = i
    return rows


# ------------------------------------------------------------------ 프로젝트재공현황 (5.22)

def wip_account_seq(s: Session) -> int | None:
    """재공품 계정: 원가전표대체계정(3.5절)의 `프로젝트 재공품계정`, 없으면 이름이 `재공품`인 계정."""
    r = s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == "프로젝트 재공품계정", CoSlipAcct.use_yn == True)).first()  # noqa: E712
    if r is not None and r.acct_seq:
        return r.acct_seq
    return s.scalar(select(AcAccount.acct_seq).where(AcAccount.acct_name == "재공품"))


def gl_balance(s: Session, acc_unit_seq: int, acct_seq: int, yyyymm: str, *, approved_only: bool = True) -> int:
    """계정의 차변 − 대변 누계(회계일이 그 달 끝날 이전)."""
    q = (select(func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0))
         .join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq)
         .where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlipRow.acct_seq == acct_seq, AcSlip.acct_date < rs.ym_next_start(yyyymm)))
    if approved_only:
        q = q.where(AcSlip.is_approved == True)  # noqa: E712
    dr, cr = s.execute(q).one()
    return int(dr) - int(cr)


def pjt_wip_rows(s: Session, scope: dict[int, PjProject], *, yyyymm: str) -> list[dict]:
    """기준연월의 기말재공(`co_unit_cost.end_wip`)을 프로젝트 × 호기로 낸다. 기말재공이 0인 줄은 뺀다.

    재공 경과월수 = 기준연월 − 그 프로젝트·호기가 원가 결과를 처음 가진 달(처음 달이면 0) [자체].
    """
    if not scope:
        return []
    seqs = list(scope)
    elem_of = {code("8003", n, session=s): n for n in ELEMS}
    units = _units_of(s, seqs)
    first: dict[tuple[int, int], str] = {}
    cur: dict[tuple[int, int], dict[str, int]] = {}
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.pjt_seq.in_(seqs), CoUnitCost.yyyymm <= yyyymm)):
        k = (r.pjt_seq, r.unit_seq or 0)
        first[k] = min(first.get(k, r.yyyymm), r.yyyymm)
        if r.yyyymm == yyyymm:
            d = cur.setdefault(k, {n: 0 for n in ELEMS})
            n = elem_of.get(r.cost_elem)
            if n:
                d[n] += int(r.end_wip or 0)
    rows = []
    for (pjt, unit), d in cur.items():
        total = sum(d.values())
        if total == 0:
            continue
        p, u = scope[pjt], units.get(unit)
        rows.append({"pjt_seq": pjt, "unit_seq": unit, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "unit_name": unit_label(units, unit),
                     "deliv_plan_date": u.deliv_plan_date if u else None, "deliv_date": u.deliv_date if u else None,
                     "end_wip": total, "mat_amt": d["재료비"], "labor_amt": d["노무비"], "exp_amt": d["경비"],
                     "wip_months": months_between(first[(pjt, unit)], yyyymm), "_order": _unit_order(units, unit)})
    rows.sort(key=lambda r: (r["pjt_no"], r["_order"]))
    for r in rows:
        r.pop("_order")
    return rows


# ------------------------------------------------------------------ 프로젝트매출원가조회 (5.23)

def pjt_cogs_rows(s: Session, scope: dict[int, PjProject], *, acc_unit_seq: int, ym_from: str, ym_to: str) -> list[dict]:
    """프로젝트 × 호기 × 원가연월마다 한 줄. `co_unit_cost.cogs_amt`가 0이 아닌 호기만 나온다(매출원가계상률 1인 호기).

    - 매출원가 재료비·노무비·경비는 원가요소별 `cogs_amt`, 매출원가는 그 합.
    - 매출액 = 그 달 승인된 매출(수익 계정) 전표 행의 (대변 − 차변) 가운데 프로젝트·호기가 같은 것(05 7.2절 3번 세금계산서(매출) 등). 호기 없는 줄(0)은 호기가 빈 행.
    - 매출총이익 = 매출액 − 매출원가, 이익률 = 매출총이익 ÷ 매출액 × 100(매출액이 0이면 비움).
    - 매출원가계상시점 = 프로젝트유형의 `cogs_point_cd`(비면 `매출액 발생시`), 납품일 = `co_unit_cost.deliv_date`(없으면 02 `pj_unit.deliv_date`).
    - 전표번호 = 그 결산 실행의 `co_cogs_slip` 중 전표처리구분이 `프로젝트매출원가`인 행의 전표(호기마다 한 행).
    """
    if not scope:
        return []
    seqs = list(scope)
    elem_of = {code("8003", n, session=s): n for n in ELEMS}
    units = _units_of(s, seqs)
    types = {t.type_seq: t for t in s.scalars(select(PjType))}
    groups: dict[tuple[str, int, int], dict[str, Any]] = {}
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.pjt_seq.in_(seqs), CoUnitCost.yyyymm >= ym_from, CoUnitCost.yyyymm <= ym_to)):
        g = groups.setdefault((r.yyyymm, r.pjt_seq, r.unit_seq or 0), {"runs": set(), "deliv": None, "cogs": {n: 0 for n in ELEMS}, "any": False})
        g["runs"].add(r.run_seq)
        g["deliv"] = g["deliv"] or r.deliv_date
        n = elem_of.get(r.cost_elem)
        if n:
            g["cogs"][n] += int(r.cogs_amt or 0)
        if int(r.cogs_amt or 0) != 0:
            g["any"] = True
    sales: dict[tuple[str, int, int], int] = defaultdict(int)
    if groups:
        rev = code("3009", "수익", session=s)
        q = (select(AcSlip.acct_date, AcSlipRow.pjt_seq, AcSlipRow.unit_seq, AcSlipRow.dr_amt, AcSlipRow.cr_amt)
             .join(AcSlipRow, AcSlipRow.slip_seq == AcSlip.slip_seq).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
             .where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlip.is_approved == True, AcAccount.acct_class == rev,  # noqa: E712
                    AcSlip.acct_date >= rs.ym_start(ym_from), AcSlip.acct_date < rs.ym_next_start(ym_to), AcSlipRow.pjt_seq.in_(seqs)))
        for d, pjt, unit, dr, cr in s.execute(q):
            sales[(d.strftime("%Y%m"), pjt, unit or 0)] += int(cr or 0) - int(dr or 0)
    run_slips: dict[tuple[int, int, int], int] = {}
    runs = {r for g in groups.values() for r in g["runs"] if r}
    if runs:
        for c in s.scalars(select(CoCogsSlip).where(CoCogsSlip.run_seq.in_(runs), CoCogsSlip.slip_kind == COGS_SLIP_KIND)):
            if c.slip_seq:
                run_slips[(c.run_seq, c.pjt_seq or 0, c.unit_seq or 0)] = c.slip_seq
    slip_no = {x.slip_seq: x.slip_no for x in s.scalars(select(AcSlip).where(AcSlip.slip_seq.in_(set(run_slips.values()) or {-1})))}
    rows = []
    for (ym, pjt, unit), g in groups.items():
        if not g["any"]:
            continue
        p, u = scope[pjt], units.get(unit)
        t = types.get(p.type_seq)
        cogs = sum(g["cogs"].values())
        sale = sales.get((ym, pjt, unit), 0)
        slip_seq = next((run_slips[(run, pjt, unit)] for run in g["runs"] if (run, pjt, unit) in run_slips), None)
        gross = sale - cogs
        rows.append({"yyyymm": ym, "pjt_seq": pjt, "unit_seq": unit, "pjt_no": p.pjt_no, "unit_name": unit_label(units, unit),
                     "cogs_point_nm": (code_name(t.cogs_point_cd, session=s) if t and t.cogs_point_cd else None) or DEFAULT_COGS_POINT,
                     "deliv_date": g["deliv"] or (u.deliv_date if u else None), "sales_amt": sale, "cogs_amt": cogs,
                     "mat_amt": g["cogs"]["재료비"], "labor_amt": g["cogs"]["노무비"], "exp_amt": g["cogs"]["경비"], "gross_amt": gross,
                     "profit_rate": (Decimal(gross) * 100 / Decimal(sale)).quantize(Decimal("0.01")) if sale else None,
                     "slip_seq": slip_seq, "slip_no": slip_no.get(slip_seq), "_order": _unit_order(units, unit)})
    rows.sort(key=lambda r: (r["yyyymm"], r["pjt_no"], r["_order"]))
    for r in rows:
        r.pop("_order")
    return rows


# ------------------------------------------------------------------ 재무/원가계정별금액비교조회 (5.24)

def _cost_account_map(s: Session) -> dict[int, tuple[int, str | None, str]]:
    """원가계정 → (계정과목, 비용구분, 원가계정 이름)."""
    accts = {a.acct_seq: a for a in s.scalars(select(AcAccount))}
    out = {}
    for c in s.scalars(select(CoCostAcct)):
        a = accts.get(c.acct_seq)
        out[c.cost_acct_seq] = (c.acct_seq, c.cost_type or (a.cost_type if a else None), c.cost_acct_name)
    return out


def _fin_amounts(s: Session, acc_unit_seq: int, yyyymm: str, scope_accts: set[int]) -> dict[tuple[int, str | None, int], int]:
    """재무회계금액: 승인 전표의 원가 범위 계정 행(그 달)의 차변 − 대변을 (계정, 비용구분, 코스트센터)로 모은다. 코스트센터가 없으면 0.
    결산이 만든 전표(`close_run_seq`가 있는 재료비대체·원가·매출원가 전표)는 뺀다 — 원가금액(회계실적 집계)도 그 전표를 세지 않으므로
    넣으면 재료비대체의 원재료비가 차이로 남는다(NEEDS 6절 표 4번의 "회계실적 집계와 같은 원천")."""
    if not scope_accts:
        return {}
    q = (select(AcSlipRow.acct_seq, func.coalesce(AcSlipRow.cost_type, AcAccount.cost_type), AcSlipRow.cc_seq,
                func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0))
         .join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
         .where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlip.is_approved == True, AcSlipRow.acct_seq.in_(scope_accts),  # noqa: E712
                AcSlip.close_run_seq.is_(None),
                AcSlip.acct_date >= rs.ym_start(yyyymm), AcSlip.acct_date < rs.ym_next_start(yyyymm))
         .group_by(AcSlipRow.acct_seq, func.coalesce(AcSlipRow.cost_type, AcAccount.cost_type), AcSlipRow.cc_seq))
    return {(a, ct, cc or 0): int(dr) - int(cr) for a, ct, cc, dr, cr in s.execute(q)}


def _cost_amounts(s: Session, acc_unit_seq: int, yyyymm: str) -> tuple[dict[tuple[int, str | None, int], int], dict[tuple[int, str | None, int, int], int]]:
    """원가금액: 그 달 결산 실행(`co_close_run`)의 `co_cc_cost` 자체발생액(6.12절)을 (계정, 비용구분, 코스트센터)와
    (계정, 비용구분, 코스트센터, 원가계정)으로 모은다."""
    runs = list(s.scalars(select(CoCloseRun.run_seq).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.yyyymm == yyyymm)))
    by_cc: dict = defaultdict(int)
    by_ca: dict = defaultdict(int)
    if not runs:
        return by_cc, by_ca
    cmap = _cost_account_map(s)
    own = code("8006", "자체발생", session=s)
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq.in_(runs), CoCcCost.amt_kind == own)):
        m = cmap.get(r.cost_acct_seq)
        if m is None:
            continue
        by_cc[(m[0], m[1], r.cc_seq or 0)] += int(r.amt or 0)
        by_ca[(m[0], m[1], r.cc_seq or 0, r.cost_acct_seq)] += int(r.amt or 0)
    return by_cc, by_ca


def _scope_accts(s: Session) -> set[int]:
    return {m[0] for m in _cost_account_map(s).values()}


def compare_account_rows(s: Session, *, acc_unit_seq: int, yyyymm: str, acct_seq: int | None = None, cost_type: str | None = None) -> list[dict]:
    """왼쪽 시트: 계정과목 × 비용구분의 재무회계금액·원가금액·차이금액(재무 − 원가). 원가계정범위(`co_cost_acct`)에 든 계정만 나온다."""
    check_ym(yyyymm, "원가연월")
    scope = _scope_accts(s)
    fin = _fin_amounts(s, acc_unit_seq, yyyymm, scope)
    cost, _ = _cost_amounts(s, acc_unit_seq, yyyymm)
    sums: dict[tuple[int, str | None], list[int]] = defaultdict(lambda: [0, 0])
    for (a, ct, _cc), v in fin.items():
        sums[(a, ct)][0] += v
    for (a, ct, _cc), v in cost.items():
        sums[(a, ct)][1] += v
    accts = {a.acct_seq: a for a in s.scalars(select(AcAccount).where(AcAccount.acct_seq.in_(set(k[0] for k in sums) or {-1})))}
    rows = []
    for (a, ct), (f, c) in sums.items():
        if (acct_seq and a != int(acct_seq)) or (cost_type and ct != cost_type):
            continue
        ac = accts[a]
        rows.append({"acct_seq": a, "acct_code": ac.acct_code, "acct_name": ac.acct_name, "cost_type": ct, "fin_amt": f, "cost_amt": c, "diff_amt": f - c})
    rows.sort(key=lambda r: (r["acct_code"], r["cost_type"] or ""))
    return rows


def compare_cc_rows(s: Session, *, acc_unit_seq: int, yyyymm: str, acct_seq: int, cost_type: str | None) -> list[dict]:
    """오른쪽 위: 고른 계정의 코스트센터별 같은 열. 코스트센터가 없는 행은 `cc_seq` 0(`코스트센터 없음`)."""
    fin = _fin_amounts(s, acc_unit_seq, yyyymm, {acct_seq})
    cost, _ = _cost_amounts(s, acc_unit_seq, yyyymm)
    sums: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for (a, ct, cc), v in fin.items():
        if a == acct_seq and ct == cost_type:
            sums[cc][0] += v
    for (a, ct, cc), v in cost.items():
        if a == acct_seq and ct == cost_type:
            sums[cc][1] += v
    ccs = {c.cc_seq: c for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_seq.in_(set(sums) or {-1})))}
    rows = []
    for cc, (f, c) in sums.items():
        x = ccs.get(cc)
        rows.append({"acct_seq": acct_seq, "cost_type": cost_type, "cc_seq": cc, "cc_code": x.cc_code if x else None,
                     "cc_name": x.cc_name if x else "코스트센터 없음", "fin_amt": f, "cost_amt": c, "diff_amt": f - c})
    rows.sort(key=lambda r: (r["cc_code"] or "~", r["cc_seq"]))
    return rows


def compare_cost_acct_rows(s: Session, *, acc_unit_seq: int, yyyymm: str, acct_seq: int, cost_type: str | None, cc_seq: int) -> list[dict]:
    """오른쪽 아래: 고른 계정·코스트센터의 원가계정과목별 원가금액."""
    _, by_ca = _cost_amounts(s, acc_unit_seq, yyyymm)
    cmap = _cost_account_map(s)
    rows = [{"cost_acct_seq": ca, "cost_acct_nm": cmap[ca][2], "amt": v}
            for (a, ct, cc, ca), v in by_ca.items() if a == acct_seq and ct == cost_type and cc == cc_seq]
    rows.sort(key=lambda r: r["cost_acct_nm"] or "")
    return rows


# ------------------------------------------------------------------ 재무제표조회 (5.25)

_FORMULA_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b}


def eval_formula(formula: str, variables: dict[str, int]) -> int:
    """`A+B-C` 꼴 산식을 계산한다(변수 이름 → 금액). 더하기·빼기·곱하기·괄호·단항 마이너스만 받는다."""
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as e:
        raise Invalid(f"산식을 읽을 수 없습니다: {formula}") from e

    def ev(n: ast.AST) -> int:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.BinOp) and type(n.op) in _FORMULA_OPS:
            return _FORMULA_OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.Name):
            if n.id not in variables:
                raise Invalid(f"산식 변수 {n.id}의 값이 없습니다: {formula}")
            return variables[n.id]
        if isinstance(n, ast.Constant) and isinstance(n.value, int):
            return n.value
        raise Invalid(f"산식을 읽을 수 없습니다: {formula}")

    return ev(tree)


def parse_vars(text: str | None) -> dict[str, int]:
    """`A=1;B=2` → {"A": 1, "B": 2}."""
    out = {}
    for part in (text or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip().isdigit():
                out[k.strip()] = int(v)
    return out


def pick_struct(s: Session, fs_kind: str, yyyymm: str) -> CoProfitStruct:
    """재무제표종류의 기본양식. 적용기간에 드는 것을 먼저 본다(5.25절)."""
    forms = list(s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == fs_kind, CoProfitStruct.is_default == True)  # noqa: E712
                           .order_by(CoProfitStruct.struct_seq)))
    for f in forms:
        if (f.apply_from or "000000") <= yyyymm <= (f.apply_to or "999999"):
            return f
    if forms:
        return forms[0]
    raise Invalid(f"{fs_kind}의 기본양식이 없습니다.")


def _balances(s: Session, acc_unit_seq: int, ym_from: str, ym_to: str, approved_only: bool) -> dict[int, dict[str, int]]:
    """05 시산표(`ac.report_services.trial_balance`)와 같은 계산에서 계정별 기초·당기·기말(차변 − 대변)을 얻는다."""
    rows, _ = rs.trial_balance(s, acc_unit_seq=acc_unit_seq, ym_from=ym_from, ym_to=ym_to, approved_only=approved_only)
    return {r["acct_seq"]: {"open": r["open_dr"] - r["open_cr"], "flow": r["dr_amt"] - r["cr_amt"], "end": r["end_dr"] - r["end_cr"]} for r in rows}


def fs_amounts(s: Session, struct: CoProfitStruct, *, acc_unit_seq: int, ym_from: str, ym_to: str, approved_only: bool = True) -> dict[int, int]:
    """양식 항목(`row_seq`)마다의 금액.

    - 계정 행(`계정과목`·`원가계정과목`): 그 기간 계정의 차변 − 대변을 잔액방향(`bal_side`)이 +가 되게 부호를 맞춘 값(수익·부채는 대변 − 차변).
    - 재무제표항목: 산식(`calc_type` 산식)이면 `formula`를 `formula_vars`로 계산, 아니면 아래 계정·항목의 합(자식 행의 `sign`을 곱한다).
      아래 계정이 없는 `기초재공품`·`기말재공품`은 재공품 계정의 기간 앞·끝 잔액(05 시산표의 기초·기말), 그 밖(`타계정대체` 등)은 0 [자체].
    """
    bal = _balances(s, acc_unit_seq, ym_from, ym_to, approved_only)
    accts = {a.acct_seq: a for a in s.scalars(select(AcAccount))}
    cmap = _cost_account_map(s)
    rows = {r.row_seq: r for r in s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == struct.struct_seq))}
    children: dict[int, list[CoProfitStructRow]] = defaultdict(list)
    for r in rows.values():
        if r.parent_row_seq:
            children[r.parent_row_seq].append(r)
    for lst in children.values():
        lst.sort(key=lambda x: (x.sort_no or 0, x.row_seq))
    wip = wip_account_seq(s)
    memo: dict[int, int] = {}

    def acct_amount(acct_seq: int | None) -> int:
        a = accts.get(acct_seq) if acct_seq else None
        if a is None or acct_seq not in bal:
            return 0
        return (1 if a.bal_side == "D" else -1) * bal[acct_seq]["flow"]

    def amount(row_seq: int, trail: tuple = ()) -> int:
        if row_seq in memo:
            return memo[row_seq]
        if row_seq in trail:
            raise Invalid("재무제표 양식의 항목이 서로를 가리킵니다.")
        r = rows[row_seq]
        if r.item_kind in ("계정과목", "원가계정과목"):
            acct = r.acct_seq or (cmap[r.cost_acct_seq][0] if r.cost_acct_seq in cmap else None)
            v = acct_amount(acct)
        elif r.calc_type == "산식" and r.formula:
            v = eval_formula(r.formula, {k: amount(x, trail + (row_seq,)) for k, x in parse_vars(r.formula_vars).items()})
        elif children.get(row_seq):
            v = sum(amount(c.row_seq, trail + (row_seq,)) * (c.sign if c.sign is not None else 1) for c in children[row_seq])
        elif "기초재공품" in r.item_name and wip in bal:
            v = bal[wip]["open"]
        elif "기말재공품" in r.item_name and wip in bal:
            v = bal[wip]["end"]
        else:
            v = 0
        memo[row_seq] = v
        return v

    return {seq: amount(seq) for seq in rows}


def fs_rows(s: Session, *, acc_unit_seq: int, ym_from: str, ym_to: str, fs_kind: str, approved_only: bool = True) -> list[dict]:
    """재무제표 한 장. 당기 = ym_from~ym_to, 전기 = 그 기간을 1년 앞으로 옮긴 같은 기간 [자체].

    양식(`co_profit_struct_row`)을 트리 순서로 펼치고 `level`(0부터)을 준다. 매단 계정 행은 당기·전기 금액이 모두 0이면 뺀다.
    """
    ym_from, ym_to = check_period(ym_from, ym_to)
    struct = pick_struct(s, fs_kind, ym_to)
    cur = fs_amounts(s, struct, acc_unit_seq=acc_unit_seq, ym_from=ym_from, ym_to=ym_to, approved_only=approved_only)
    prev = fs_amounts(s, struct, acc_unit_seq=acc_unit_seq, ym_from=ym_add(ym_from, -12), ym_to=ym_add(ym_to, -12), approved_only=approved_only)
    rows = list(s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == struct.struct_seq)))
    kids: dict[int | None, list[CoProfitStructRow]] = defaultdict(list)
    for r in rows:
        kids[r.parent_row_seq or None].append(r)
    for lst in kids.values():
        lst.sort(key=lambda x: (x.sort_no or 0, x.row_seq))
    out: list[dict] = []

    def walk(parent: int | None, level: int) -> None:
        for r in kids.get(parent, []):
            is_acct = r.item_kind in ("계정과목", "원가계정과목")
            if is_acct and cur[r.row_seq] == 0 and prev[r.row_seq] == 0:
                continue
            out.append({"row_seq": r.row_seq, "level": level, "item_kind": r.item_kind, "item_name": r.item_name,
                        "acct_seq": r.acct_seq if is_acct else None, "cur_amt": cur[r.row_seq], "prev_amt": prev[r.row_seq]})
            walk(r.row_seq, level + 1)

    walk(None, 0)
    return out


# ------------------------------------------------------------------ 프로젝트예산대비실적현황 (5.26, 7.9)

BUDGET_GROUP_MAT, BUDGET_GROUP_EXP, BUDGET_GROUP_ETC = "재료비", "경비", "기타금액"
STAGES = ("both", "appro", "cost")


def budget_group(class_name: str | None) -> str:
    """위 시트의 세 묶음: 예산분류 `재료비`·`경비`, 그 밖(노무비·외주비 분류, 예산구조에 없는 원가계정)은 기타금액 [자체]."""
    return class_name if class_name in (BUDGET_GROUP_MAT, BUDGET_GROUP_EXP) else BUDGET_GROUP_ETC


def _budget_tree(s: Session) -> tuple[dict[int, PjBudgetAcct], dict[int, str | None]]:
    accts = {b.budget_acct_seq: b for b in s.scalars(select(PjBudgetAcct))}
    cls = {}
    for seq, b in accts.items():
        top = accts.get(b.parent_seq) if b.parent_seq else b
        cls[seq] = top.acct_name if top else None
    return accts, cls


def _rate(num: int, den: int | None) -> Decimal | None:
    return (Decimal(num) * 100 / Decimal(den)).quantize(Decimal("0.01")) if den else None


def budget_actual_rows(s: Session, scope: dict[int, PjProject], *, yyyymm: str) -> list[dict]:
    """위 시트. 프로젝트마다 재료비·경비·기타금액·합계의 (예산금액, 실적금액).

    - 예산금액 = **지금 확정된 최종 차수**의 실행예산(`pj.services.confirmed_budget_amounts`)의 과목 금액. 확정된 차수가 없으면 0이다(②).
    - 실적금액 = 원가 단계 누계 `co_pjt_budget_actual.cost_cum`(기준연월 행. ①). 행이 없으면 0.
    - 구조에 없는 원가계정(`budget_acct_seq` 0)은 기타금액이다(③).
    - `provisional` = 그 달 행이 없거나 `is_final`이 아닌 행이 있으면 참(결산 전 달은 `잠정`).
    확정되지 않은(작성 중) 프로젝트는 예산이 없어 나오지 않는다.
    """
    seqs = [p for p, x in scope.items() if x.is_confirmed]
    if not seqs:
        return []
    accts, cls = _budget_tree(s)
    actual: dict[int, list[CoPjtBudgetActual]] = defaultdict(list)
    for a in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == yyyymm, CoPjtBudgetActual.pjt_seq.in_(seqs))):
        actual[a.pjt_seq].append(a)
    types = {t.type_seq: t.type_name for t in s.scalars(select(PjType))}
    rows = []
    for pjt in seqs:
        p = scope[pjt]
        conf = pj.confirmed_budget_amounts(s, pjt)
        g = {k: [0, 0] for k in (BUDGET_GROUP_MAT, BUDGET_GROUP_EXP, BUDGET_GROUP_ETC)}
        for ba, amt in ((conf or {}).get("rows") or {}).items():
            g[budget_group(cls.get(ba))][0] += int(amt or 0)
        for a in actual.get(pjt, []):
            g[budget_group(cls.get(a.budget_acct_seq) if a.budget_acct_seq else None)][1] += int(a.cost_cum or 0)
        rows.append({"pjt_seq": pjt, "type_seq": p.type_seq, "type_name": types.get(p.type_seq), "pjt_no": p.pjt_no, "pjt_name": p.pjt_name,
                     "plan_from": p.plan_from, "plan_to": p.plan_to, "resp_emp_seq": p.resp_emp_seq, "resp_dept_seq": p.resp_dept_seq,
                     "mat_budget": g[BUDGET_GROUP_MAT][0], "mat_actual": g[BUDGET_GROUP_MAT][1],
                     "exp_budget": g[BUDGET_GROUP_EXP][0], "exp_actual": g[BUDGET_GROUP_EXP][1],
                     "etc_budget": g[BUDGET_GROUP_ETC][0], "etc_actual": g[BUDGET_GROUP_ETC][1],
                     "tot_budget": sum(v[0] for v in g.values()), "tot_actual": sum(v[1] for v in g.values()),
                     "provisional": (not actual.get(pjt)) or any(not a.is_final for a in actual[pjt]),
                     "budget_rev": (conf or {}).get("rev")})
    return rows


def budget_actual_detail(s: Session, pjt_seq: int, *, yyyymm: str, by_unit: bool = False) -> tuple[list[dict], list[dict]]:
    """아래 시트(실적상세조회). 반환: (행들, 호기 열 목록 `[{"name", "label", "unit_seq"}]` — 호기별로보기가 아니면 빈 목록).

    행 = 확정 최종 차수의 예산과목 + 그 달 `co_pjt_budget_actual`에 있는 과목(구조 밖 원가계정 0은 `기타금액`).
    품의 집행률 = 품의 누계 ÷ 예산, 원가 집행률 = 원가 누계 ÷ 예산, 잔여예산 = 예산 − max(품의 누계, 원가 누계)(7.9절).
    호기별로보기: 원가 단계 누계를 `co_pjt_cost`(잠정 집계 제외, 끝 달까지)의 호기별 합으로 나눈다. 호기가 없는 공통은 `unit_0` 열.
    """
    accts, cls = _budget_tree(s)
    conf = pj.confirmed_budget_amounts(s, pjt_seq)
    actual = {a.budget_acct_seq: a for a in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == yyyymm, CoPjtBudgetActual.pjt_seq == pjt_seq))}
    seqs = set(((conf or {}).get("rows") or {})) | set(actual)
    unit_cols: list[dict] = []
    per_unit: dict[tuple[int, int], int] = defaultdict(int)
    if by_unit:
        for r in s.scalars(select(CoPjtCost).where(CoPjtCost.pjt_seq == pjt_seq, CoPjtCost.yyyymm <= yyyymm, CoPjtCost.is_provisional == False)):  # noqa: E712
            per_unit[(r.budget_acct_seq or 0, r.unit_seq or 0)] += int(r.amt or 0)
        units = _units_of(s, [pjt_seq])
        used = {u for (_a, u), v in per_unit.items() if v != 0}
        for u in sorted(used, key=lambda x: _unit_order(units, x)):
            unit_cols.append({"name": f"unit_{u}", "label": unit_label(units, u) or f"호기 {u}", "unit_seq": u})
        seqs |= {a for (a, _u) in per_unit if a}
    rows = []
    for ba in seqs:
        b = accts.get(ba) if ba else None
        budget = int(((conf or {}).get("rows") or {}).get(ba, 0) or 0)
        a = actual.get(ba)
        appro, cost = int(a.appro_cum or 0) if a else 0, int(a.cost_cum or 0) if a else 0
        row = {"budget_acct_seq": ba, "class_nm": cls.get(ba) if ba else None, "budget_acct_nm": b.acct_name if b else "기타금액",
               "budget_amt": budget, "appro_cum": appro, "appro_rate": _rate(appro, budget), "cost_cum": cost, "cost_rate": _rate(cost, budget),
               "remain_amt": budget - max(appro, cost), "_o": (b.sort_no or 0, ba) if b else (10**9, 0)}
        for c in unit_cols:
            row[c["name"]] = per_unit.get((ba or 0, c["unit_seq"]), 0)
        rows.append(row)
    rows.sort(key=lambda r: r["_o"])
    for r in rows:
        r.pop("_o")
    return rows, unit_cols


# ------------------------------------------------------------------ 화면 공통

def project_jump(s: Session, user: Principal, rows: list[dict]) -> dict:
    """프로젝트 행 → 프로젝트입력(02 S15). 있는 문서라 `key`다(프로젝트조회의 Jump와 같다). 권한이 없으면 `Forbidden`."""
    r = rows[0] if rows else {}
    if not r.get("pjt_seq"):
        raise Invalid("프로젝트 행을 고르십시오.")
    pjt = int(r["pjt_seq"])
    if not pj.has_project_access(s, pjt, user):
        raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
    p = pj.current_project(s, pjt)
    if p is None:
        raise Invalid("프로젝트를 찾을 수 없습니다.")
    return {"program_id": "FrmWPJProject", "key": {"pjt_seq": p.pjt_seq, "rev": p.rev}}


def sum_total(rows: list[dict], fields: list[str], **extra: Any) -> dict:
    return {**{f: sum(int(r.get(f) or 0) for r in rows) for f in fields}, **extra}
