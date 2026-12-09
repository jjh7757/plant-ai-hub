"""납품기준 매출 화면(S46~S50) 테스트 도우미.

```python
from .salekit import deliv_query, new_invoice, ship, new_bill, new_receipt
```
프로젝트는 `projectkit.make_confirmed_project`로 만든다. 시연 유형 `HRSG 제작(납품기준)`은 납품기준·매출과연계라 거래명세서매출시점이 `세금계산서매출`이고,
`HRSG 제작(계약금 청구)`는 납품기준·계약기준이라 `출고매출`이다(`type_name=`으로 고른다).
"""

from __future__ import annotations

from sqlalchemy import select

from erp.modules.pj.models import PjProject

from .matkit import emp_dept, pjt_wh
from .projectkit import ok

DELIV = "/api/v1/pj/FrmWPJDelivPlanList"
INV = "/api/v1/pj/FrmWPJInvoice"
BILL = "/api/v1/pj/FrmWPJTaxBillSales"
BILL_LIST = "/api/v1/pj/FrmWPJTaxBillList"
RCPT = "/api/v1/pj/FrmWPJReceipt"
COND = {"deliv_date_from": "2027-06-01", "deliv_date_to": "2027-06-30"}


def make_issue_project(c, db, *, units: int = 2, **kw):
    """거래명세서매출시점이 `출고매출`인 프로젝트(납품기준·계약기준): 계약품목마다 청구비율 100%의 청구조건을 넣고 확정한다."""
    from plant_common.codes import code

    from .projectkit import confirm, create_project, info_of, open_doc, save

    info = create_project(c, db, units=units, type_name="HRSG 제작(계약금 청구)", **kw)
    doc = open_doc(c, info.pjt_seq)
    bill = [{"_state": "A", "contract_serl": r["serl"], "bill_kind_cd": code("7004", "잔금"), "bill_plan_date": "2027-07-10", "bill_rate": "100"}
            for r in doc["sheets"]["contract"]["rows"]]
    save(c, doc["head"], {"bill": bill})
    confirm(c, info.pjt_seq)
    return info_of(db, info.pjt_seq)


def deliv_query(c, pjt_seq: int, **cond) -> list[dict]:
    rows = ok(c.post(f"{DELIV}/query", json={"cond": COND | cond}))["sheets"]["list"]["rows"]
    return [r for r in rows if r["pjt_seq"] == pjt_seq]


def invoice_init(c, rows: list[dict]) -> dict:
    return ok(c.post(f"{DELIV}/jump/to_invoice", json={"rows": rows}))["init"]


def new_invoice(c, db, pjt, *, units: list[int] | None = None, qty: str | None = None, inv_date: str = "2026-12-10", **head) -> dict:
    """납품예정 → Jump → 저장. 호기 순번 `units`(0부터)의 납품품목을 담는다. 돌려주는 값: 저장 응답 key + 다시 읽은 문서."""
    rows = [r for r in deliv_query(c, pjt.pjt_seq) if units is None or r["unit_seq"] in [pjt.unit_seqs[u] for u in units]]
    init = invoice_init(c, rows)
    emp, dept = emp_dept(db)
    wh = pjt_wh(db, pjt.pjt_seq)
    h = init["head"] | {"inv_date": inv_date, "emp_seq": emp, "dept_seq": dept} | head
    items = [dict(r) | {"wh_seq": wh} | ({"qty": qty} if qty else {}) for r in init["sheets"]["items"]]
    k = ok(c.post(f"{INV}/save", json={"head": h, "sheets": {"items": items}}))["key"]
    return open_invoice(c, k["inv_seq"])


def open_invoice(c, inv_seq: int) -> dict:
    return ok(c.post(f"{INV}/query", json={"cond": {}, "key": {"inv_seq": inv_seq}}))


def ship(c, inv_seq: int, status: int = 200):
    r = c.post(f"{INV}/actions/ship", json={"key": {"inv_seq": inv_seq}})
    return ok(r) if status == 200 else r


def project_of(db, pjt_seq: int) -> PjProject:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        s.expunge(p)
        return p



# ---------------------------------------------------------------- 전표(05)

SLIP_WINDOW = "/api/v1/ac/FrmWACSlipAuto"


def enable_slip_type(db, name: str = "출고매출") -> None:
    """2차 전표유형(출고매출)은 사용 중지로 시작한다. 시험에서만 켠다."""
    from erp.modules.ac.models import AcSlipType

    with db() as s:
        s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == name)).one().use_yn = True
        s.commit()


