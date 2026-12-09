"""자재출고 화면 테스트(S36~S40)가 같이 쓰는 도우미.

03 입고·04 생산입고 화면은 아직 없어 입고 행은 테이블에 직접 넣고, 재고는 04 `record_ledger`로 만든다.
"""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaCust, DaDept, DaWh
from erp.modules.hr.models import HrEmp
from erp.modules.lg import services as lg
from erp.modules.lg.models import LgStock
from erp.modules.pd.models import PdProdIn, PdProdInRow
from erp.modules.pj.models import PjProject, PjUnit
from erp.modules.pu.models import PuIn, PuInRow

from .projectkit import ok

REQ = "/api/v1/pj/FrmWPJMatOutReq"
REQ_LIST = "/api/v1/pj/FrmWPJMatOutReqList"
OUT = "/api/v1/pj/FrmWPJMatOut"
OUT_LIST = "/api/v1/pj/FrmWPJMatOutList"
TARGET = "/api/v1/pj/FrmWPJOutTargetList"
D = date(2026, 12, 7)
_n = itertools.count(1)


def pjt_wh(db, pjt_seq: int) -> int:
    """프로젝트 사업단위의 창고 하나."""
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        return s.scalars(select(DaWh).where(DaWh.biz_unit_seq == p.biz_unit_seq).order_by(DaWh.wh_cd)).first().wh_seq


def lot_of(db, item_seq: int, lot_no: str = "TL-1", heat: str | None = "H-0001", cert: str | None = "C-0001") -> int:
    with db() as s:
        seq = lg.register_lot(s, item_seq=item_seq, lot_no=lot_no, src_kind="PUDELV", src_seq=1, src_serl=1, heat_no=heat, mill_cert_no=cert)
        s.commit()
        return seq


def stock_in(db, pjt_seq: int, item_seq: int, qty, *, wh_seq: int | None = None, unit_seq: int | None = None, lot_seq: int | None = None,
             d: date = D) -> int:
    """프로젝트(호기) 축의 현재고를 구매입고 수불로 만든다. 창고 키를 돌려준다."""
    wh = wh_seq or pjt_wh(db, pjt_seq)
    n = next(_n)
    with db() as s:
        lg.record_ledger(s, src_kind="PUIN", src_seq=900000 + n, src_serl=1, io_kind="구매입고", io_date=d, wh_seq=wh, item_seq=item_seq,
                         qty=Decimal(str(qty)), pjt_seq=pjt_seq, unit_seq=unit_seq, lot_seq=lot_seq)
        s.commit()
    return wh


def stock_of(db, wh_seq: int, item_seq: int, pjt_seq: int, unit_seq: int = 0, lot_seq: int = 0) -> Decimal | None:
    with db() as s:
        wh = s.get(DaWh, wh_seq)
        r = s.get(LgStock, (wh.biz_unit_seq, wh_seq, item_seq, lot_seq, pjt_seq, unit_seq))
        return Decimal(str(r.qty)) if r is not None else None


def pu_in_row(db, pjt_seq: int, item_seq: int, qty, *, wh_seq: int, unit_cd: int, unit_seq: int | None = None, lot_seq: int | None = None,
              d: date = D) -> tuple[int, int]:
    """03 구매입고 행을 직접 넣는다(03 입고 화면이 아직 없다). (in_seq, serl)."""
    n = next(_n)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        emp = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None)).order_by(HrEmp.emp_no)).first()
        cust = s.scalars(select(DaCust).order_by(DaCust.cust_cd)).first()
        h = PuIn(in_no=f"TPUIN{n:05d}", doc_kind="PJT", in_date=d, dept_seq=emp.dept_seq, emp_seq=emp.emp_seq, cust_seq=cust.cust_seq,
                 in_kind=code("5012", "일반", session=s), biz_unit_seq=p.biz_unit_seq)
        s.add(h)
        s.flush()
        s.add(PuInRow(in_seq=h.in_seq, serl=1, item_seq=item_seq, unit_code=unit_cd, in_qty=Decimal(str(qty)), wh_seq=wh_seq, lot_seq=lot_seq,
                      settle_status=code("5008", "미정산", session=s), pjt_seq=pjt_seq, unit_seq=unit_seq))
        s.commit()
        return h.in_seq, 1


