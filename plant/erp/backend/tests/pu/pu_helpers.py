"""구매(pu) 화면 시험이 같이 쓰는 도우미. 프로젝트·호기·재료자원·품목은 DB에 직접 넣는다(02 화면이 없는 동안)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import count

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da.models import DaBizUnit, DaCust, DaDept, DaItem, DaUnit, DaWh
from erp.modules.hr.models import HrEmp
from erp.modules.pj import services as pj_services
from erp.modules.pj.models import PjBom, PjBudget, PjBudgetAcct, PjBudgetRow, PjProject, PjType, PjUnit

_seq = count(1)


def ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def biz_unit(s) -> DaBizUnit:
    return s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).first() or s.scalars(select(DaBizUnit)).first()


def unit_ea(s) -> DaUnit:
    return s.scalars(select(DaUnit).order_by(DaUnit.unit_seq)).first()


def dept(s) -> DaDept:
    return s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first()


def emp(s) -> HrEmp:
    return s.scalars(select(HrEmp).order_by(HrEmp.emp_seq)).first()


def cust(s, n: int = 0) -> DaCust:
    return s.scalars(select(DaCust).order_by(DaCust.cust_seq).offset(n)).first()


def wh(s) -> DaWh:
    return s.scalars(select(DaWh).order_by(DaWh.wh_seq)).first()


def item(s, name: str = "시험 튜브", **kw) -> DaItem:
    n = next(_seq)
    it = DaItem(item_no=f"TPU-{n:04d}", item_name=name, spec="규격X", base_unit_seq=unit_ea(s).unit_seq,
                purchase_unit_seq=unit_ea(s).unit_seq, item_status="1105001", **kw)
    s.add(it)
    s.flush()
    return it


def project(s, *, status: str = "확정", no: str | None = None, biz_unit_seq: int | None = None) -> PjProject:
    n = next(_seq)
    t = PjType(type_name=f"시험유형PU{n}")
    s.add(t)
    s.flush()
    p = PjProject(pjt_seq=pj_services.new_pjt_seq(s), rev="00", is_current=True, pjt_no=no or f"TPU-P{n:03d}",
                  pjt_name=f"시험프로젝트{n}", type_seq=t.type_seq, status_cd=code("7003", status),
                  is_confirmed=status != "작성", biz_unit_seq=biz_unit_seq or biz_unit(s).biz_unit_seq)
    s.add(p)
    s.flush()
    return p


def pj_unit(s, pjt_seq: int, order: int = 1) -> PjUnit:
    u = PjUnit(pjt_seq=pjt_seq, unit_order=order, unit_no=f"U{pjt_seq}-{order:02d}", unit_name=f"{order}호기")
    s.add(u)
    s.flush()
    return u


def budget_acct(s, name: str = "직접재료비") -> PjBudgetAcct:
    a = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == name, PjBudgetAcct.acct_level == 2)).first()
    if a is None:
        parent = PjBudgetAcct(acct_name=f"시험분류{next(_seq)}", acct_level=1)
        s.add(parent)
        s.flush()
        a = PjBudgetAcct(acct_name=name, acct_level=2, parent_seq=parent.budget_acct_seq)
        s.add(a)
        s.flush()
    return a


def bom(s, pjt_seq: int, item_seq: int, serl: int = 1, total: str = "100", **kw) -> PjBom:
    b = PjBom(pjt_seq=pjt_seq, serl=serl, bom_level=str(serl), item_seq=item_seq, total_qty=Decimal(total),
              progress_qty=Decimal(0), progress_cd=code("1019", "미진행"), pur_unit_seq=unit_ea(s).unit_seq, **kw)
    s.add(b)
    s.flush()
    return b


def confirmed_budget(s, pjt_seq: int, acct_seq: int, amount: int) -> PjBudget:
    b = PjBudget(pjt_seq=pjt_seq, rev=0, is_current=True, budget_no=f"TBG-{next(_seq):04d}", is_confirmed=True,
                 total_amt=amount, status_cd=code("7003", "확정"))
    s.add(b)
    s.flush()
    s.add(PjBudgetRow(budget_seq=b.budget_seq, serl=1, budget_acct_seq=acct_seq, req_amt=amount))
    s.flush()
    return b


def req_row(**kw) -> dict:
    """프로젝트구매요청입력 시트 행(추가)."""
    base = {"_state": "A", "req_qty": "10", "due_req_date": "2026-12-31"}
    base.update(kw)
    return base


def today() -> str:
    return date(2026, 12, 9).isoformat()


def make_request(s, *, pjt_seq: int | None, item_seq: int, unit_code: int, qty: str = "100", unit_seq: int | None = None,
                 confirmed: bool = True, cust_seq: int | None = None, bom_serl: int | None = None, budget_acct_seq: int | None = None,
                 due: date = date(2026, 12, 31), dept_seq: int | None = None, emp_seq: int | None = None):
    """확정된 프로젝트구매요청 한 건(행 1개)을 DB에 직접 만든다. (req_seq, serl)을 돌려준다."""
    from erp.modules.pu.models import PuReq, PuReqRow

    n = next(_seq)
    r = PuReq(req_no=f"PUPOReqT{n:08d}", doc_kind="PJT", req_date=date(2026, 12, 1), dept_seq=dept_seq or dept(s).dept_seq,
              emp_seq=emp_seq or emp(s).emp_seq, req_kind=code("5001", "프로젝트재료자원" if bom_serl else "기타요청"),
              is_confirmed=confirmed, biz_unit_seq=biz_unit(s).biz_unit_seq)
    s.add(r)
    s.flush()
    s.add(PuReqRow(req_seq=r.req_seq, serl=1, pjt_seq=pjt_seq, unit_seq=unit_seq, item_seq=item_seq, unit_code=unit_code,
                   req_qty=Decimal(qty), due_req_date=due, in_out_kind=code("5003", "내수"), cust_seq=cust_seq,
                   budget_acct_seq=budget_acct_seq, appro_qty=Decimal(0), progress=code("5005", "작성"),
                   from_kind="PJBOM" if bom_serl else None, from_seq=pjt_seq if bom_serl else None, from_serl=bom_serl))
    s.flush()
    return r.req_seq, 1


def price_row(s, item_seq: int, cust_seq: int, price: str = "1000", *, confirmed: bool = True, default: bool = True,
              unit: int | None = None, cur: str = "KRW", vat_incl: bool = False):
    from erp.modules.pu.models import PuPrice

    p = PuPrice(item_seq=item_seq, cust_seq=cust_seq, cur_code=cur, pu_unit=unit or unit_ea(s).unit_seq, price=Decimal(price),
                is_vat_incl=vat_incl, valid_from=date(2026, 1, 1), is_default=default, is_confirmed=confirmed,
                biz_unit_seq=biz_unit(s).biz_unit_seq)
    s.add(p)
    s.flush()
    return p
