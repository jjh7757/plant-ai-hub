"""결산 결과 조회 화면(5.21~5.26) 시험 자료. 결산 처리는 다른 묶음이라 결과 테이블에 행을 직접 넣는다.

```python
with system_ctx(), db() as s:
    p, units = project(s, "TC-26001")             # 확정 프로젝트·호기 둘(사업단위는 회계단위 A01의 것)
    run = close_run(s)                            # 202612 프로젝트제조 결산 실행(완료)
    unit_cost(s, run, p, units[0].unit_seq, "재료비", begin=100, direct=40, alloc=10, cogs=150)
```
금액은 원화 정수. 결과 행 칸의 뜻은 설계서 6절 표 그대로다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.co.models import CoCcCost, CoCloseRun, CoCogsSlip, CoCostAcct, CoCostCenter, CoPjtBudgetActual, CoPjtCost, CoUnitCost
from erp.modules.da.models import DaBizUnit
from erp.modules.pj.models import PjProject, PjUnit

from tests.ac import slipfix
from tests.ac.slipkit import acc_unit, system_ctx  # noqa: F401  (시험이 같이 쓴다)

YM = "202612"


def acc(s) -> int:
    return acc_unit(s).acc_unit_seq


def biz_unit(s) -> DaBizUnit:
    """회계단위 A01에 속한 사업단위(프로젝트가 속한 회계단위는 사업단위로 정해진다)."""
    return s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq == acc(s)).order_by(DaBizUnit.biz_unit_seq)).first()


def project(s, no: str, *, units: int = 2, status: str = "확정", biz: DaBizUnit | None = None, **kw) -> tuple[PjProject, list[PjUnit]]:
    p, us, _cc = slipfix.project(s, no, units=units, status=status, **kw)
    p.biz_unit_seq = (biz or biz_unit(s)).biz_unit_seq
    s.flush()
    return p, us


def close_run(s, ym: str = YM, *, kind: str = "PJT", status: str = "완료", acc_unit_seq: int | None = None) -> CoCloseRun:
    a = acc_unit_seq or acc(s)
    r = s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == a, CoCloseRun.yyyymm == ym, CoCloseRun.close_kind == code("8004", kind))).first()
    if r is None:
        r = CoCloseRun(acc_unit_seq=a, yyyymm=ym, close_kind=code("8004", kind), status=code("8005", status), started_at=clock.now(), finished_at=clock.now())
        s.add(r)
        s.flush()
    return r


def unit_cost(s, run: CoCloseRun, p: PjProject, unit_seq: int, elem: str, *, begin: int = 0, direct: int = 0, alloc: int = 0, cogs: int = 0,
              end: int | None = None, deliv: date | None = None, ym: str | None = None) -> CoUnitCost:
    """6.17 호기별 원가 한 행(프로젝트 × 호기 × 원가요소). `end` 기본 = 전월재공 + 직접 + 공통배부 − 매출원가(7.7절 검증식)."""
    r = CoUnitCost(run_seq=run.run_seq, yyyymm=ym or run.yyyymm, pjt_seq=p.pjt_seq, unit_seq=unit_seq, cost_elem=code("8003", elem),
                   begin_wip=begin, direct_amt=direct, alloc_amt=alloc, cogs_rate=1 if cogs else 0, cogs_amt=cogs,
                   end_wip=begin + direct + alloc - cogs if end is None else end, deliv_date=deliv)
    s.add(r)
    s.flush()
    return r


def cost_acct(s, name: str) -> CoCostAcct:
    return s.scalars(select(CoCostAcct).where(CoCostAcct.cost_acct_name == name)).one()


def pjt_cost(s, run: CoCloseRun | None, p: PjProject, unit_seq: int | None, elem: str, cost_acct_name: str, src: str, amt: int, *,
             budget_acct_seq: int | None = None, ym: str | None = None, prov: bool = False) -> CoPjtCost:
    """6.15 프로젝트 원가 한 행. `unit_seq` None = 공통."""
    r = CoPjtCost(run_seq=None if prov or run is None else run.run_seq, yyyymm=ym or (run.yyyymm if run else YM), is_provisional=prov,
                  pjt_seq=p.pjt_seq, unit_seq=unit_seq, budget_acct_seq=budget_acct_seq, cost_elem=code("8003", elem),
                  cost_acct_seq=cost_acct(s, cost_acct_name).cost_acct_seq, src_kind=code("8013", src), amt=amt)
    s.add(r)
    s.flush()
    return r


def cc_cost(s, run: CoCloseRun, cc: CoCostCenter, cost_acct_name: str, amt: int, kind: str = "자체발생") -> CoCcCost:
    r = CoCcCost(run_seq=run.run_seq, cc_seq=cc.cc_seq, cost_acct_seq=cost_acct(s, cost_acct_name).cost_acct_seq, amt_kind=code("8006", kind), amt=amt)
    s.add(r)
    s.flush()
    return r


def cogs_slip(s, run: CoCloseRun, p: PjProject, unit_seq: int, slip_seq: int | None, kind: str = "프로젝트매출원가", serl: int = 1) -> CoCogsSlip:
    r = CoCogsSlip(run_seq=run.run_seq, slip_kind=kind, serl=serl, pjt_seq=p.pjt_seq, unit_seq=unit_seq, slip_seq=slip_seq)
    s.add(r)
    s.flush()
    return r


def budget_actual(s, p: PjProject, budget_acct_seq: int, *, ym: str = YM, appro_cum: int = 0, cost_cum: int = 0, final: bool = True) -> CoPjtBudgetActual:
    r = CoPjtBudgetActual(yyyymm=ym, pjt_seq=p.pjt_seq, budget_acct_seq=budget_acct_seq, appro_amt=0, appro_cum=appro_cum, cost_amt=0,
                          cost_cum=cost_cum, is_final=final, calc_at=clock.now())
    s.add(r)
    s.flush()
    return r


def budget_acct(s, name: str) -> int:
    """02 예산과목(2레벨) 이름 → 키."""
    from erp.modules.pj.models import PjBudgetAcct

    return s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == name, PjBudgetAcct.acct_level == 2)).one().budget_acct_seq


def budget(s, p: PjProject, rev: int, amounts: dict[str, int], *, confirmed: bool = True):
    """02 실행예산 한 차수(머리 + 예산과목 행). `amounts`: 예산과목 이름 → 금액."""
    from erp.modules.pj.models import PjBudget, PjBudgetRow

    b = PjBudget(pjt_seq=p.pjt_seq, rev=rev, budget_no=f"TB-{p.pjt_no}-{rev}", is_confirmed=confirmed, total_amt=sum(amounts.values()))
    s.add(b)
    s.flush()
    for i, (name, amt) in enumerate(amounts.items(), start=1):
        s.add(PjBudgetRow(budget_seq=b.budget_seq, serl=i, budget_acct_seq=budget_acct(s, name), req_amt=amt))
    s.flush()
    return b
