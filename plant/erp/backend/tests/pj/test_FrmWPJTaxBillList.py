"""프로젝트세금계산서조회 (ERP 02 S49)."""

import pytest
from sqlalchemy import select

from erp.modules.da.models import DaCust

from .projectkit import make_confirmed_project, ok
from .salekit import BILL_LIST, new_bill, new_receipt, shipped_invoice

COND = {"biz_unit_seq": 1, "bill_date_from": "2026-12-01", "bill_date_to": "2026-12-31"}


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def query(c, **cond) -> dict:
    return ok(c.post(f"{BILL_LIST}/query", json={"cond": COND | cond}))["sheets"]["list"]


def test_def_and_required_conditions(admin):
    d = admin.get(f"{BILL_LIST}/def").json()["def"]
    assert d["name"] == "프로젝트세금계산서조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJReceipt"] and d["sheets"][0]["total_row"] is True
    cond = {c["name"]: c for c in d["cond"]}
    assert cond["biz_unit_seq"]["required"] and cond["bill_date_from"]["required"] and cond["bill_date_to"]["required"]  # 사업단위 ★, 세금계산서일 ★
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")} == {
        "krw_sales_amt", "krw_vat_amt", "krw_total_amt", "received_amt", "unreceived_amt"}
    r = admin.post(f"{BILL_LIST}/query", json={"cond": {}})
    assert r.status_code == 422 and {"biz_unit_seq", "bill_date_from", "bill_date_to"} <= {e["field"] for e in r.json()["errors"]}


# S49: 세금계산서 행(번호·일자·구분·종류·청구처·대표 프로젝트·부서·담당자·수금예정일·금액·누계입금액·미수금잔액), 첫 행 TOTAL, 조건
def test_rows_total_and_conditions(admin, db, pjt):
    b1 = new_bill(admin, db, shipped_invoice(admin, db, pjt, units=[0]))["head"]
    b2 = new_bill(admin, db, shipped_invoice(admin, db, pjt, units=[1]), bill_date="2026-12-15")["head"]
    res = query(admin)
    mine = [r for r in res["rows"] if r["bill_seq"] in (b1["bill_seq"], b2["bill_seq"])]
    assert [r["bill_no"] for r in mine] == [b1["bill_no"], b2["bill_no"]]
    r = mine[0]
    assert (r["bill_date"], r["bill_kind"], r["bill_type_cd_nm"], r["pjt_cd"], r["krw_sales_amt"], r["krw_vat_amt"], r["krw_total_amt"],
            r["received_amt"], r["unreceived_amt"]) == ("2026-12-11", "매출", "세금계산서(일반)", pjt.pjt_no, 500000, 50000, 550000, 0, 550000)
    assert r["bill_cust_cd"] and r["emp_nm"] and r["dept_nm"]
    tot = res["total"]
    assert tot["bill_no"] == "TOTAL" and tot["krw_total_amt"] == sum(x["krw_total_amt"] for x in res["rows"]) >= 1100000
    q = lambda **c: [x["bill_seq"] for x in query(admin, **c)["rows"] if x["bill_seq"] in (b1["bill_seq"], b2["bill_seq"])]  # noqa: E731
    assert q(bill_date_from="2026-12-12") == [b2["bill_seq"]] and q(bill_date_to="2026-12-12") == [b1["bill_seq"]]  # 세금계산서일
    assert q(bill_kind="청구") == [] and len(q(bill_kind="매출")) == 2  # 청구(S45)는 2차라 없다
    assert q(bill_no=b2["bill_no"]) == [b2["bill_seq"]] and q(bill_type_cd=b1["bill_type_cd"]) == q()
    assert q(pjt_no="ZZZ") == [] and len(q(pjt_no=pjt.pjt_no)) == 2 and len(q(pjt_seq=pjt.pjt_seq)) == 2
    assert len(q(type_seq=1)) == 2 and q(type_seq=-1) == []
    assert q(bill_cust_seq=b1["bill_cust_seq"]) == q() and q(bill_cust_seq=-1) == [] and q(dept_seq=-1) == [] and q(emp_seq=-1) == []
    assert query(admin, biz_unit_seq=-1)["rows"] == []


