"""결산 결과 조회 화면(회계실적집계·배부내역·프로젝트재고금액상세) 테스트가 같이 쓰는 도우미.

결산 처리는 이 묶음이 아니라 다른 묶음이 만든다. 그래서 조회 화면 테스트는 결과 테이블(`co_close_run`, `co_cc_cost`, `co_pjt_cost`,
`co_unit_cost`, `co_pjt_stock_price`)에 행을 직접 넣어 시험한다. 칸의 뜻은 설계서 6절 표 그대로다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcAccount, AcSlipRow
from erp.modules.co.master_services import cost_scope_accounts
from erp.modules.co.models import CoCcCost, CoCloseRun, CoCostAcct, CoCostCenter, CoPjtCost, CoUnitCost
from erp.modules.da.models import DaAccUnit

from tests.ac.slipkit import make_slip


def acc_unit(s) -> int:
    return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq


def make_run(s, acc: int, ym: str, status: str = "완료") -> int:
    r = CoCloseRun(acc_unit_seq=acc, yyyymm=ym, close_kind=code("8004", "PJT", session=s), status=code("8005", status, session=s))
    s.add(r)
    s.flush()
    return r.run_seq


def cost_centers(s, cls: str, n: int = 2) -> list[int]:
    q = select(CoCostCenter).where(CoCostCenter.cc_class == code("8001", cls, session=s), CoCostCenter.use_yn == True).order_by(CoCostCenter.cc_code)  # noqa: E712
    out = [c.cc_seq for c in s.scalars(q)]
    assert len(out) >= n, f"{cls} 코스트센터가 모자랍니다"
    return out[:n]


def activity_center(s, pjt_seq: int) -> int:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == pjt_seq)).one().cc_seq


def cost_acct(s, name_part: str | None = None, *, cost_type: str | None = None) -> CoCostAcct:
    """원가계정범위(제조원가명세서)에 든 계정의 원가계정. `cost_type`이 있으면 그 비용구분으로 맞춘다(시험용)."""
    scope = list(cost_scope_accounts(s))
    q = select(CoCostAcct).where(CoCostAcct.acct_seq.in_(scope)).order_by(CoCostAcct.cost_acct_name)
    if name_part:
        q = q.where(CoCostAcct.cost_acct_name.contains(name_part))
    a = s.scalars(q).first()
    assert a is not None
    if cost_type:
        a.cost_type = code("3001", cost_type, session=s)
        s.flush()
    return a


def extra_cost_acct(s, name: str, cost_type: str, cost_elem: str = "경비") -> CoCostAcct:
    """다른 원가계정(같은 재무 계정을 쓰되 비용구분만 다른 시험용 행)."""
    base = cost_acct(s)
    a = CoCostAcct(cost_acct_name=name, acct_seq=base.acct_seq, cost_type=code("3001", cost_type, session=s),
                   cost_elem=code("8003", cost_elem, session=s), reg_date=date(2026, 1, 1))
    s.add(a)
    s.flush()
    return a


def cc_cost(s, run_seq: int, cc: int, acct: int, kind: str, amt: int, *, counter: int | None = None, pjt: int | None = None, unit: int | None = None,
            method: int | None = None, basis: str | None = None, rate: str | None = None, is_pjt: bool = False) -> CoCcCost:
    r = CoCcCost(run_seq=run_seq, cc_seq=cc, cost_acct_seq=acct, amt_kind=code("8006", kind, session=s), amt=amt, counter_cc_seq=counter,
                 pjt_seq=pjt, unit_seq=unit, method_seq=method, basis_value=Decimal(basis) if basis else None,
                 rate=Decimal(rate) if rate else None, is_pjt=is_pjt)
    s.add(r)
    s.flush()
    return r


def pjt_cost(s, run_seq: int | None, ym: str, pjt: int, unit: int | None, cost_acct_seq: int, src: str, amt: int, elem: str = "경비",
             provisional: bool = False) -> CoPjtCost:
    r = CoPjtCost(run_seq=run_seq, yyyymm=ym, pjt_seq=pjt, unit_seq=unit, cost_elem=code("8003", elem, session=s), cost_acct_seq=cost_acct_seq,
                  src_kind=code("8013", src, session=s), amt=amt, is_provisional=provisional)
    s.add(r)
    s.flush()
    return r


def unit_cost(s, run_seq: int, ym: str, pjt: int, unit: int, elem: str, *, alloc_amt: int, basis: str, value: str, rate: str) -> CoUnitCost:
    r = CoUnitCost(run_seq=run_seq, yyyymm=ym, pjt_seq=pjt, unit_seq=unit, cost_elem=code("8003", elem, session=s), alloc_amt=alloc_amt,
                   alloc_basis_kind=code("8012", basis, session=s), alloc_basis_value=Decimal(value), alloc_rate=Decimal(rate))
    s.add(r)
    s.flush()
    return r


def ledger_slip(s, slip_no: str, d: date, cc: int, acct_seq: int, dr: int, cr: int = 0, *, approved: bool = True, close_run_seq: int | None = None):
    """코스트센터 `cc`에 쓴 비용 행(차변 `dr`) 하나와 반대편 행 하나(코스트센터 없음)를 가진 전표."""
    acct = s.get(AcAccount, acct_seq)
    scope = list(cost_scope_accounts(s))
    counter = s.scalars(select(AcAccount).where(AcAccount.is_postable == True, AcAccount.need_cust == False,  # noqa: E712
                                                AcAccount.need_cc == False, AcAccount.acct_seq.not_in(scope))).first()
    slip = make_slip(s, slip_no, d, [(acct.acct_code, dr, cr, None, None), (counter.acct_code, cr or 0, dr, None, None)], approved=approved)
    slip.close_run_seq = close_run_seq
    row = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq, AcSlipRow.serl == 1)).one()
    row.cc_seq = cc
    s.flush()
    return slip
