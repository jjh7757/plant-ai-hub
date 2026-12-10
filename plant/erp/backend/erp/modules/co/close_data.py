"""결산 단계들이 같이 쓰는 읽기 도우미 (ERP 06 4.2절, 7.3~7.6절). 쓰지 않는다.

- 다른 모듈의 테이블(01 `da_*`·`hr_emp`, 02 `pj_*`, 04 `pd_*`·`lg_*`, 05 `ac_*`)은 모델을 import해 읽기만 한다(9절 표).
- 금액은 `Decimal`로 계산하고 원 단위로 반올림한다(`round_won`). float를 쓰지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name

from ..da.models import DaBizUnit
from .models import CoCostAcct, CoCostCenter

ZERO = Decimal(0)
HUNDRED = Decimal(100)
RATE_Q = Decimal("0.00001")  # 배부 비율 소수 5자리(환경설정 5번)


def round_won(v: Decimal) -> int:
    """원화 금액: 원 단위 반올림(0.5는 올림)."""
    return int(Decimal(v).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def pct(value: Decimal, total: Decimal) -> Decimal:
    """비율(%) 소수 5자리. 금액 계산에는 쓰지 않는다(7.4절: 비율은 보이기만 하고 금액은 반올림하지 않은 비율로)."""
    return (Decimal(value) * HUNDRED / Decimal(total)).quantize(RATE_Q, rounding=ROUND_HALF_UP) if total else ZERO


def split_amount(total: int, weights: list[Decimal]) -> list[int]:
    """`total`을 `weights` 비율로 나눈다. 앞 행은 원 단위 반올림, 끝전은 마지막 행(7.4·7.6절). 합은 `total`과 1원도 다르지 않다."""
    w_sum = sum(weights, ZERO)
    if not weights or w_sum == 0:
        raise ValueError("배부기준값 합이 0입니다.")
    out, acc = [], 0
    for w in weights[:-1]:
        a = round_won(Decimal(total) * w / w_sum)
        out.append(a)
        acc += a
    out.append(total - acc)
    return out


def biz_units_of(s: Session, acc_unit_seq: int) -> list[int]:
    """회계단위에 속한 사업단위(사용중지 포함 — 지난 수불·실적도 센다)."""
    return list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc_unit_seq).order_by(DaBizUnit.biz_unit_seq)))


def active_biz_units(s: Session, acc_unit_seq: int) -> list[int]:
    return list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc_unit_seq, DaBizUnit.use_yn.is_(True))
                          .order_by(DaBizUnit.biz_unit_seq)))


# ------------------------------------------------------------------ 코스트센터

@dataclass
class CcInfo:
    cc_seq: int
    cc_code: str
    cc_name: str
    cls: str | None  # 코스트센터분류 이름
    pjt_seq: int | None  # 프로젝트 활동센터면 그 프로젝트
    use_yn: bool
    acc_unit_seq: int | None


def cost_centers(s: Session, acc_unit_seq: int) -> dict[int, CcInfo]:
    """그 회계단위(또는 회계단위가 비어 있는)의 코스트센터 전부."""
    out = {}
    for c in s.scalars(select(CoCostCenter).order_by(CoCostCenter.cc_code)):
        if c.acc_unit_seq not in (None, acc_unit_seq):
            continue
        out[c.cc_seq] = CcInfo(c.cc_seq, c.cc_code, c.cc_name, code_name(c.cc_class, session=s), c.src_pjt_seq, bool(c.use_yn), c.acc_unit_seq)
    return out


def activity_centers(s: Session) -> dict[int, int]:
    """프로젝트 → 활동센터(코스트센터유형 프로젝트)."""
    kind = code("8002", "프로젝트", session=s)
    return {c.src_pjt_seq: c.cc_seq for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == kind,
                                                                                    CoCostCenter.src_pjt_seq.is_not(None))
                                                         .order_by(CoCostCenter.cc_seq.desc()))}


def wc_cost_centers(s: Session) -> dict[int, int]:
    kind = code("8002", "WorkCenter", session=s)
    return {c.src_wc_seq: c.cc_seq for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == kind, CoCostCenter.src_wc_seq.is_not(None)))}


def dept_cost_centers(s: Session) -> dict[int, int]:
    kind = code("8002", "부서", session=s)
    return {c.src_dept_seq: c.cc_seq for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_kind == kind, CoCostCenter.src_dept_seq.is_not(None)))}


# ------------------------------------------------------------------ 원가계정·예산과목

class CostAcctMap:
    """재무 계정(+비용구분) → 원가계정(6.4절). 원가계정은 재무 계정에 비용구분을 붙인 것이라 (계정, 비용구분)으로 찾고,
    비용구분이 없으면 그 계정의 원가계정이 하나일 때 그것을 쓴다."""

    def __init__(self, s: Session):
        self.by_key: dict[tuple[int, str | None], CoCostAcct] = {}
        self.by_acct: dict[int, list[CoCostAcct]] = defaultdict(list)
        self.by_seq: dict[int, CoCostAcct] = {}
        for a in s.scalars(select(CoCostAcct).order_by(CoCostAcct.cost_acct_seq)):
            self.by_key.setdefault((a.acct_seq, a.cost_type), a)
            self.by_acct[a.acct_seq].append(a)
            self.by_seq[a.cost_acct_seq] = a
        self.elem_names = {}
        for a in self.by_seq.values():
            self.elem_names[a.cost_acct_seq] = code_name(a.cost_elem, session=s)

    def find(self, acct_seq: int, cost_type: str | None) -> CoCostAcct | None:
        a = self.by_key.get((acct_seq, cost_type))
        if a is None and len(self.by_acct.get(acct_seq, [])) == 1:
            a = self.by_acct[acct_seq][0]
        return a


def budget_accts(s: Session) -> dict[int, int]:
    """재무 계정 → 02 예산과목(3.8절: 예산구조가 예산과목 아래 원가계정과목을 매단다). 없으면 기타금액(NULL)."""
    from ..pj.models import PjBudgetStruct

    return {r.account_seq: r.budget_acct_seq for r in s.scalars(select(PjBudgetStruct))}


# ------------------------------------------------------------------ 공수 (4.2절 두 원천)

@dataclass
class LaborRow:
    from_cc: int | None  # 공수의 코스트센터: 작업공수는 워크센터, 인적자원 공수는 그 사원의 근무부서
    pjt_seq: int
    unit_seq: int | None
    hours: Decimal
    source: str  # "MES" | "PJ"
    label: str


def labor_hours(s: Session, acc_unit_seq: int, yyyymm: str, first: date, last: date) -> list[LaborRow]:
    """당월 프로젝트 공수(시간). 04 `pd_work_labor`(취소되지 않은 작업실적의 작업공수) + 02 `pj_res_actual`(승인공수를 시간으로 환산).

    두 원천은 겹치지 않는다(1.4절 4). 인적자원 공수의 시간 환산은 공수단위의 환산분자 ÷ 환산분모(기준단위 Man/Hour = 시간).
    """
    from ..pd.models import PdWorkLabor, PdWorkResult
    from ..pj.models import PjMhUnit, PjResActual, PjResource

    biz = biz_units_of(s, acc_unit_seq)
    wc_cc, dept_cc = wc_cost_centers(s), dept_cost_centers(s)
    out: list[LaborRow] = []
    q = (select(PdWorkLabor, PdWorkResult).join(PdWorkResult, PdWorkResult.result_seq == PdWorkLabor.result_seq)
         .where(PdWorkResult.is_canceled.is_(False), PdWorkLabor.pjt_seq.is_not(None), PdWorkResult.biz_unit_seq.in_(biz or [-1])))
    for lab, res in s.execute(q):
        d = lab.work_date or res.work_date
        if d is None or not first <= d <= last:
            continue
        hours = Decimal(str(lab.labor_hr)) if lab.labor_hr is not None else Decimal(int(lab.work_min or 0)) / Decimal(60)
        if hours == 0:
            continue
        wc = lab.wc_seq or res.wc_seq
        out.append(LaborRow(wc_cc.get(wc), lab.pjt_seq, lab.unit_seq, hours, "MES", f"작업실적 {res.result_no}"))
    units = {u.mh_unit_seq: u for u in s.scalars(select(PjMhUnit))}
    q2 = (select(PjResActual, PjResource).join(PjResource, PjResource.res_seq == PjResActual.res_seq)
          .where(PjResActual.work_ym == yyyymm, PjResActual.is_approved.is_(True), PjResActual.biz_unit_seq.in_(biz or [-1])))
    for act, res in s.execute(q2):
        mh = act.appr_mh if act.appr_mh is not None else act.work_mh
        if mh is None:
            continue
        u = units.get(act.mh_unit_seq)
        num, den = (Decimal(str(u.conv_num)), Decimal(str(u.conv_den))) if u else (Decimal(1), Decimal(1))
        hours = Decimal(str(mh)) * num / (den or Decimal(1))
        if hours == 0:
            continue
        out.append(LaborRow(dept_cc.get(res.work_dept_seq) if res.work_dept_seq else None, act.pjt_seq, act.unit_seq, hours, "PJ",
                            f"인적자원 {res.res_name}"))
    return out