def pd_in_row(db, pjt_seq: int, item_seq: int, qty, *, wh_seq: int, unit_seq: int | None = None, lot_seq: int | None = None,
              d: date = D) -> tuple[int, int]:
    """04 생산입고 행을 직접 넣는다. (prod_in_seq, serl)."""
    n = next(_n)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        h = PdProdIn(prod_in_no=f"TPDIN{n:05d}", in_date=d, biz_unit_seq=p.biz_unit_seq)
        s.add(h)
        s.flush()
        s.add(PdProdInRow(prod_in_seq=h.prod_in_seq, serl=1, item_seq=item_seq, in_qty=Decimal(str(qty)), wh_seq=wh_seq, lot_seq=lot_seq,
                          pjt_seq=pjt_seq, unit_seq=unit_seq, biz_unit_seq=p.biz_unit_seq))
        s.commit()
        return h.prod_in_seq, 1


def emp_dept(db) -> tuple[int, int]:
    with db() as s:
        e = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None)).order_by(HrEmp.emp_no)).first()
        d = s.get(DaDept, e.dept_seq)
        return e.emp_seq, d.dept_seq


def req_head(db, pjt_seq: int, **over) -> dict:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        biz = p.biz_unit_seq
    emp, dept = emp_dept(db)
    return {"biz_unit_seq": biz, "req_date": "2026-12-07", "req_emp_seq": emp, "req_dept_seq": dept} | over


def out_head(db, pjt_seq: int, **over) -> dict:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        biz = p.biz_unit_seq
    emp, dept = emp_dept(db)
    return {"biz_unit_seq": biz, "out_date": "2026-12-08", "emp_seq": emp, "dept_seq": dept} | over


def unit_of(db, item_seq: int) -> int:
    from erp.modules.da.models import DaItem

    with db() as s:
        it = s.get(DaItem, item_seq)
        return it.base_unit_seq


def save_req(c, head: dict, rows: list[dict], *, status: int = 200):
    r = c.post(f"{REQ}/save", json={"head": head, "sheets": {"items": rows}})
    return ok(r, status) if status == 200 else r


def save_out(c, head: dict, rows: list[dict], *, status: int = 200):
    r = c.post(f"{OUT}/save", json={"head": head, "sheets": {"items": rows}})
    return ok(r, status) if status == 200 else r


def req_row(db, pjt_seq: int, item_seq: int, qty, *, wh_seq: int | None = None, unit_seq: int | None = None, **over) -> dict:
    r = {"_state": "A", "pjt_seq": pjt_seq, "item_seq": item_seq, "qty_unit_seq": unit_of(db, item_seq), "wh_seq": wh_seq or pjt_wh(db, pjt_seq),
         "req_qty": str(qty)}
    if unit_seq:
        r["unit_seq"] = unit_seq
    return r | over


def out_row(db, pjt_seq: int, item_seq: int, qty, *, wh_seq: int | None = None, unit_seq: int | None = None, lot_seq: int | None = None,
            **over) -> dict:
    r = {"_state": "A", "pjt_seq": pjt_seq, "item_seq": item_seq, "qty_unit_seq": unit_of(db, item_seq), "wh_seq": wh_seq or pjt_wh(db, pjt_seq),
         "qty": str(qty)}
    if unit_seq:
        r["unit_seq"] = unit_seq
    if lot_seq:
        r["lot_seq"] = lot_seq
    return r | over


def open_doc(c, base: str, key: dict) -> dict:
    return ok(c.post(f"{base}/query", json={"cond": {}, "key": key}))


_ = (PjUnit,)


def setup_mes(db) -> list:
    """가짜 MES를 건다(받은 호출은 `(경로, 본문)` 목록). 대기열은 `dispatch_due()`로 보낸다."""
    import json

    import httpx

    from plant_common.integration import accounts, client as ifclient

    from erp.modules.ifm.models import IfAccount

    calls: list = []
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        a.base_url = "http://mes.test"
        accounts.input_key(a, "mes-issued-key-0123456789abc")

    def _h(req):
        calls.append((req.url.path, json.loads(req.content.decode())))
        return httpx.Response(200, json={"result": "ok", "processed": 1, "errors": [], "warnings": []})

    ifclient.set_transport(httpx.MockTransport(_h))
    return calls


def outbox(db, if_no: str = "IF-MES-09", key: str | None = None) -> list[tuple]:
    """대기열 행: (상태 이름, 연동 키, 본문, 등급). 오래된 것부터."""
    import json

    from plant_common.codes import code_name

    from erp.modules.ifm.models import IfOutbox

    with db() as s:
        q = select(IfOutbox).where(IfOutbox.if_no == if_no).order_by(IfOutbox.outbox_seq)
        if key:
            q = q.where(IfOutbox.if_key == key)
        return [(code_name(r.state), r.if_key, json.loads(r.payload), r.sec_grade) for r in s.scalars(q)]
