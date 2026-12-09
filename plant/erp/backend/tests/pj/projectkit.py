"""프로젝트입력·확정·완료 화면 테스트(S15~S19)와 뒤 묶음(S21 이후, 03~06)이 같이 쓰는 도우미.

시연 seed에는 프로젝트가 없다. 화면 API로 프로젝트를 만들어(처음 저장 → 호기생성 → 확정) 프로젝트·호기·품목·활동센터가 실제 흐름대로 생기게 한다.

```python
from .projectkit import make_confirmed_project, setup_pms
calls = setup_pms(db)                       # IF-PMS-02·03을 보낼 가짜 PMS(대기열은 dispatch_due()로 보낸다)
pjt = make_confirmed_project(admin, db, units=2)   # → PjtInfo(pjt_seq, pjt_no, rev, item_seq, unit_seqs, contract_serl …)
```
번호·이름은 시연과 겹치지 않게 `T프로젝트…`로 짓는다. 테스트는 만든 프로젝트만 본다.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from datetime import date

import httpx
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient

from erp.modules.da.models import DaBizUnit, DaCust, DaDept, DaItem
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfAccount
from erp.modules.pj.models import PjProject, PjType, PjUnit

P = "/api/v1/pj/FrmWPJProject"
CONFIRM = "/api/v1/pj/FrmWPJProjectConfirm"
DONE = "/api/v1/pj/FrmWPJProjectDone"
LIST = "/api/v1/pj/FrmWPJProjectList"
REV = "/api/v1/pj/FrmWPJProjectRev"
DEFAULT_TYPE = "HRSG 제작(납품기준)"  # 시연 seed 유형: 프로젝트별생성, 호기관리, 번호 자동부여(이니셜 HRS)
_seq = itertools.count(1)


@dataclass
class PjtInfo:
    pjt_seq: int
    pjt_no: str
    rev: str
    item_seq: int | None
    pjt_name: str
    unit_seqs: list[int] = field(default_factory=list)
    unit_item_seqs: list[int] = field(default_factory=list)
    contract_serls: list[int] = field(default_factory=list)
    deliv_serls: list[int] = field(default_factory=list)


def ok(r, status: int = 200):
    assert r.status_code == status, r.text
    return r.json()


def type_seq(s, name: str = DEFAULT_TYPE) -> int:
    return s.scalars(select(PjType).where(PjType.type_name == name)).one().type_seq


def head_values(db, *, name: str | None = None, type_name: str = DEFAULT_TYPE, **over) -> dict:
    """새 프로젝트 머리 값(필수 항목을 채운 것). `over`로 바꾼다."""
    n = next(_seq)
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        cust = s.scalars(select(DaCust).order_by(DaCust.cust_cd)).first()
        emp = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None)).order_by(HrEmp.emp_no)).first()
        h = {"pjt_name": name or f"T프로젝트{n}-{id(over) % 997}", "plan_from": "2026-12-15", "plan_to": "2027-12-31",
             "contract_from": "2026-12-15", "contract_to": "2027-12-31", "type_seq": type_seq(s, type_name),
             "biz_unit_seq": bu.biz_unit_seq, "cust_seq": cust.cust_seq, "dom_exp_cd": code("1103", "국내", session=s),
             "resp_emp_seq": emp.emp_seq, "resp_dept_seq": emp.dept_seq, "pm_emp_seq": emp.emp_seq, "curr_cd": "KRW",
             "exch_rate": "1", "write_date": "2026-12-09", "sec_grade": 2, "data_origin": 1}
    if type_name != DEFAULT_TYPE:  # 시연 유형 중 번호를 자동부여하는 것은 첫 유형뿐이다
        h["pjt_no"] = f"T-NO-{n}-{id(over) % 997}"
    h.update(over)
    return h


def save(c, head: dict | None, sheets: dict | None = None, *, status: int = 200):
    r = c.post(f"{P}/save", json={"head": head, "sheets": sheets or {}})
    return ok(r, status) if status == 200 else r


def open_doc(c, pjt_seq: int, rev: str | None = None) -> dict:
    key = {"pjt_seq": pjt_seq} | ({"rev": rev} if rev else {})
    return ok(c.post(f"{P}/query", json={"cond": {}, "key": key}))


def create_project(c, db, *, units: int = 0, price: str = "1000000", name: str | None = None, deliv_date: str = "2027-06-30",
                   type_name: str = DEFAULT_TYPE, **over) -> PjtInfo:
    """처음 저장 → (단가 입력) → (납품품목 한 줄) → (호기생성). 작성 상태로 끝낸다."""
    k = save(c, head_values(db, name=name, type_name=type_name, **over))["key"]
    doc = open_doc(c, k["pjt_seq"])
    h = doc["head"]
    contract = doc["sheets"]["contract"]["rows"]
    sheets: dict = {}
    if contract:
        r = dict(contract[0]) | {"_state": "U", "price": price, "qty": "1"}
        sheets["contract"] = [r]
        if type_name in (DEFAULT_TYPE, "HRSG 제작(계약금 청구)"):
            sheets["deliv"] = [{"_state": "A", "deliv_plan_date": deliv_date, "item_seq": h["item_seq"] if "item_seq" in h else None,
                                "qty": "1", "price": price}]
    item_seq = None
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == k["pjt_seq"], PjProject.is_current == True)).one()  # noqa: E712
        item_seq = p.item_seq
    if "deliv" in sheets:
        sheets["deliv"][0]["item_seq"] = item_seq
    if sheets:
        save(c, h | {"unit_count": units or None}, sheets)
    if units:
        ok(c.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": k["pjt_seq"]}, "params": {"unit_count": units}}))
    return info_of(db, k["pjt_seq"])


def info_of(db, pjt_seq: int) -> PjtInfo:
    from erp.modules.pj.models import PjContractItem, PjDelivItem

    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        units = list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq).order_by(PjUnit.unit_order)))
        return PjtInfo(
            pjt_seq, p.pjt_no, p.rev, p.item_seq, p.pjt_name, [u.unit_seq for u in units], [u.item_seq for u in units],
            list(s.scalars(select(PjContractItem.serl).where(PjContractItem.pjt_seq == pjt_seq, PjContractItem.rev == p.rev)
                           .order_by(PjContractItem.serl))),
            list(s.scalars(select(PjDelivItem.serl).where(PjDelivItem.pjt_seq == pjt_seq, PjDelivItem.rev == p.rev)
                           .order_by(PjDelivItem.serl))))


def confirm(c, *pjt_seqs: int, status: int = 200):
    r = c.post(f"{CONFIRM}/actions/confirm", json={"rows": [{"pjt_seq": x} for x in pjt_seqs]})
    return ok(r, status) if status == 200 else r


def make_confirmed_project(c, db, *, units: int = 2, **kw) -> PjtInfo:
    """처음 저장 → 호기 `units`개 → 확정까지 한 프로젝트(관리자 `admin`으로 부른다. 확정권한이 필요하다)."""
    info = create_project(c, db, units=units, **kw)
    confirm(c, info.pjt_seq)
    return info_of(db, info.pjt_seq)


def setup_pms(db, handler=None) -> list:
    """가짜 PMS를 건다(받은 호출은 `(경로, 본문)` 목록). 응답은 `handler(req)`(없으면 200 ok)."""
    calls: list = []
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        a.base_url = "http://pms.test"
        accounts.input_key(a, "pms-issued-key-0123456789abc")

    def _h(req):
        calls.append((req.url.path, json.loads(req.content.decode())))
        if handler:
            return handler(req)
        return httpx.Response(200, json={"result": "ok", "processed": 1, "errors": [], "warnings": []})

    ifclient.set_transport(httpx.MockTransport(_h))
    return calls


def project_row(db, pjt_seq: int) -> PjProject:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        s.expunge(p)
        return p


_ = (date, DaItem, DaDept)
