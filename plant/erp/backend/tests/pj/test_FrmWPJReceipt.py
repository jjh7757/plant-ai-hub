"""프로젝트입금입력 (ERP 02 S50, 7.9·7.10절, 9절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services as ac
from erp.modules.ac.models import AcBizClose, AcSlip, AcSlipRow
from erp.modules.da.models import DaBizUnit, DaCust
from erp.modules.pj.models import SlPjtReceipt, SlPjtReceiptRow, SlPjtTaxBill

from .matkit import emp_dept
from .projectkit import make_confirmed_project, ok
from .salekit import (
    BILL_LIST, RCPT, new_bill, new_receipt, open_receipt, receipt_init, shipped_invoice, slip_journal, window_save,
)


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


@pytest.fixture()
def bill(admin, db, pjt):
    """550,000원 세금계산서(매출) 한 장(호기 하나). 전표는 아직 없다."""
    inv = shipped_invoice(admin, db, pjt, units=[0])
    return new_bill(admin, db, inv)["head"]["bill_seq"]


def bill_state(db, bill_seq: int) -> SlPjtTaxBill:
    with db() as s:
        b = s.get(SlPjtTaxBill, bill_seq)
        s.expunge(b)
        return b


def list_rows(c, **cond) -> list[dict]:
    q = {"biz_unit_seq": 1, "bill_date_from": "2026-12-01", "bill_date_to": "2026-12-31"} | cond
    return ok(c.post(f"{BILL_LIST}/query", json={"cond": q}))["sheets"]["list"]["rows"]


def test_def_and_menu(admin):
    d = admin.get(f"{RCPT}/def").json()["def"]
    assert d["name"] == "프로젝트입금입력" and d["kind"] == "입력" and [a["id"] for a in d["actions"]] == ["bill_query", "slip", "slip_cancel"]
    assert next(a for a in d["actions"] if a["id"] == "bill_query")["send"] == ["cond", "head"]
    assert [s["id"] for s in d["sheets"]] == ["rows", "bills"] and d["jumps"] == []
    assert {c["name"] for c in d["cond"]} >= {"bill_date_from", "bill_date_to", "pjt_name", "pjt_no"}  # 세금계산서 내역조회의 조건
    cols = {c["name"] for c in d["sheets"][1]["columns"]}
    assert {"bill_no", "bill_date", "unreceived", "krw_unreceived", "this_amt", "this_krw_amt"} <= cols
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") in ("FrmWPJReceipt", "FrmWPJTaxBillList")]
    assert len(nodes) >= 2 and all(n.get("implemented", True) for n in nodes)


# 규칙: 전액 입금 — 입금액 = 금회입금액, 차액 0. 세금계산서 누계입금액이 차고 S49 진행상태가 완료가 된다. 번호는 입금일 + 4자리
def test_full_payment(admin, db, bill, pjt):
    doc = new_receipt(admin, db, bill)
    h = doc["head"]
    assert h["rcpt_no"].startswith("20261220") and len(h["rcpt_no"]) == 12 and h["contra_account_cd"] == "10800"
    assert (h["rcpt_amt"], h["krw_rcpt_amt"], h["bill_amt"], h["krw_bill_amt"], h["diff_amt"], h["krw_diff_amt"]) == (
        "550000", 550000, "550000", 550000, "0", 0)
    assert [(r["amt"], r["krw_amt"], r["rcpt_kind_cd_nm"]) for r in doc["sheets"]["rows"]["rows"]] == [("550000", 550000, "보통예금")]
    a = doc["sheets"]["bills"]["rows"][0]
    assert (a["bill_seq"], a["this_amt"], a["this_krw_amt"], a["unreceived"], a["pjt_cd"]) == (bill, "550000", 550000, "550000", pjt.pjt_no)
    assert bill_state(db, bill).received_amt == 550000
    rows = [r for r in list_rows(admin) if r["bill_seq"] == bill]
    assert (rows[0]["krw_total_amt"], rows[0]["received_amt"], rows[0]["unreceived_amt"]) == (550000, 550000, 0)
    assert [r["bill_seq"] for r in list_rows(admin, state="완료")] == [bill] and [r for r in list_rows(admin, state="미수") if r["bill_seq"] == bill] == []


# 규칙: 금회입금액을 줄여 부분 입금을 한다. 한 세금계산서에 입금을 여러 번 나눠 받을 수 있고 미수액은 그만큼 줄어든다
def test_partial_payments(admin, db, bill):
    first = new_receipt(admin, db, bill, amt="200000", this_amt="200000")
    assert bill_state(db, bill).received_amt == 200000
    a = first["sheets"]["bills"]["rows"][0]
    assert (a["this_amt"], a["unreceived"]) == ("200000", "550000")  # 미수액은 이 입금이 반제한 몫을 뺀 한도다
    assert [r["unreceived_amt"] for r in list_rows(admin, state="미수") if r["bill_seq"] == bill] == [350000]
    second = new_receipt(admin, db, bill)  # Jump의 기본값: 남은 미수액 전부
    assert second["sheets"]["bills"]["rows"][0]["this_amt"] == "350000" and bill_state(db, bill).received_amt == 550000
    # 이 입금의 금회입금액을 고칠 때 한도는 다른 입금이 이미 반제한 몫을 뺀 값이다
    row = first["sheets"]["bills"]["rows"][0]
    pay = first["sheets"]["rows"]["rows"][0]
    h = first["head"]
    r = admin.post(f"{RCPT}/save", json={"head": h, "sheets": {"rows": [pay | {"_state": "U", "amt": "250000"}],
                                                              "bills": [row | {"_state": "U", "this_amt": "250000"}]}})
    assert r.status_code == 422 and "미수액(200000)" in r.json()["errors"][0]["message"]


# 규칙: 입금액과 금회입금액 합계(처리액)에 차액이 있으면 저장하지 않는다 / 금회입금액은 미수액을 넘을 수 없다(7.10절)
def test_difference_and_limit_block_save(admin, db, bill):
    r = new_receipt(admin, db, bill, amt="550000", this_amt="500000", status=422)
    assert "차액" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SlPjtReceipt)).first() is None  # 저장되지 않았다
    r = new_receipt(admin, db, bill, amt="600000", this_amt="600000", status=422)
    assert r.json()["errors"][0]["field"] == "this_amt" and "미수액(550000)" in r.json()["errors"][0]["message"]
    r = new_receipt(admin, db, bill, amt="0", this_amt="550000", status=422)  # 입금액 0
    assert r.status_code == 422
    r = new_receipt(admin, db, bill, rows=[], this_amt="550000", status=422)  # 입금내역이 없다
    assert r.status_code == 422


# 규칙: 수금처·통화는 세금계산서와 같아야 하고, 같은 세금계산서를 두 번 넣을 수 없다
def test_payer_currency_and_duplicate(admin, db, bill):
    with db() as s:
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(3)).first().cust_seq
    r = new_receipt(admin, db, bill, payer_cust_seq=other, status=422)
    assert "수금처가 입금의 수금처와 다릅니다" in r.json()["errors"][0]["message"]
    r = new_receipt(admin, db, bill, curr_cd="USD", exch_rate="1300", status=422)
    assert "통화" in r.json()["errors"][0]["message"]
    init = receipt_init(admin, [bill])
    emp, dept = emp_dept(db)
    row = init["sheets"]["bills"][0] | {"this_amt": "250000"}
    pays = [{"_state": "A", "rcpt_kind_cd": code("3005", "보통예금"), "amt": "500000"}]
    r = admin.post(f"{RCPT}/save", json={"head": init["head"] | {"emp_seq": emp, "dept_seq": dept}, "sheets": {"rows": pays, "bills": [row, dict(row)]}})
    assert r.status_code == 422 and "두 번" in r.json()["errors"][0]["message"]


# 규칙: 선수금을 켜면 세금계산서 없이 입금만 받는다(분개 대변 선수금). 세금계산서를 배분하면 막는다
def test_advance_receipt(admin, db, bill, pjt):
    emp, dept = emp_dept(db)
    init = receipt_init(admin, [bill])
    head = init["head"] | {"emp_seq": emp, "dept_seq": dept, "is_advance": True}
    pays = [{"_state": "A", "rcpt_kind_cd": code("3005", "현금"), "amt": "100000"}]
    r = admin.post(f"{RCPT}/save", json={"head": head, "sheets": {"rows": pays, "bills": init["sheets"]["bills"]}})
    assert r.status_code == 422 and "선수금" in r.json()["errors"][0]["message"]
    r = admin.post(f"{RCPT}/save", json={"head": head, "sheets": {"rows": pays}})
    doc = open_receipt(admin, ok(r)["key"]["rcpt_seq"])
    assert doc["head"]["contra_account_cd"] == "25900" and doc["head"]["diff_amt"] == "0" and doc["head"]["bill_amt"] == "0"  # 상대계정 = 선수금
    assert doc["sheets"]["bills"]["rows"] == [] and bill_state(db, bill).received_amt == 0
    # 선수 입금 전표: 차) 현금 / 대) 선수금, 반제 대상 없음
    window_save(admin, "SLRECEIPT", doc["head"]["rcpt_seq"])
    assert [x[:3] for x in slip_journal(db, "SLRECEIPT", doc["head"]["rcpt_seq"])] == [("10100", 100000, 0), ("25900", 0, 100000)]


# [세금계산서 내역조회]: 같은 수금처·통화의 미수 세금계산서를 새 행(A)으로, 이미 넣은 것·조건 밖은 빼고, 권한 없는 프로젝트는 뺀다
def test_bill_query_action(admin, db, pjt, bill):
    emp, dept = emp_dept(db)
    head = receipt_init(admin, [bill])["head"] | {"emp_seq": emp, "dept_seq": dept}

    def query(cond=None, **over):
        h = head | over
        return admin.post(f"{RCPT}/actions/bill_query", json={"cond": cond or {}, "head": h, "sheets": {}})

    rows = ok(query())["rows"]["bills"]
    assert [(r["bill_seq"], r["_state"], r["this_amt"], r["unreceived"]) for r in rows] == [(bill, "A", "550000", "550000")]
    assert rows[0]["pjt_cd"] == pjt.pjt_no and rows[0]["bill_date"] == "2026-12-11"
    assert ok(query({"bill_date_from": "2026-12-12"}))["rows"]["bills"] == [] and ok(query({"bill_date_to": "2026-12-10"}))["rows"]["bills"] == []
    assert len(ok(query({"pjt_no": pjt.pjt_no[:6]}))["rows"]["bills"]) == 1 and ok(query({"pjt_no": "ZZZ"}))["rows"]["bills"] == []
    assert len(ok(query({"pjt_name": pjt.pjt_name}))["rows"]["bills"]) == 1 and ok(query({"pjt_name": "없는프로젝트"}))["rows"]["bills"] == []
    with db() as s:
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(3)).first().cust_seq
    assert ok(query(payer_cust_seq=other))["rows"]["bills"] == []  # 다른 수금처의 세금계산서는 안 나온다
    assert ok(query(curr_cd="USD"))["rows"]["bills"] == []  # 다른 통화도
    assert query(payer_cust_seq=None).status_code == 422 and query(is_advance=True).status_code == 409
    new_receipt(admin, db, bill)  # 전액 입금하면 더 나오지 않는다
    assert ok(query())["rows"]["bills"] == []


# 7.9 입금 [전표처리]: 세금계산서 전표가 먼저 있어야 한다. 분개: 차) 입금구분의 계정 / 대) 외상매출금(세금계산서 전표의 행을 반제). [전표취소]·잠금
def test_slip_clears_bill_and_cancel(admin, db, bill):
    rc = new_receipt(admin, db, bill, amt="200000", this_amt="200000")["head"]["rcpt_seq"]
    r = admin.post(f"{RCPT}/actions/slip", json={"key": {"rcpt_seq": rc}})
    assert r.status_code == 409 and "세금계산서" in r.json()["message"] and "전표" in r.json()["message"]
    window_save(admin, "SLTAXBILL", bill)  # 세금계산서의 전표를 먼저 만든다
    r = ok(admin.post(f"{RCPT}/actions/slip", json={"key": {"rcpt_seq": rc}}))
    assert r["open"] == {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": "SLRECEIPT", "origin_seq": rc}}
    window_save(admin, "SLRECEIPT", rc)
    assert [x[:3] for x in slip_journal(db, "SLRECEIPT", rc)] == [("10300", 200000, 0), ("10800", 0, 200000)]
    with db() as s:
        bill_slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "SLTAXBILL", AcSlip.origin_seq == bill)).one()
        rcpt_slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "SLRECEIPT", AcSlip.origin_seq == rc)).one()
        cr = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == rcpt_slip.slip_seq, AcSlipRow.cr_amt > 0)).one()
        recv = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == bill_slip.slip_seq, AcSlipRow.dr_amt > 0)).one()
        assert (cr.clear_slip_seq, cr.clear_serl) == (recv.slip_seq, recv.serl)  # 세금계산서의 외상매출금 행을 반제한다
        assert cr.pjt_seq is not None  # 채권 행에도 원가항목(프로젝트)이 붙는다
    doc = open_receipt(admin, rc)
    assert doc["head"]["slip_no"]
    r = admin.post(f"{RCPT}/save", json={"head": doc["head"] | {"note": "x"}, "sheets": {}})
    assert r.status_code == 409 and "전표" in r.json()["message"]
    assert admin.post(f"{RCPT}/delete", json={"key": {"rcpt_seq": rc}}).status_code == 409
    assert admin.post(f"{RCPT}/actions/slip_cancel", json={"key": {"rcpt_seq": rc}}).status_code == 409  # 승인된 전표는 승인취소가 먼저
    with db() as s:
        ac.cancel_slip_approval(s, rcpt_slip.slip_seq, user_seq=None)
        s.commit()
    ok(admin.post(f"{RCPT}/actions/slip_cancel", json={"key": {"rcpt_seq": rc}}))
    assert slip_journal(db, "SLRECEIPT", rc) == [] and open_receipt(admin, rc)["head"]["slip_no"] is None
    ok(admin.post(f"{RCPT}/delete", json={"key": {"rcpt_seq": rc}}))  # 이제 지울 수 있고 누계입금액이 되돌아온다
    assert bill_state(db, bill).received_amt == 0 and open_receipt(admin, rc)["head"] is None


# 7.9 입금 하나에 입금 수단 둘 · 세금계산서 둘: 수단과 세금계산서를 차례로 맞대어 반제한다(합계가 서로 맞아야 한다)
def test_two_bills_two_kinds_slip_split(admin, db, pjt):
    inv1 = shipped_invoice(admin, db, pjt, units=[0])
    inv2 = shipped_invoice(admin, db, pjt, units=[1])
    b1, b2 = (new_bill(admin, db, i)["head"]["bill_seq"] for i in (inv1, inv2))
    for b in (b1, b2):
        window_save(admin, "SLTAXBILL", b)
    emp, dept = emp_dept(db)
    init = receipt_init(admin, [b1])
    second = ok(admin.post(f"{RCPT}/actions/bill_query", json={"cond": {}, "head": init["head"] | {"emp_seq": emp, "dept_seq": dept},
                                                              "sheets": {}}))["rows"]["bills"]
    bills = [r for r in init["sheets"]["bills"]] + [r for r in second if r["bill_seq"] == b2]
    assert [r["bill_seq"] for r in bills] == [b1, b2] and [r["this_amt"] for r in bills] == ["550000", "550000"]
    pays = [{"_state": "A", "rcpt_kind_cd": code("3005", "보통예금"), "amt": "800000"},
            {"_state": "A", "rcpt_kind_cd": code("3005", "현금"), "amt": "300000"}]
    r = admin.post(f"{RCPT}/save", json={"head": init["head"] | {"emp_seq": emp, "dept_seq": dept}, "sheets": {"rows": pays, "bills": bills}})
    rc = ok(r)["key"]["rcpt_seq"]
    h = open_receipt(admin, rc)["head"]
    assert (h["rcpt_amt"], h["bill_amt"], h["krw_rcpt_amt"]) == ("1100000", "1100000", 1100000)
    assert [bill_state(db, b).received_amt for b in (b1, b2)] == [550000, 550000]
    window_save(admin, "SLRECEIPT", rc)
    j = slip_journal(db, "SLRECEIPT", rc)
    assert sorted(x[:3] for x in j) == sorted([("10300", 800000, 0), ("10100", 300000, 0), ("10800", 0, 550000), ("10800", 0, 250000), ("10800", 0, 300000)])
    with db() as s:
        slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "SLRECEIPT", AcSlip.origin_seq == rc)).one()
        cleared: dict[int, int] = {}
        for x in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq, AcSlipRow.cr_amt > 0)):
            cleared[x.clear_slip_seq] = cleared.get(x.clear_slip_seq, 0) + x.cr_amt
        assert sorted(cleared.values()) == [550000, 550000]  # 세금계산서 전표마다 정확히 그 금액만 반제한다


# 계좌번호는 화면에 뒤 네 자리만 보이고, 가린 채로 다시 저장해도 저장된 값은 그대로다
def test_account_no_masked(admin, db, bill):
    pays = [{"_state": "A", "rcpt_kind_cd": code("3005", "보통예금"), "amt": "550000", "account_no": "110-234-567890", "bank_branch": "가나은행 본점"}]
    doc = new_receipt(admin, db, bill, rows=pays)
    row = doc["sheets"]["rows"]["rows"][0]
    assert row["account_no"].endswith("7890") and "110" not in row["account_no"] and row["bank_branch"] == "가나은행 본점"
    r = admin.post(f"{RCPT}/save", json={"head": doc["head"], "sheets": {"rows": [row | {"_state": "U", "remark": "비고"}]}})
    ok(r)
    with db() as s:
        assert s.scalars(select(SlPjtReceiptRow)).one().account_no == "110-234-567890"


# 마감: 영업매출마감 달은 저장·삭제를 막는다(5.19 업무마감)
def test_closed_month(admin, db, bill):
    doc = new_receipt(admin, db, bill, amt="100000", this_amt="100000")
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.add(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm="202612", biz_kind="SALES", is_closed=True))
        s.commit()
    r = admin.post(f"{RCPT}/save", json={"head": doc["head"], "sheets": {}})
    assert r.status_code == 409 and "영업매출마감" in r.json()["message"]
    assert admin.post(f"{RCPT}/delete", json={"key": {"rcpt_seq": doc["head"]["rcpt_seq"]}}).status_code == 409
    r = new_receipt(admin, db, bill, amt="100000", this_amt="100000", status=409)
    assert "영업매출마감" in r.json()["message"]


# 8.3 권한: 읽고쓰기 권한이 없으면 403, 프로젝트 권한이 없으면 배분 행이 보이지 않고 저장은 403
def test_permissions(admin, db, bill, make_user, login_as):
    doc = new_receipt(admin, db, bill, amt="100000", this_amt="100000")
    make_user("rcptnoauth", ["구매/수입"])
    assert login_as("rcptnoauth").post(f"{RCPT}/save", json={"head": doc["head"], "sheets": {}}).status_code == 403
    make_user("rcptnoproj", ["영업/수출"])
    c = login_as("rcptnoproj")
    assert c.post(f"{RCPT}/query", json={"cond": {}, "key": {"rcpt_seq": doc["head"]["rcpt_seq"]}}).status_code == 403  # 머리(총액)도 막는다
    emp, dept = emp_dept(db)
    init = receipt_init(admin, [bill])
    pays = [{"_state": "A", "rcpt_kind_cd": code("3005", "보통예금"), "amt": "450000"}]
    r = c.post(f"{RCPT}/save", json={"head": init["head"] | {"emp_seq": emp, "dept_seq": dept}, "sheets": {"rows": pays, "bills": init["sheets"]["bills"]}})
    assert r.status_code == 403



# 머리의 수금처를 고쳐 이미 배분한 세금계산서와 어긋나게 할 수 없다
def test_head_edit_must_match_allocations(admin, db, bill):
    doc = new_receipt(admin, db, bill, amt="100000", this_amt="100000")
    with db() as s:
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(3)).first().cust_seq
    r = admin.post(f"{RCPT}/save", json={"head": doc["head"] | {"payer_cust_seq": other}, "sheets": {}})
    assert r.status_code == 422 and "수금처" in r.json()["errors"][0]["message"]
    assert bill_state(db, bill).received_amt == 100000


# 검토 지적 3: 프로젝트 권한이 없으면 문서 키만으로 입금을 지우거나 머리를 고치거나 전표 처리를 할 수 없다
def test_doc_actions_need_project_access(admin, db, bill, make_user, login_as):
    doc = new_receipt(admin, db, bill, amt="100000", this_amt="100000")
    rcpt = doc["head"]["rcpt_seq"]
    make_user("rcptnoproj2", ["영업/수출"])
    c = login_as("rcptnoproj2")
    assert c.post(f"{RCPT}/delete", json={"key": {"rcpt_seq": rcpt}}).status_code == 403
    assert c.post(f"{RCPT}/save", json={"head": doc["head"] | {"note": "침입"}, "sheets": {}}).status_code == 403
    row = doc["sheets"]["bills"]["rows"][0]
    assert c.post(f"{RCPT}/save", json={"head": doc["head"], "sheets": {"bills": [row | {"_state": "D"}]}}).status_code == 403
    for a in ("slip", "slip_cancel"):
        assert c.post(f"{RCPT}/actions/{a}", json={"key": {"rcpt_seq": rcpt}}).status_code == 403, a
    with db() as s:
        assert s.get(SlPjtReceipt, rcpt) is not None
    assert len(open_receipt(admin, rcpt)["sheets"]["bills"]["rows"]) == 1
