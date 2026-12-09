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


# ---------------------------------------------------------------- 발주·납기·진행조회 묶음(03 5.7~5.10절) 도우미


def make_appro(s, *, pjt_seq: int | None, item_seq: int, unit_code: int, cust_seq: int, qty: str = "100", price: str = "1000",
               unit_seq: int | None = None, cur: str = "KRW", confirmed: bool = True, in_out: str = "내수",
               budget_acct_seq: int | None = None, due: date = date(2026, 12, 31), req_key: tuple | None = None,
               stopped: bool = False, no: str | None = None):
    """프로젝트구매품의 한 건(행 1개)을 DB에 직접 만든다. (appro_seq, serl)을 돌려준다. `req_key`를 주면 그 요청 행이 원천이다."""
    from erp.modules.pu.models import PuAppro, PuApproRow

    n = next(_seq)
    a = PuAppro(appro_no=no or f"PUApproReqT{n:08d}", doc_kind="PJT", appro_date=date(2026, 12, 9), dept_seq=dept(s).dept_seq,
                emp_seq=emp(s).emp_seq, biz_unit_seq=biz_unit(s).biz_unit_seq, is_confirmed=confirmed,
                appr_status=code("1008", "결재완료" if confirmed else "상신전"))
    s.add(a)
    s.flush()
    amt = Decimal(qty) * Decimal(price)
    s.add(PuApproRow(appro_seq=a.appro_seq, serl=1, pjt_seq=pjt_seq, unit_seq=unit_seq, item_seq=item_seq, pu_unit=unit_code,
                     in_out_kind=code("5003", in_out), cust_seq=cust_seq, due_req_date=due, appro_qty=Decimal(qty), cur_code=cur,
                     ex_rate=Decimal(1), price=Decimal(price), amt=amt, vat_amt=amt / 10, tot_amt=amt * Decimal("1.1"),
                     krw_amt=int(amt), krw_vat=int(amt / 10), vat_rate=Decimal(10), po_qty=Decimal(0),
                     progress=code("5006", "미완료"), budget_acct_seq=budget_acct_seq, is_stopped=stopped,
                     from_kind="PUREQ" if req_key else None, from_seq=req_key[0] if req_key else None,
                     from_serl=req_key[1] if req_key else None))
    s.flush()
    return a.appro_seq, 1


def make_po(s, *, pjt_seq: int | None, item_seq: int, unit_code: int, cust_seq: int, qty: str = "100", price: str = "1000",
            unit_seq: int | None = None, due: date = date(2026, 12, 31), appro_key: tuple | None = None, bulk: bool = False,
            stopped: bool = False, po_date: date = date(2026, 12, 9), cur: str = "KRW", no: str | None = None):
    """프로젝트구매발주 한 건(행 1개)을 DB에 직접 만든다. (po_seq, serl)을 돌려준다. `appro_key`가 원천이면 그 품의 행의 발주수량도 올린다."""
    from erp.modules.pu.models import PuApproRow, PuPo, PuPoRow

    n = next(_seq)
    po = PuPo(po_no=no or f"PUPOT{n:08d}", doc_kind="PJT", po_date=po_date, dept_seq=dept(s).dept_seq, emp_seq=emp(s).emp_seq,
              biz_unit_seq=biz_unit(s).biz_unit_seq, in_out_kind=code("5003", "내수"), cust_seq=cust_seq, cur_code=cur,
              ex_rate=Decimal(1), amd_rev=0, is_bulk=bulk, supply_qty=Decimal(qty))
    s.add(po)
    s.flush()
    amt = Decimal(qty) * Decimal(price)
    s.add(PuPoRow(po_seq=po.po_seq, serl=1, pjt_seq=pjt_seq, unit_seq=unit_seq, item_seq=item_seq, unit_code=unit_code, due_date=due,
                  orig_due_date=due, po_qty=Decimal(qty), price=Decimal(price), amt=amt, vat_amt=amt / 10, tot_amt=amt * Decimal("1.1"),
                  krw_amt=int(amt), krw_vat=int(amt / 10), vat_rate=Decimal(10), delv_qty=Decimal(0), in_qty=Decimal(0),
                  delv_progress=code("5006", "미완료"), in_progress=code("5006", "미완료"), is_stopped=stopped,
                  from_kind="PUAPPRO" if appro_key else None, from_seq=appro_key[0] if appro_key else None,
                  from_serl=appro_key[1] if appro_key else None))
    if appro_key:
        ar = s.get(PuApproRow, appro_key)
        ar.po_qty = Decimal(ar.po_qty or 0) + Decimal(qty)
        ar.progress = code("5006", "완료" if ar.po_qty >= ar.appro_qty else "미완료")
    s.flush()
    return po.po_seq, 1