# 진행상태: 입금을 받으면 누계입금액·미수금잔액이 바뀌고 미수 / 완료로 갈린다
def test_state_follows_receipts(admin, db, pjt):
    b = new_bill(admin, db, shipped_invoice(admin, db, pjt, units=[0]))["head"]["bill_seq"]
    new_receipt(admin, db, b, amt="150000", this_amt="150000")
    r = next(x for x in query(admin, state="미수")["rows"] if x["bill_seq"] == b)
    assert (r["received_amt"], r["unreceived_amt"]) == (150000, 400000)
    assert [x for x in query(admin, state="완료")["rows"] if x["bill_seq"] == b] == []
    new_receipt(admin, db, b)
    assert [x["bill_seq"] for x in query(admin, state="완료")["rows"] if x["bill_seq"] == b] == [b]
    assert [x for x in query(admin, state="미수")["rows"] if x["bill_seq"] == b] == []


# Jump [프로젝트입금입력]: 고른 세금계산서를 미수액만큼 배분한 새 입금. 같은 수금처·통화끼리만
def test_jump_to_receipt(admin, db, pjt):
    b1 = new_bill(admin, db, shipped_invoice(admin, db, pjt, units=[0]))["head"]["bill_seq"]
    b2 = new_bill(admin, db, shipped_invoice(admin, db, pjt, units=[1]))["head"]["bill_seq"]
    new_receipt(admin, db, b2, amt="50000", this_amt="50000")
    r = ok(admin.post(f"{BILL_LIST}/jump/to_receipt", json={"rows": [{"bill_seq": b1}, {"bill_seq": b2}]}))
    assert r["program_id"] == "FrmWPJReceipt"
    rows = r["init"]["sheets"]["bills"]
    assert [(x["bill_seq"], x["unreceived"], x["this_amt"]) for x in rows] == [(b1, "550000", "550000"), (b2, "500000", "500000")]
    assert r["init"]["head"]["payer_cust_seq"] and r["init"]["head"]["curr_cd"] == "KRW"
    with db() as s:
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(1)).first().cust_seq
    p2 = make_confirmed_project(admin, db, units=1, cust_seq=other)
    b3 = new_bill(admin, db, shipped_invoice(admin, db, p2))["head"]["bill_seq"]
    r = admin.post(f"{BILL_LIST}/jump/to_receipt", json={"rows": [{"bill_seq": b1}, {"bill_seq": b3}]})
    assert r.status_code == 409 and "수금처" in r.json()["message"]
    new_receipt(admin, db, b1)  # 미수액이 없는 세금계산서만 고르면 넘길 것이 없다
    r = admin.post(f"{BILL_LIST}/jump/to_receipt", json={"rows": [{"bill_seq": b1}]})
    assert r.status_code == 409 and "미수액" in r.json()["message"]
    assert admin.post(f"{BILL_LIST}/jump/to_receipt", json={"rows": []}).status_code == 404


# 8.3 권한 없는 프로젝트의 세금계산서는 나오지 않는다
def test_visibility(admin, db, pjt, make_user, login_as):
    b = new_bill(admin, db, shipped_invoice(admin, db, pjt))["head"]["bill_seq"]
    make_user("billlistuser", ["영업/수출"])
    c = login_as("billlistuser")
    assert [r for r in query(c)["rows"] if r["bill_seq"] == b] == []



# 검토 지적 12: 첫 행의 프로젝트만이 아니라 행의 프로젝트 전부에 권한이 있어야 나온다
def test_visibility_checks_every_row_project(admin, db, pjt, make_user, login_as):
    from erp.modules.pj.models import PjAuth, SlPjtTaxBillRow
    from erp.modules.sy.models import SyUser

    other = make_confirmed_project(admin, db, units=1)
    b = new_bill(admin, db, shipped_invoice(admin, db, pjt))["head"]["bill_seq"]
    make_user("billlistuser2", ["영업/수출"])
    with db() as s:
        first = s.scalars(select(SlPjtTaxBillRow).where(SlPjtTaxBillRow.bill_seq == b)).first()
        s.add(SlPjtTaxBillRow(bill_seq=b, serl=99, pjt_seq=other.pjt_seq, item_seq=first.item_seq, qty=first.qty))  # 둘째 행은 다른 프로젝트
        emp = s.scalars(select(SyUser).where(SyUser.user_id == "billlistuser2")).one().emp_seq
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp, grant_kind="수동"))  # 첫 행의 프로젝트에만 권한
    c = login_as("billlistuser2")
    assert [r for r in query(c)["rows"] if r["bill_seq"] == b] == []
    with db() as s:
        s.add(PjAuth(pjt_seq=other.pjt_seq, emp_seq=emp, grant_kind="수동"))
    assert [r["bill_seq"] for r in query(c)["rows"] if r["bill_seq"] == b] == [b]
