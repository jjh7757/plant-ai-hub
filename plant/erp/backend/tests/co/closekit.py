"""결산 처리(5.10절) 단계 테스트가 같이 쓰는 도우미.

```python
with system_ctx(), db() as s:
    p, units = costkit.project(s, "TCL-001")        # 확정 프로젝트·호기·활동센터(회계단위 A01)
    it = mat_item(s, "TCL-PL1")                      # 평가대상 자재 품목
    ctx = step_ctx(s, "T1_2_2_PRICE_MAT")            # 202612 결산 실행의 단계 문맥
```
수불은 04 `record_ledger`, 출고 행은 02 테이블에 직접(화면을 거치는 끝에서 끝까지 테스트는 따로 있다), 전표는 05 `make_slip`.
"""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcBizClose
from erp.modules.ac.constants import BIZ_KINDS
from erp.modules.co import close_engine as ce
from erp.modules.co.models import CoClose, CoCloseRun, CoCostCenter
from erp.modules.da.models import DaBizUnit, DaWh
from erp.modules.lg import services as lg
from erp.modules.pj.models import PjClose, PjMatOut, PjMatOutRow

from tests.co.costkit import acc, biz_unit
from tests.lg.ledgerhelp import new_item

YM = "202612"
D = date(2026, 12, 10)
_n = itertools.count(1)


def step_ctx(s, step_code: str, ym: str = YM, user_seq: int | None = 1) -> ce.StepContext:
    run = ce.ensure_run(s, acc(s), ym)
    return ce.StepContext(s=s, run=run, acc_unit_seq=acc(s), yyyymm=ym, company_seq=1, user_seq=user_seq, step=ce.STEP_BY_CODE[step_code])


def mat_item(s, no: str, *, valued: bool = True, asset: str = "원자재"):
    return new_item(s, no, valued=valued, asset=asset)


def wh(s) -> DaWh:
    return s.scalars(select(DaWh).where(DaWh.biz_unit_seq == biz_unit(s).biz_unit_seq).order_by(DaWh.wh_cd)).first()


def ledger(s, kind: str, item, qty, *, pjt=None, unit=None, price=None, d: date = D, src: tuple | None = None):
    """수불 한 줄(04 `record_ledger`). `src`가 없으면 종류의 원천 종류로 새 키를 매긴다."""
    ik = lg.io_kind_of(kind)
    sk, sq, sl = src or (ik.src_kind, 800000 + next(_n), 1)
    return lg.record_ledger(s, src_kind=sk, src_seq=sq, src_serl=sl, io_kind=kind, io_date=d, wh_seq=wh(s).wh_seq, item_seq=item.item_seq,
                            qty=Decimal(str(qty)), pjt_seq=pjt, unit_seq=unit, unit_price=Decimal(str(price)) if price is not None else None)


def transfer(s, item, qty, *, from_pjt=None, from_unit=None, to_pjt=None, to_unit=None, d: date = D):
    """대체출고·대체입고 한 쌍(원천 `LGTRF`, 같은 원천 키)."""
    n = 810000 + next(_n)
    ledger(s, "대체출고", item, qty, pjt=from_pjt, unit=from_unit, d=d, src=("LGTRF", n, 1))
    ledger(s, "대체입고", item, qty, pjt=to_pjt, unit=to_unit, d=d, src=("LGTRF", n, 1))


def pj_out(s, item, qty, pjt, unit=None, d: date = D) -> tuple[int, int]:
    """02 프로젝트자재출고 행(테이블 직접) + 04 프로젝트출고 수불. (out_seq, serl)."""
    n = next(_n)
    h = PjMatOut(out_no=f"TCLOUT{n:05d}", out_date=d, out_kind_cd=code("7011", "프로젝트출고", session=s), biz_unit_seq=biz_unit(s).biz_unit_seq)
    s.add(h)
    s.flush()
    s.add(PjMatOutRow(out_seq=h.out_seq, serl=1, pjt_seq=pjt, unit_seq=unit, item_seq=item.item_seq, wh_seq=wh(s).wh_seq, qty=Decimal(str(qty)),
                      base_qty=Decimal(str(qty)), is_valued=bool(item.is_valued)))
    s.flush()
    ledger(s, "프로젝트출고", item, qty, pjt=pjt, unit=unit, d=d, src=("PJOUT", h.out_seq, 1))
    return h.out_seq, 1