def make_delv(s, *, po_key: tuple, qty: str, cust_seq: int, item_seq: int, unit_code: int, delv_date: date = date(2026, 12, 10),
              pjt_seq: int | None = None, unit_seq: int | None = None, insp: str = "무검사"):
    """구매납품 한 건(행 1개)을 DB에 직접 만든다. `po_key`(po_seq, serl)가 원천이다. (delv_seq, serl)을 돌려준다. 발주 행의 합산은 하지 않는다."""
    from erp.modules.pu.models import PuDelv, PuDelvRow

    n = next(_seq)
    dv = PuDelv(delv_no=f"PUDelvT{n:08d}", doc_kind="PJT", delv_date=delv_date, dept_seq=dept(s).dept_seq, emp_seq=emp(s).emp_seq,
                biz_unit_seq=biz_unit(s).biz_unit_seq, cust_seq=cust_seq, in_out_kind=code("5003", "내수"), cur_code="KRW", ex_rate=Decimal(1))
    s.add(dv)
    s.flush()
    s.add(PuDelvRow(delv_seq=dv.delv_seq, serl=1, pjt_seq=pjt_seq, unit_seq=unit_seq, item_seq=item_seq, unit_code=unit_code,
                    delv_qty=Decimal(qty), wh_seq=wh(s).wh_seq, insp_kind=code("6030", insp), in_progress=code("5007", "미입고"),
                    from_kind="PUPO", from_seq=po_key[0], from_serl=po_key[1]))
    s.flush()
    return dv.delv_seq, 1


def make_in(s, *, delv_key: tuple, qty: str, cust_seq: int, item_seq: int, unit_code: int, in_date: date = date(2026, 12, 11),
            pjt_seq: int | None = None, unit_seq: int | None = None, price: str = "1000"):
    """구매입고 한 건(행 1개)을 DB에 직접 만든다(수불은 쓰지 않는다). `delv_key`(delv_seq, serl)의 납품에서 나온 입고다. (in_seq, serl)을 돌려준다."""
    from erp.modules.pu.models import PuIn, PuInRow

    n = next(_seq)
    pin = PuIn(in_no=f"PUInT{n:08d}", doc_kind="PJT", in_date=in_date, dept_seq=dept(s).dept_seq, emp_seq=emp(s).emp_seq,
               biz_unit_seq=biz_unit(s).biz_unit_seq, cust_seq=cust_seq, in_kind=code("5012", "일반"))
    s.add(pin)
    s.flush()
    amt = Decimal(qty) * Decimal(price)
    s.add(PuInRow(in_seq=pin.in_seq, serl=1, pjt_seq=pjt_seq, unit_seq=unit_seq, item_seq=item_seq, unit_code=unit_code, in_qty=Decimal(qty),
                  in_price=Decimal(price), in_amt=amt, krw_amt=int(amt), wh_seq=wh(s).wh_seq, settle_status=code("5008", "미정산"),
                  from_kind="PUDELV", from_seq=delv_key[0], from_serl=delv_key[1], delv_seq=delv_key[0], delv_serl=delv_key[1]))
    s.flush()
    return pin.in_seq, 1


# ---------------------------------------------------------------- 납품·입고·정산 묶음(03 5.11~5.15절) 도우미


def set_env(db, key: str, value: str) -> None:
    """환경설정 값을 바꾼다(구매환경설정 화면과 같은 `sy_env`)."""
    from erp.modules.sy.models import SyEnv

    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value


def ledger_rows(s, src_seq: int, serl: int | None = None):
    """04 수불의 구매입고(`PUIN`) 행."""
    from erp.modules.lg.models import LgStockLedger

    q = select(LgStockLedger).where(LgStockLedger.src_kind == "PUIN", LgStockLedger.src_seq == src_seq)
    if serl is not None:
        q = q.where(LgStockLedger.src_serl == serl)
    return list(s.scalars(q.order_by(LgStockLedger.src_serl)))


def delv_head(env: dict, **kw) -> dict:
    """프로젝트구매납품입력 머리(저장 요청). `env`는 bu·dept·emp·c1을 가진 dict."""
    return {"biz_unit_seq": env["bu"], "delv_date": "2026-12-10", "dept_seq": env["dept"], "emp_seq": env["emp"],
            "in_out_kind": code("5003", "내수"), "cust_seq": env["c1"], "cur_code": "KRW", "ex_rate": "1", **kw}


def delv_row(env: dict, po_key: tuple, qty: str = "100", **kw) -> dict:
    """프로젝트구매납품입력 시트 행(추가). 발주 행이 원천이다."""
    r = {"_state": "A", "delv_qty": qty, "price": "1000", "vat_rate": "10", "wh_seq": env["wh"], "from_kind": "PUPO",
         "from_seq": po_key[0], "from_serl": po_key[1]}
    r.update(kw)
    return r