def window_save(c, origin_kind: str, origin_seq: int) -> dict:
    """업무 화면 [전표처리]가 연 창을 흉내 낸다: 분개를 미리 보고(query) 그대로 저장한다. 저장 응답을 돌려준다."""
    doc = ok(c.post(f"{SLIP_WINDOW}/query", json={"cond": {}, "key": {"origin_kind": origin_kind, "origin_seq": origin_seq}}))
    return ok(c.post(f"{SLIP_WINDOW}/save", json={"head": doc["head"], "sheets": {}}))


def slip_journal(db, origin_kind: str, origin_seq: int) -> list[tuple]:
    """원천 문서의 전표 분개 (계정코드, 차변, 대변, 거래처코드). 전표가 없으면 빈 목록."""
    from erp.modules.ac.models import AcSlip

    from ..ac.slipfix import journal

    with db() as s:
        slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == origin_kind, AcSlip.origin_seq == origin_seq)).first()
        return journal(s, slip.slip_seq) if slip else []


def user_for(make_user, login_as, user_id: str, groups: list[str]):
    make_user(user_id, groups)
    return login_as(user_id)


# ---------------------------------------------------------------- 세금계산서(매출)·입금

def shipped_invoice(c, db, pjt, *, units: list[int] | None = None, inv_date: str = "2026-12-10") -> int:
    """거래명세서를 만들고 출고 처리한다. 거래명세서 번호를 돌려준다."""
    doc = new_invoice(c, db, pjt, units=units, inv_date=inv_date)
    ship(c, doc["head"]["inv_seq"])
    return doc["head"]["inv_seq"]


def bill_init(c, inv_seq: int) -> dict:
    return ok(c.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv_seq}]}))["init"]


def open_bill(c, bill_seq: int) -> dict:
    return ok(c.post(f"{BILL}/query", json={"cond": {}, "key": {"bill_seq": bill_seq}}))


def new_bill(c, db, inv_seq: int, *, qty: str | None = None, bill_date: str = "2026-12-11", rows: list[int] | None = None, **head) -> dict:
    """거래명세서 → Jump → 저장 → 다시 읽은 세금계산서. `qty`는 모든 행의 수량, `rows`는 담을 행 순번(0부터)."""
    init = bill_init(c, inv_seq)
    emp, dept = emp_dept(db)
    h = init["head"] | {"emp_seq": emp, "dept_seq": dept, "bill_date": bill_date} | head
    items = [dict(r) | ({"qty": qty} if qty else {}) for i, r in enumerate(init["sheets"]["items"]) if rows is None or i in rows]
    k = ok(c.post(f"{BILL}/save", json={"head": h, "sheets": {"items": items}}))["key"]
    return open_bill(c, k["bill_seq"])


def receipt_init(c, bill_seqs: list[int]) -> dict:
    return ok(c.post(f"{BILL}/jump/to_receipt", json={"rows": [{"bill_seq": bill_seqs[0]}]}))["init"]


def open_receipt(c, rcpt_seq: int) -> dict:
    return ok(c.post(f"{RCPT}/query", json={"cond": {}, "key": {"rcpt_seq": rcpt_seq}}))


def new_receipt(c, db, bill_seq: int, *, amt: str | None = None, kind: str = "보통예금", this_amt: str | None = None, rcpt_date: str = "2026-12-20",
                rows: list[dict] | None = None, status: int = 200, **head):
    """세금계산서 → Jump → 입금내역 한 줄(입금액 = 미수액) → 저장. 저장 응답을 돌려준다(성공이면 다시 읽은 입금)."""
    from plant_common.codes import code

    init = receipt_init(c, [bill_seq])
    emp, dept = emp_dept(db)
    bills = [dict(r) | ({"this_amt": this_amt} if this_amt else {}) for r in init["sheets"]["bills"]]
    total = amt or bills[0]["unreceived"]
    with db() as s:
        kind_cd = code("3005", kind, session=s)
    pays = rows if rows is not None else [{"_state": "A", "rcpt_kind_cd": kind_cd, "amt": total}]
    h = init["head"] | {"emp_seq": emp, "dept_seq": dept, "rcpt_date": rcpt_date} | head
    r = c.post(f"{RCPT}/save", json={"head": h, "sheets": {"rows": pays, "bills": bills}})
    if status != 200:
        assert r.status_code == status, r.text
        return r
    return open_receipt(c, ok(r)["key"]["rcpt_seq"])