def restart_at(s, ym: str = YM) -> None:
    """원가 재시작월을 그 달로(재시작월은 전월 결산 없이 시작한다, 7.11절)."""
    from erp.modules.co.models import CoEnv

    s.get(CoEnv, (1, "COST_RESTART_YM")).env_value = ym
    s.flush()


def prior_month(s, ym: str = "202611", *, closed: bool = True) -> CoCloseRun:
    """앞 달의 결산 실행(마감)."""
    a = acc(s)
    run = ce.ensure_run(s, a, ym)
    run.status = ce.status_code(s, "마감" if closed else "진행중")
    if closed:
        s.add(CoClose(acc_unit_seq=a, yyyymm=ym, close_kind=ce.pjt_kind(s), is_closed=True))
    s.flush()
    return run


def close_month(s, ym: str = YM) -> None:
    """결산 전 데이터 체크의 선행 마감: 05 업무마감 4종(행 직접), 04 수불마감(처리), 02 프로젝트마감·공수마감(행 직접)."""
    a = acc(s)
    for k in BIZ_KINDS:
        r = s.get(AcBizClose, (a, ym, k))
        if r is None:
            s.add(AcBizClose(acc_unit_seq=a, yyyymm=ym, biz_kind=k, is_closed=True))
        else:
            r.is_closed = True
    for k in (lg.CLOSE_KIND_MATERIAL, lg.CLOSE_KIND_GOODS):
        lg.close_ledger(s, acc_unit_seq=a, ym=ym, close_kind=k)
    for bu in s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq == a, DaBizUnit.use_yn.is_(True))):
        r = s.scalars(select(PjClose).where(PjClose.biz_unit_seq == bu.biz_unit_seq, PjClose.close_ym == ym)).first()
        if r is None:
            s.add(PjClose(biz_unit_seq=bu.biz_unit_seq, close_ym=ym, is_closed=True, is_mh_closed=True))
        else:
            r.is_closed = r.is_mh_closed = True
    s.flush()


def labor(s, wc_cd: str, pjt: int, unit: int | None, hours, d: date = D) -> None:
    """04 작업실적·작업공수 한 줄(MES 노무실적과 같은 칸). 워크센터 코드로 고른다."""
    from erp.modules.hr.models import HrEmp
    from erp.modules.pd.models import PdWorkcenter, PdWorkLabor, PdWorkResult

    wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == wc_cd)).one()
    emp = s.scalars(select(HrEmp).order_by(HrEmp.emp_seq)).first()
    n = next(_n)
    r = PdWorkResult(result_no=f"TCLWR{n:05d}", source=code("6013", "ERP", session=s) if _has("6013", "ERP", s) else _first_code(s, "6013"),
                     work_date=d, wo_seq=0, wc_seq=wc.wc_seq, item_seq=1, biz_unit_seq=wc.biz_unit_seq, pjt_seq=pjt, unit_seq=unit)
    s.add(r)
    s.flush()
    s.add(PdWorkLabor(result_seq=r.result_seq, emp_seq=emp.emp_seq, labor_hr=Decimal(str(hours)), wc_seq=wc.wc_seq, work_date=d, pjt_seq=pjt,
                      unit_seq=unit, biz_unit_seq=wc.biz_unit_seq))
    s.flush()


def _has(major, name, s) -> bool:
    try:
        code(major, name, session=s)
        return True
    except LookupError:
        return False


def _first_code(s, major) -> str:
    from erp.modules.sy.models import SyMinorCode

    return s.scalars(select(SyMinorCode.minor_cd).where(SyMinorCode.minor_cd.like(f"{major}%")).order_by(SyMinorCode.minor_cd)).first()


def cost_slip(s, no: str, rows: list[tuple], *, d: date = D, approved: bool = True):
    """05 일반전표 한 장(승인): rows = (계정코드, 금액, 코스트센터, 프로젝트, 호기) 차변 행들 + 대변 미지급비용 한 행."""
    from erp.modules.ac.models import AcSlipRow

    from tests.ac.slipkit import make_slip

    total = sum(r[1] for r in rows)
    slip = make_slip(s, no, d, [(r[0], r[1], 0, None, r[3]) for r in rows] + [("26200", 0, total, None, None)], approved=approved)
    for i, r in enumerate(rows, start=1):
        row = s.get(AcSlipRow, (slip.slip_seq, i))
        row.cc_seq, row.unit_seq = r[2], r[4]
    s.flush()
    return slip


def cc_by_code(s, cd: str) -> CoCostCenter:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cd)).one()
