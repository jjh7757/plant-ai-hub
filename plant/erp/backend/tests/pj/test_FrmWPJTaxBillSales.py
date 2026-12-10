"""프로젝트세금계산서입력(매출) (ERP 02 S48, 7.9·7.10절, 9절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from erp.modules.ac import services as ac
from erp.modules.ac.models import AcAutoSlipCfg, AcBizClose, AcSlip
from erp.modules.da.models import DaBizUnit, DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.pj.models import PjClose, PjSuperAuth, SlPjtInvoiceRow

from .matkit import emp_dept
from .projectkit import make_confirmed_project, ok
from .salekit import (
    BILL, INV, bill_init, make_issue_project, new_bill, new_invoice, open_bill, open_invoice, receipt_init, ship, shipped_invoice,
    slip_journal, window_save,
)


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)  # 매출시점 세금계산서매출


def billed(db, inv_seq: int) -> list[Decimal]:
    with db() as s:
        return [Decimal(r.billed_qty) for r in s.scalars(select(SlPjtInvoiceRow).where(SlPjtInvoiceRow.inv_seq == inv_seq).order_by(SlPjtInvoiceRow.serl))]


def save_raw(c, head: dict, items: list[dict], status: int = 200):
    r = c.post(f"{BILL}/save", json={"head": head, "sheets": {"items": items}})
    assert r.status_code == status, r.text
    return r


def test_def_and_menu(admin):
    d = admin.get(f"{BILL}/def").json()["def"]
    assert d["name"] == "프로젝트세금계산서입력(매출)" and d["kind"] == "입력"
    assert [a["id"] for a in d["actions"]] == ["slip", "slip_cancel"] and [j["target"] for j in d["jumps"]] == ["FrmWPJReceipt"]
    names = {c["name"] for c in d["sheets"][0]["columns"]}
    assert {"inv_date", "inv_no", "sales_account_seq", "vat_rate", "vat_incl_yn", "amt", "vat_amt", "total_amt"} <= names  # 시트 "매출내역"
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJTaxBillSales"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# 규칙: 매출과 청구가 동시에 일어난다 — 저장하면 거래명세서 행의 청구수량(billed_qty)이 차고, 금액은 수량 × 단가 + 부가세 10%
def test_save_amounts_and_billed_qty(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt)
    doc = new_bill(admin, db, inv)
    h = doc["head"]
    assert h["bill_no"].startswith("20261211") and len(h["bill_no"]) == 12 and h["sales_kind_cd_nm"] == "프로젝트매출" and h["receipt_type"] == "청구"
    assert (h["sales_amt"], h["vat_amt"], h["total_amt"]) == ("1000000", "100000", "1100000")
    assert (h["krw_sales_amt"], h["krw_vat_amt"], h["krw_total_amt"], h["received_amt"]) == (1000000, 100000, 1100000, 0)
    assert h["contra_account_cd"] == "10800" and h["vat_account_cd"] == "25500" and h["evid_cd_nm"] == "전자세금계산서(일반과세)"  # 종류의 기본 증빙
    rows = doc["sheets"]["items"]["rows"]
    assert [(r["inv_date"], r["inv_no"], r["qty"], r["amt"], r["vat_amt"], r["total_amt"]) for r in rows] == [
        ("2026-12-10", open_invoice(admin, inv)["head"]["inv_no"], "1", "500000", "50000", "550000")] * 2
    assert all(r["sales_account_seq"] and r["from_kind"] == "SLINV" and r["from_seq"] == inv for r in rows)
    assert billed(db, inv) == [Decimal(1), Decimal(1)]
    # 모두 넘겼으면 더 넘길 수 없다. 세금계산서가 걸린 거래명세서는 출고취소할 수 없다(S47 규칙 5)
    r = admin.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv}]})
    assert r.status_code == 409 and "이미 모두" in r.json()["message"]
    assert ship(admin, inv, status=409).status_code == 409
    # 삭제하면 청구수량이 되돌아온다
    ok(admin.post(f"{BILL}/delete", json={"key": {"bill_seq": h["bill_seq"]}}))
    assert billed(db, inv) == [Decimal(0), Decimal(0)] and open_bill(admin, h["bill_seq"])["head"] is None


# 부분 청구: 수량을 줄여 저장하고 나머지는 다시 넘긴다. 청구할 수 있는 수량을 넘으면 막는다
def test_partial_billing_and_limit(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt, units=[0])
    init = bill_init(admin, inv)
    emp, dept = emp_dept(db)
    head = init["head"] | {"emp_seq": emp, "dept_seq": dept, "bill_date": "2026-12-11"}
    item = dict(init["sheets"]["items"][0])
    r = save_raw(admin, head, [item | {"qty": "2"}], status=422)
    assert r.json()["errors"][0]["field"] == "qty" and "청구할 수 있는 수량" in r.json()["errors"][0]["message"]
    save_raw(admin, head, [item | {"qty": "0.4"}])
    assert billed(db, inv) == [Decimal("0.4")]
    again = bill_init(admin, inv)["sheets"]["items"][0]
    assert again["qty"] == "0.6" and again["amt"] == "300000"  # 나머지만 넘어온다
    second = save_raw(admin, head, [again]).json()["key"]
    assert billed(db, inv) == [Decimal(1)]
    # 두 번째 세금계산서에서 수량을 늘리려 하면 첫 번째가 쥔 수량을 뺀 만큼만 된다
    r = save_raw(admin, open_bill(admin, second["bill_seq"])["head"], [open_bill(admin, second["bill_seq"])["sheets"]["items"]["rows"][0] | {"_state": "U", "qty": "0.7"}],
                 status=422)
    assert "청구할 수 있는 수량(0.6)" in r.json()["errors"][0]["message"]


# 규칙: 출고 처리된 거래명세서 행만 가져온다 / 매출시점이 세금계산서매출인 거래명세서만(출고매출의 청구는 청구조건을 따라 S45)
def test_only_shipped_bill_point_invoices(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)  # 아직 출고 전
    inv = doc["head"]["inv_seq"]
    r = admin.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv}]})
    assert r.status_code == 409 and "출고" in r.json()["message"]
    shipped = shipped_invoice(admin, db, make_confirmed_project(admin, db, units=1))
    init = bill_init(admin, shipped)
    emp, dept = emp_dept(db)
    row = dict(init["sheets"]["items"][0]) | {"from_seq": inv, "from_serl": 1}  # 출고 전 거래명세서 행을 직접 가리킨다
    r = save_raw(admin, init["head"] | {"emp_seq": emp, "dept_seq": dept}, [row], status=422)
    assert "출고 처리되지 않았" in r.json()["errors"][0]["message"]
    issue = make_issue_project(admin, db, units=1)  # 출고매출 시점
    inv2 = shipped_invoice(admin, db, issue)
    r = admin.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv2}]})
    assert r.status_code == 409 and "출고매출" in r.json()["message"]
    row2 = dict(init["sheets"]["items"][0]) | {"from_seq": inv2, "from_serl": 1}
    r = save_raw(admin, init["head"] | {"emp_seq": emp, "dept_seq": dept}, [row2], status=422)
    assert "세금계산서매출이 아닙니다" in r.json()["errors"][0]["message"]


# 규칙: 세금계산서일은 거래명세서일보다 앞설 수 없다. 단가·품목은 거래명세서 행 그대로(서버가 정한다)
def test_bill_date_not_before_invoice_date(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt, units=[0])
    init = bill_init(admin, inv)
    emp, dept = emp_dept(db)
    head = init["head"] | {"emp_seq": emp, "dept_seq": dept, "bill_date": "2026-12-09"}  # 거래명세서일 2026-12-10보다 이르다
    r = save_raw(admin, head, init["sheets"]["items"], status=422)
    assert r.json()["errors"][0]["field"] == "bill_date" and "앞설 수 없습니다" in r.json()["errors"][0]["message"]
    item = dict(init["sheets"]["items"][0]) | {"price": "1", "item_seq": 999999, "pjt_seq": 999999}
    k = save_raw(admin, init["head"] | {"emp_seq": emp, "dept_seq": dept, "bill_date": "2026-12-10"}, [item]).json()["key"]
    row = open_bill(admin, k["bill_seq"])["sheets"]["items"]["rows"][0]
    assert row["price"] == "500000" and row["item_seq"] == pjt.item_seq and row["pjt_seq"] == pjt.pjt_seq


# 규칙: 공급사업자번호 기본값은 로그인 사용자 부서의 사업자번호. 수금처 기본값은 프로젝트 매출처이고 바꿀 수 있다
def test_supplier_biz_no_default_and_payer(admin, db, pjt, make_user, login_as):
    inv = shipped_invoice(admin, db, pjt, units=[0])
    with db() as s:
        dept = s.scalars(select(DaDept).where(DaDept.biz_reg_seq.is_not(None)).order_by(DaDept.dept_cd)).first()
        from erp.modules.da.models import DaBizReg, DaCust

        no = s.get(DaBizReg, dept.biz_reg_seq).biz_reg_no
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(2)).first().cust_seq
        dept_seq = dept.dept_seq
    emp = make_user("billsupplier", ["영업/수출"])
    with db() as s:
        from erp.modules.sy.models import SyUser

        e = s.get(HrEmp, s.get(SyUser, emp).emp_seq)
        e.dept_seq = dept_seq
        s.add(PjSuperAuth(emp_seq=e.emp_seq))  # 프로젝트 권한(슈퍼 권한자)
        s.commit()
        emp_seq = e.emp_seq
    c = login_as("billsupplier")
    init = bill_init(c, inv)
    assert init["head"]["supplier_biz_no"] == no and init["head"]["bill_cust_seq"] == init["head"]["bill_cust_seq"]
    h = init["head"] | {"emp_seq": emp_seq, "dept_seq": dept_seq, "bill_date": "2026-12-11", "bill_cust_seq": other, "supplier_biz_no": None}
    k = ok(c.post(f"{BILL}/save", json={"head": h, "sheets": {"items": init["sheets"]["items"]}}))["key"]
    doc = open_bill(c, k["bill_seq"])["head"]
    assert doc["supplier_biz_no"] == no and doc["bill_cust_seq"] == other  # 비어 있으면 사용자 부서의 번호로 채우고, 수금처는 바꿀 수 있다


# 7.9 [전표처리] = 전표입력(자동전표) 창. 분개: 차) 외상매출금 / 대) 제품매출·부가세예수금. [전표취소]는 05 `delete_auto_slip`. 전표가 있으면 고치지 못한다
def test_slip_and_cancel(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt)
    doc = new_bill(admin, db, inv)
    b = doc["head"]["bill_seq"]
    r = ok(admin.post(f"{BILL}/actions/slip", json={"key": {"bill_seq": b}}))
    assert r["open"] == {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": "SLTAXBILL", "origin_seq": b}}
    window_save(admin, "SLTAXBILL", b)
    j = slip_journal(db, "SLTAXBILL", b)
    assert sorted(x[:3] for x in j) == sorted([("10800", 1100000, 0), ("40100", 0, 500000), ("40100", 0, 500000), ("25500", 0, 100000)])
    head = open_bill(admin, b)["head"]
    assert head["slip_no"]  # on_posted가 세금계산서에 전표번호를 남긴다
    assert admin.post(f"{BILL}/actions/slip", json={"key": {"bill_seq": b}}).status_code == 409  # 같은 문서에 전표는 하나
    r = admin.post(f"{BILL}/save", json={"head": head | {"note": "고침"}, "sheets": {}})
    assert r.status_code == 409 and "전표" in r.json()["message"]
    assert admin.post(f"{BILL}/delete", json={"key": {"bill_seq": b}}).status_code == 409
    r = admin.post(f"{BILL}/actions/slip_cancel", json={"key": {"bill_seq": b}})
    assert r.status_code == 409 and "승인" in r.json()["message"]  # 자동승인된 전표는 승인취소가 먼저(05)
    with db() as s:
        slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "SLTAXBILL", AcSlip.origin_seq == b)).one()
        ac.cancel_slip_approval(s, slip.slip_seq, user_seq=None)
        s.commit()
    ok(admin.post(f"{BILL}/actions/slip_cancel", json={"key": {"bill_seq": b}}))
    assert slip_journal(db, "SLTAXBILL", b) == [] and open_bill(admin, b)["head"]["slip_no"] is None
    assert admin.post(f"{BILL}/save", json={"head": open_bill(admin, b)["head"] | {"note": "고침"}, "sheets": {}}).status_code == 200
    assert admin.post(f"{BILL}/actions/slip_cancel", json={"key": {"bill_seq": b}}).status_code == 409  # 지울 전표가 없다


# 규칙: 전표번호가 생기지 않으면 05의 자동전표환경설정을 확인하라고 알린다(`세금계산서 전표번호 생성 여부` = 아니오)
def test_slip_number_generation_off(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt, units=[0])
    b = new_bill(admin, db, inv)["head"]["bill_seq"]
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        row = s.scalars(select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == bu.acc_unit_seq, AcAutoSlipCfg.cfg_kind == "SLIP_NO_GEN")).first()
        row.cfg_value = "아니오"
        s.commit()
    r = admin.post(f"{BILL}/actions/slip", json={"key": {"bill_seq": b}})
    assert r.status_code == 409 and "자동전표환경설정" in r.json()["message"]


# 마감: 영업매출마감(05) 달은 저장·삭제를 막고, 프로젝트마감(02) 달은 실적 입력을 막는다
def test_closed_months(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt)
    init = bill_init(admin, inv)
    emp, dept = emp_dept(db)
    head = init["head"] | {"emp_seq": emp, "dept_seq": dept, "bill_date": "2026-12-11"}
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.add(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm="202612", biz_kind="SALES", is_closed=True))
        s.commit()
        biz, acc = bu.biz_unit_seq, bu.acc_unit_seq
    assert "영업매출마감" in save_raw(admin, head, init["sheets"]["items"], status=409).json()["message"]
    with db() as s:
        s.get(AcBizClose, (acc, "202612", "SALES")).is_closed = False
        s.add(PjClose(biz_unit_seq=biz, close_ym="202612", is_closed=True, is_mh_closed=False))
        s.commit()
    assert "프로젝트마감" in save_raw(admin, head, init["sheets"]["items"], status=409).json()["message"]
    with db() as s:
        for c in s.scalars(select(PjClose)):
            c.is_closed = False
        s.commit()
    k = save_raw(admin, head, init["sheets"]["items"]).json()["key"]
    with db() as s:
        s.get(AcBizClose, (acc, "202612", "SALES")).is_closed = True
        s.commit()
    assert admin.post(f"{BILL}/delete", json={"key": {"bill_seq": k["bill_seq"]}}).status_code == 409


# 8.3 권한: 읽고쓰기 권한이 없으면 403, 프로젝트 권한이 없으면 행이 보이지 않고 저장도 403
def test_permissions(admin, db, pjt, make_user, login_as):
    inv = shipped_invoice(admin, db, pjt)
    doc = new_bill(admin, db, inv)
    make_user("billnoauth", ["구매/수입"])
    assert login_as("billnoauth").post(f"{BILL}/save", json={"head": doc["head"], "sheets": {}}).status_code == 403
    make_user("billnoproj", ["영업/수출"])
    c = login_as("billnoproj")
    assert c.post(f"{BILL}/query", json={"cond": {}, "key": {"bill_seq": doc["head"]["bill_seq"]}}).status_code == 403  # 머리(총액)도 막는다
    assert c.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv}]}).status_code in (403, 409)
    init = bill_init(admin, shipped_invoice(admin, db, make_confirmed_project(admin, db, units=1)))
    emp, dept = emp_dept(db)
    r = c.post(f"{BILL}/save", json={"head": init["head"] | {"emp_seq": emp, "dept_seq": dept}, "sheets": {"items": init["sheets"]["items"]}})
    assert r.status_code == 403


# Jump [프로젝트입금입력]: 이 세금계산서를 미수액만큼 배분한 새 입금
def test_jump_to_receipt(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt)
    b = new_bill(admin, db, inv)["head"]["bill_seq"]
    init = receipt_init(admin, [b])
    assert init["head"]["payer_cust_seq"] and init["head"]["curr_cd"] == "KRW" and init["head"]["is_advance"] is False
    r = init["sheets"]["bills"][0]
    assert (r["bill_seq"], r["bill_total"], r["unreceived"], r["this_amt"], r["this_krw_amt"]) == (b, "1100000", "1100000", "1100000", 1100000)
    assert r["bill_no"] and r["pjt_cd"] == pjt.pjt_no and r["_state"] == "A"



# 머리를 고쳐 이미 저장한 행과 어긋나게 할 수 없다: 세금계산서일을 거래명세서일보다 앞으로 옮길 수 없고, 매출내역이 하나도 없는 세금계산서는 저장하지 않는다
def test_head_edit_must_match_saved_rows(admin, db, pjt):
    inv = shipped_invoice(admin, db, pjt, units=[0])
    doc = new_bill(admin, db, inv)
    r = admin.post(f"{BILL}/save", json={"head": doc["head"] | {"bill_date": "2026-12-09"}, "sheets": {}})
    assert r.status_code == 422 and "앞설 수 없습니다" in r.json()["message"]
    rows = doc["sheets"]["items"]["rows"]
    r = admin.post(f"{BILL}/save", json={"head": doc["head"], "sheets": {"items": [x | {"_state": "D"} for x in rows]}})
    assert r.status_code == 422 and "매출내역이 없습니다" in r.json()["message"]
    assert billed(db, inv) == [Decimal(1)]  # 롤백됐다


# 검토 지적 3: 프로젝트 권한이 없으면 문서 키만으로 삭제·머리 저장·전표 액션·입금 넘기기를 할 수 없다
def test_doc_actions_need_project_access(admin, db, pjt, make_user, login_as):
    from erp.modules.pj.models import SlPjtTaxBill

    inv = shipped_invoice(admin, db, pjt)
    doc = new_bill(admin, db, inv)
    bill = doc["head"]["bill_seq"]
    make_user("billnoproj2", ["영업/수출"])
    c = login_as("billnoproj2")
    assert c.post(f"{BILL}/delete", json={"key": {"bill_seq": bill}}).status_code == 403
    assert c.post(f"{BILL}/save", json={"head": doc["head"] | {"note": "침입"}, "sheets": {}}).status_code == 403
    for a in ("slip", "slip_cancel"):
        assert c.post(f"{BILL}/actions/{a}", json={"key": {"bill_seq": bill}}).status_code == 403, a
    assert c.post(f"{BILL}/jump/to_receipt", json={"rows": [{"bill_seq": bill}]}).status_code == 403
    with db() as s:
        assert s.get(SlPjtTaxBill, bill) is not None
