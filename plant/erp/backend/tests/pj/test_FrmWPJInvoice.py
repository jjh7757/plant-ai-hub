"""프로젝트거래명세서 (ERP 02 S47, 4.4·7.9·7.10절, 9절 IF-PMS-09)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.integration.outbox import dispatch_due

from erp.modules.ac import services as ac
from erp.modules.ac.models import AcBizClose
from erp.modules.da.models import DaBizUnit
from erp.modules.lg.models import LgClose, LgStockLedger
from erp.modules.pj.models import PjClose, PjDelivItem, PjUnit, SlPjtInvoice, SlPjtInvoiceRow
from erp.modules.qc.models import QcNcr

from .matkit import emp_dept, outbox, pjt_wh
from .projectkit import make_confirmed_project, ok, setup_pms
from .salekit import (
    DELIV, INV, deliv_query, enable_slip_type, invoice_init, make_issue_project, new_invoice, open_invoice, ship, slip_journal,
    window_save,
)


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)  # 납품기준·매출과연계 → 매출시점 세금계산서매출


@pytest.fixture()
def pjt_issue(admin, db):
    return make_issue_project(admin, db, units=2)  # 납품기준·계약기준 → 매출시점 출고매출


def save_raw(c, head: dict, items: list[dict], status: int = 200):
    r = c.post(f"{INV}/save", json={"head": head, "sheets": {"items": items}})
    return r.json() if status == 200 and r.status_code == 200 else r


def ledger_of(db, inv_seq: int) -> list[LgStockLedger]:
    with db() as s:
        rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "SLINV", LgStockLedger.src_seq == inv_seq)
                              .order_by(LgStockLedger.src_serl)))
        s.expunge_all()
        return rows


def unit_of(db, unit_seq: int) -> PjUnit:
    with db() as s:
        u = s.get(PjUnit, unit_seq)
        s.expunge(u)
        return u


def deliv_of(db, pjt_seq: int, serl: int) -> PjDelivItem:
    with db() as s:
        d = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == pjt_seq, PjDelivItem.serl == serl)).one()
        s.expunge(d)
        return d


def test_def_and_menu(admin):
    d = admin.get(f"{INV}/def").json()["def"]
    assert d["name"] == "프로젝트거래명세서" and d["kind"] == "입력"
    assert [a["id"] for a in d["actions"]] == ["ship", "slip", "slip_cancel"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJTaxBillSales", "FrmWACCustBal", "FrmWLGStock"]
    names = {c["name"] for c in d["sheets"][0]["columns"]}
    assert {"pjt_seq", "unit_seq", "item_seq", "price", "qty", "vat_incl_yn", "amt", "vat_amt", "total_amt", "wh_seq", "base_unit_seq"} <= names
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") in ("FrmWPJInvoice", "FrmWPJDelivPlanList")]
    assert len(nodes) >= 2 and all(n.get("implemented", True) for n in nodes)


# 저장: 번호는 거래명세서일 + 4자리, 금액은 수량 × 단가·부가세 10%·원화(7.2절), 매출시점은 프로젝트유형에서, 여신초과는 늘 0(규칙 7)
def test_save_amounts_number_and_head(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)
    h = doc["head"]
    assert h["inv_no"].startswith("20261210") and len(h["inv_no"]) == 12 and h["is_shipped"] is False
    assert (h["sales_amt"], h["vat_amt"], h["total_amt"]) == ("1000000", "100000", "1100000")
    assert (h["krw_sales_amt"], h["krw_vat_amt"], h["krw_total_amt"]) == (1000000, 100000, 1100000)
    assert h["sales_point_cd_nm"] == "세금계산서매출" and h["over_credit_yn"] is False and h["local_cd_nm"] == "국내"
    assert h["ar_account_cd"] == "10800" and h["vat_account_cd"] == "25500" and h["cust_cd"]
    rows = doc["sheets"]["items"]["rows"]
    assert [r["serl"] for r in rows] == [1, 2] and rows[0]["qty"] == "1" and rows[0]["base_unit_seq"] == rows[0]["sale_unit_seq"]
    assert rows[0]["from_kind"] == "PJDELV" and rows[0]["unit_seq"] == pjt.unit_seqs[0] and rows[0]["total_amt"] == "550000"
    # 낙관적 잠금: 낡은 시각을 일부러 주면 409
    stale = dict(h) | {"updated_at": "2020-01-01T00:00:00", "note": "x"}
    assert admin.post(f"{INV}/save", json={"head": stale, "sheets": {}}).status_code == 409
    # 같은 머리를 다시 읽어 고치면 저장된다
    assert admin.post(f"{INV}/save", json={"head": dict(h) | {"note": "메모"}, "sheets": {}}).status_code == 200
    # 부가세포함: 단가가 부가세를 포함한 값이다 [자체]
    row = rows[0] | {"_state": "U", "vat_incl_yn": True}
    assert admin.post(f"{INV}/save", json={"head": open_invoice(admin, h["inv_seq"])["head"], "sheets": {"items": [row]}}).status_code == 200
    r = open_invoice(admin, h["inv_seq"])["sheets"]["items"]["rows"][0]
    assert (r["amt"], r["vat_amt"], r["total_amt"]) == ("454546", "45454", "500000")  # 500000 × 10/110 = 45454.5 → 절사


# 규칙 1 확정된 프로젝트만 / 7.10 호기는 그 프로젝트의 것 / 행은 납품예정 Jump의 원천만
def test_rule1_confirmed_project_and_origin(admin, db, pjt):
    from .projectkit import create_project

    draft = create_project(admin, db, units=1)  # 작성 상태(확정 전)
    emp, dept = emp_dept(db)
    wh = pjt_wh(db, pjt.pjt_seq)
    h = invoice_init(admin, deliv_query(admin, pjt.pjt_seq))["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept}
    item = {"_state": "A", "from_kind": "PJDELV", "from_seq": draft.pjt_seq, "from_serl": draft.deliv_serls[0], "qty": "1", "wh_seq": wh}
    r = save_raw(admin, h, [item], status=422)
    assert r.status_code == 409 and "확정" in r.json()["message"]
    r = save_raw(admin, h, [{"_state": "A", "qty": "1", "wh_seq": wh, "item_seq": pjt.item_seq}], status=422)
    assert r.json()["errors"][0]["field"] == "from_kind"  # 납품예정내역조회에서 넘어온 행만


# 규칙 2 [출고/취소] 출고 = 04 수불 기록(판매출고, 원천 SLINV, 재고 반영일 = 거래명세서일). 호기 품목은 재고관리를 하지 않아 원장에만 남는다. 취소는 수불 취소
def test_rule2_ship_records_ledger_and_cancel_removes(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)
    inv = doc["head"]["inv_seq"]
    ship(admin, inv)
    led = ledger_of(db, inv)
    assert len(led) == 2 and {x.src_serl for x in led} == {1, 2} and all(x.io_dir == -1 for x in led)
    assert all(code_name(x.io_kind) == "판매출고" and x.io_date.isoformat() == "2026-12-10" and x.pjt_seq == pjt.pjt_seq for x in led)
    assert {x.unit_seq for x in led} == set(pjt.unit_seqs) and all(Decimal(x.qty) == 1 and not x.is_stocked for x in led)
    assert open_invoice(admin, inv)["head"]["is_shipped"] is True
    ship(admin, inv)  # 한 번 더 누르면 취소
    assert ledger_of(db, inv) == [] and open_invoice(admin, inv)["head"]["is_shipped"] is False


# 규칙 3 출고하면 호기를 납품으로, 취소하면 미납품으로. 납품품목 기납품수량·진행상태. IF-PMS-09(출고 / 출고취소) 키와 본문
def test_rule3_unit_delivered_and_if_pms_09(admin, db, pjt):
    calls = setup_pms(db)
    doc = new_invoice(admin, db, pjt, units=[0])
    inv, no = doc["head"]["inv_seq"], doc["head"]["inv_no"]
    ship(admin, inv)
    u = unit_of(db, pjt.unit_seqs[0])
    assert u.is_delivered and u.deliv_date.isoformat() == "2026-12-10" and (u.inv_seq, u.inv_serl) == (inv, 1)
    assert not unit_of(db, pjt.unit_seqs[1]).is_delivered
    d = deliv_of(db, pjt.pjt_seq, pjt.deliv_serls[0])
    assert d.deliv_qty == 1 and code_name(d.progress_cd) == "완료"
    ob = outbox(db, "IF-PMS-09")
    assert [(o[0], o[1]) for o in ob] == [("대기", f"{no}-1-1")]
    body = ob[0][2]
    assert body == {"inv_no": no, "inv_serl": 1, "seq_no": 1, "ship_kind": "출고", "erp_pjt_no": pjt.pjt_no,
                    "erp_unit_no": f"{pjt.pjt_no}-01", "item_no": pjt.pjt_no, "item_name": pjt.pjt_name, "deliv_date": "2026-12-10",
                    "qty": "1", "sec_grade": 2, "data_origin": 1}
    ship(admin, inv)  # 취소
    u = unit_of(db, pjt.unit_seqs[0])
    assert not u.is_delivered and u.deliv_date is None and u.inv_seq is None
    d = deliv_of(db, pjt.pjt_seq, pjt.deliv_serls[0])
    assert d.deliv_qty == 0 and code_name(d.progress_cd) == "미진행"
    ob = outbox(db, "IF-PMS-09")
    assert [(o[1], o[2]["ship_kind"], o[2]["seq_no"]) for o in ob] == [(f"{no}-1-1", "출고", 1), (f"{no}-1-2", "출고취소", 2)]
    dispatch_due()
    got = [c for c in calls if c[0] == "/if/v1/pms/deliveries"]  # 프로젝트 확정의 IF-PMS-02도 같은 대기열에서 나간다
    assert [c[1]["ship_kind"] for c in got] == ["출고", "출고취소"] and [c[1]["seq_no"] for c in got] == [1, 2]


# 규칙 5 세금계산서가 걸린 거래명세서는 출고취소·수정·삭제할 수 없다. 출고한 거래명세서는 먼저 출고취소해야 고친다
def test_rule5_locked_by_bill_and_shipped(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)
    inv = doc["head"]["inv_seq"]
    ship(admin, inv)
    h = open_invoice(admin, inv)["head"]
    r = admin.post(f"{INV}/save", json={"head": dict(h) | {"note": "x"}, "sheets": {}})
    assert r.status_code == 409 and "출고" in r.json()["message"]
    assert admin.post(f"{INV}/delete", json={"key": {"inv_seq": inv}}).status_code == 409
    with db() as s:  # 세금계산서가 걸렸다고 본다
        s.get(SlPjtInvoiceRow, (inv, 1)).billed_qty = Decimal(1)
        s.commit()
    r = ship(admin, inv, status=409)
    assert r.status_code == 409 and "세금계산서" in r.json()["message"]
    with db() as s:
        s.get(SlPjtInvoiceRow, (inv, 1)).billed_qty = Decimal(0)
        s.commit()
    ship(admin, inv)  # 취소
    assert admin.post(f"{INV}/save", json={"head": open_invoice(admin, inv)["head"] | {"note": "고침"}, "sheets": {}}).status_code == 200
    assert admin.post(f"{INV}/delete", json={"key": {"inv_seq": inv}}).status_code == 200
    assert open_invoice(admin, inv)["head"] is None


# 규칙 5 거래명세서일의 달이 마감됐으면 출고·취소를 막는다: 영업매출마감(05), 수불마감(04), 프로젝트마감(02)
def test_rule5_closed_months(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)
    inv = doc["head"]["inv_seq"]
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s.add(AcBizClose(acc_unit_seq=bu.acc_unit_seq, yyyymm="202612", biz_kind="SALES", is_closed=True))
        s.commit()
        biz, acc = bu.biz_unit_seq, bu.acc_unit_seq
    r = ship(admin, inv, status=409)
    assert "영업매출마감" in r.json()["message"]
    assert admin.post(f"{INV}/save", json={"head": open_invoice(admin, inv)["head"], "sheets": {}}).status_code == 409
    with db() as s:
        s.get(AcBizClose, (acc, "202612", "SALES")).is_closed = False
        s.add(LgClose(biz_unit_seq=biz, close_ym="202612", close_kind=code("6040", "제상품", session=s), is_closed=True))
        s.add(LgClose(biz_unit_seq=biz, close_ym="202612", close_kind=code("6040", "자재", session=s), is_closed=True))
        s.commit()
    assert ship(admin, inv, status=409).status_code == 409  # 수불마감(04 record_ledger)
    with db() as s:
        for c in s.scalars(select(LgClose)):
            c.is_closed = False
        s.add(PjClose(biz_unit_seq=biz, close_ym="202612", is_closed=True, is_mh_closed=False))
        s.commit()
    r = ship(admin, inv, status=409)
    assert "프로젝트마감" in r.json()["message"]
    with db() as s:
        for c in s.scalars(select(PjClose)):
            c.is_closed = False
        s.commit()
    ship(admin, inv)


# 규칙 4·6 출고매출: [매출전표처리] = 전표입력(자동전표) 창(차) 선수금 / 대) 제품매출, 원가항목 호기). 전표가 있으면 출고취소를 막고 [전표취소] 뒤에 취소한다
def test_rule4_6_sales_slip_and_cancel(admin, db, pjt_issue):
    enable_slip_type(db)  # 출고매출은 2차 유형이라 사용 중지로 시작한다
    doc = new_invoice(admin, db, pjt_issue)
    inv = doc["head"]["inv_seq"]
    assert doc["head"]["sales_point_cd_nm"] == "출고매출"
    r = admin.post(f"{INV}/actions/slip", json={"key": {"inv_seq": inv}})
    assert r.status_code == 409 and "출고" in r.json()["message"]  # 출고 전에는 안 된다
    ship(admin, inv)
    r = ok(admin.post(f"{INV}/actions/slip", json={"key": {"inv_seq": inv}}))
    assert r["open"] == {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": "SLINV", "origin_seq": inv}}
    window_save(admin, "SLINV", inv)
    j = slip_journal(db, "SLINV", inv)
    assert sorted(x[:3] for x in j) == sorted([("25900", 500000, 0), ("25900", 500000, 0), ("40100", 0, 500000), ("40100", 0, 500000)])
    h = open_invoice(admin, inv)["head"]
    assert h["slip_no"]  # on_posted가 거래명세서에 전표번호를 남긴다
    assert admin.post(f"{INV}/actions/slip", json={"key": {"inv_seq": inv}}).status_code == 409  # 이미 전표가 있다
    r = ship(admin, inv, status=409)
    assert "전표취소" in r.json()["message"]
    r = admin.post(f"{INV}/actions/slip_cancel", json={"key": {"inv_seq": inv}})
    assert r.status_code == 409 and "승인" in r.json()["message"]  # 승인된 전표는 승인취소가 먼저(05)
    with db() as s:
        from erp.modules.ac.models import AcSlip

        slip = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "SLINV", AcSlip.origin_seq == inv)).one()
        ac.cancel_slip_approval(s, slip.slip_seq, user_seq=None)
        s.commit()
    ok(admin.post(f"{INV}/actions/slip_cancel", json={"key": {"inv_seq": inv}}))
    assert slip_journal(db, "SLINV", inv) == [] and open_invoice(admin, inv)["head"]["slip_no"] is None
    ship(admin, inv)  # 이제 출고취소할 수 있다
    assert open_invoice(admin, inv)["head"]["is_shipped"] is False


def test_rule4_sales_slip_not_for_bill_point(admin, db, pjt):  # 세금계산서매출 시점은 매출을 세금계산서(매출)에서 잡는다
    doc = new_invoice(admin, db, pjt)
    ship(admin, doc["head"]["inv_seq"])
    r = admin.post(f"{INV}/actions/slip", json={"key": {"inv_seq": doc["head"]["inv_seq"]}})
    assert r.status_code == 409 and "세금계산서" in r.json()["message"]


# 규칙 7 [여신조회]는 05 거래처별채권채무잔액조회를 이 거래처로 여는 Jump(cond)다
def test_rule7_credit_jump(admin, db, pjt):
    doc = new_invoice(admin, db, pjt)
    r = ok(admin.post(f"{INV}/jump/credit", json={"rows": [doc["head"]]}))
    assert r["cond"] == {"cust_seq": doc["head"]["cust_seq"]} and r["program_id"] == "FrmWACCustBal"
    r = ok(admin.post(f"{INV}/jump/to_stock", json={"rows": doc["sheets"]["items"]["rows"][:1]}))
    assert r["cond"]["pjt_seq"] == pjt.pjt_seq and r["cond"]["wh_seq"]


# 규칙 8 저장·출고 때 행의 호기마다 04 미결 부적합을 묻고, 있으면 경고만 한다(막지 않는다)
def test_rule8_open_ncr_warns_but_does_not_block(admin, db, pjt):
    with db() as s:
        s.add(QcNcr(ncr_no="TNCR-90001", issue_date=None, unit_seq=pjt.unit_seqs[0], status=code("6036", "발행", session=s)))
        s.add(QcNcr(ncr_no="TNCR-90002", issue_date=None, unit_seq=pjt.unit_seqs[1], status=code("6036", "종결", session=s)))  # 종결은 미결이 아니다
        s.commit()
    emp, dept = emp_dept(db)
    init = invoice_init(admin, deliv_query(admin, pjt.pjt_seq))
    items = [dict(r) | {"wh_seq": pjt_wh(db, pjt.pjt_seq)} for r in init["sheets"]["items"]]
    r = admin.post(f"{INV}/save", json={"head": init["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept}, "sheets": {"items": items}})
    assert r.status_code == 200 and "TNCR-90001" in r.json()["message"] and "TNCR-90002" not in r.json()["message"]
    assert "그래도 저장했습니다" in r.json()["message"]
    inv = r.json()["key"]["inv_seq"]
    s2 = ship(admin, inv)
    assert "TNCR-90001" in s2["message"] and open_invoice(admin, inv)["head"]["is_shipped"] is True  # 출고도 막지 않는다


# 7.10 거래명세서 출고는 납품품목의 잔량을 넘을 수 없다(다른 거래명세서가 쥔 수량 포함)
def test_7_10_remain_limit(admin, db, pjt):
    emp, dept = emp_dept(db)
    wh = pjt_wh(db, pjt.pjt_seq)
    rows = deliv_query(admin, pjt.pjt_seq)[:1]
    init = invoice_init(admin, rows)
    head = init["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept}
    item = dict(init["sheets"]["items"][0]) | {"wh_seq": wh}
    r = save_raw(admin, head, [item | {"qty": "2"}], status=422)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "qty" and "잔량" in r.json()["errors"][0]["message"]
    save_raw(admin, head, [item])  # 첫 거래명세서가 잔량 1을 쥔다(아직 출고 전)
    r = admin.post(f"{DELIV}/jump/to_invoice", json={"rows": rows})
    assert r.status_code == 409 and "넘길 수 있는" in r.json()["message"]
    r = save_raw(admin, head, [item], status=422)  # 직접 저장해도 같다
    assert r.status_code == 422 and "잔량" in r.json()["errors"][0]["message"]


# 같은 납품품목을 두 행에 나눠 담아도 합이 잔량을 넘으면 막는다
def test_7_10_split_rows_sum(admin, db, pjt):
    emp, dept = emp_dept(db)
    init = invoice_init(admin, deliv_query(admin, pjt.pjt_seq)[:1])
    head = init["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept}
    item = dict(init["sheets"]["items"][0]) | {"wh_seq": pjt_wh(db, pjt.pjt_seq), "qty": "0.6"}
    r = save_raw(admin, head, [item, dict(item)], status=422)
    assert r.status_code == 422 and "합" in r.json()["errors"][0]["message"]


# 규칙: 같은 매출처·통화끼리만, 내외구분이 다른 것은 함께 못 고른다(S46 Jump와 저장 모두)
def test_same_customer_currency_domestic(admin, db, pjt):
    from erp.modules.da.models import DaCust

    with db() as s:
        other_cust = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(1)).first().cust_seq
        foreign = code("1103", "해외", session=s)
    p2 = make_confirmed_project(admin, db, units=1, cust_seq=other_cust)
    rows = deliv_query(admin, pjt.pjt_seq) + deliv_query(admin, p2.pjt_seq)
    r = admin.post(f"{DELIV}/jump/to_invoice", json={"rows": rows})
    assert r.status_code == 409 and "매출처" in r.json()["message"]
    p3 = make_confirmed_project(admin, db, units=1)
    with db() as s:  # 1차 프로젝트입력은 내수만 받으므로 해외로 바꾼 프로젝트는 표를 직접 고친다
        from erp.modules.pj.models import PjProject

        s.scalars(select(PjProject).where(PjProject.pjt_seq == p3.pjt_seq, PjProject.is_current == True)).one().dom_exp_cd = foreign  # noqa: E712
        s.commit()
    r = admin.post(f"{DELIV}/jump/to_invoice", json={"rows": deliv_query(admin, pjt.pjt_seq) + deliv_query(admin, p3.pjt_seq)})
    assert r.status_code == 409 and "내외구분" in r.json()["message"]
    # 저장도 거래처가 프로젝트 매출처와 다르면 막는다
    emp, dept = emp_dept(db)
    init = invoice_init(admin, deliv_query(admin, pjt.pjt_seq)[:1])
    items = [dict(init["sheets"]["items"][0]) | {"wh_seq": pjt_wh(db, pjt.pjt_seq)}]
    r = save_raw(admin, init["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept, "cust_seq": other_cust}, items, status=422)
    assert r.status_code == 422 and "매출처" in r.json()["errors"][0]["message"]
    r = save_raw(admin, init["head"] | {"inv_date": "2026-12-10", "emp_seq": emp, "dept_seq": dept, "curr_cd": "USD", "exch_rate": "1300"}, items, status=422)
    assert r.status_code == 422 and "통화" in r.json()["errors"][0]["message"]


# 시연 유형 중 납품기준이 아니거나 매출대상외인 납품품목은 S46에 나오지 않는다
def test_only_delivery_basis_projects(admin, db, pjt):
    with db() as s:
        d = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == pjt.pjt_seq, PjDelivItem.serl == pjt.deliv_serls[1])).one()
        d.non_sales_yn = True
        s.commit()
    assert [r["serl"] for r in deliv_query(admin, pjt.pjt_seq)] == [pjt.deliv_serls[0]]  # 매출대상외는 빠진다
    with db() as s:
        from erp.modules.pj.models import PjProject

        s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one().sales_basis_cd = code(  # noqa: E712
            "7001", "예산투입진행률", session=s)
        s.commit()
    assert deliv_query(admin, pjt.pjt_seq) == []  # 납품기준이 아니면 빠진다
    r = admin.post(f"{DELIV}/jump/to_invoice", json={"rows": [{"pjt_seq": pjt.pjt_seq, "serl": pjt.deliv_serls[0]}]})
    assert r.status_code == 409


# 8.3 권한: 읽고쓰기 권한이 없으면 403, 프로젝트 권한이 없으면 403
def test_permissions(admin, db, pjt, make_user, login_as):
    doc = new_invoice(admin, db, pjt)
    make_user("invnoauth", ["구매/수입"])  # [PJT영업] 권한이 없는 그룹
    c = login_as("invnoauth")
    assert c.post(f"{INV}/save", json={"head": doc["head"], "sheets": {}}).status_code == 403
    make_user("invsales", ["영업/수출"])  # 화면 권한은 있으나 프로젝트 권한이 없다
    c = login_as("invsales")
    assert c.post(f"{INV}/query", json={"cond": {}, "key": {"inv_seq": doc["head"]["inv_seq"]}}).status_code == 403  # 머리(총액)도 막는다
    r = c.post(f"{DELIV}/jump/to_invoice", json={"rows": deliv_query(admin, pjt.pjt_seq)[:1]})
    assert r.status_code == 403
    assert c.post(f"{INV}/actions/ship", json={"key": {"inv_seq": doc["head"]["inv_seq"]}}).status_code == 403


# 삭제: 출고 전 거래명세서는 지울 수 있고 납품품목은 다시 넘길 수 있다
def test_delete_unshipped_frees_deliv(admin, db, pjt):
    doc = new_invoice(admin, db, pjt, units=[0])
    assert len(deliv_query(admin, pjt.pjt_seq)) == 2  # 출고 전이라 납품품목 기납품수량은 그대로
    ok(admin.post(f"{INV}/delete", json={"key": {"inv_seq": doc["head"]["inv_seq"]}}))
    with db() as s:
        assert s.get(SlPjtInvoice, doc["head"]["inv_seq"]) is None
    assert len(invoice_init(admin, deliv_query(admin, pjt.pjt_seq))["sheets"]["items"]) == 2



# 9절 자동전표: 02 몫의 원천 세 개(SLINV·SLTAXBILL·SLRECEIPT)가 build_request·on_posted와 함께 등록돼 있다. 2차 원천(PJCOST·SLPROGSAL)은 등록하지 않는다
def test_slip_origins_registered(app):  # 앱을 띄워야 codehelps 폴더가 불러와진다
    for kind in ("SLINV", "SLTAXBILL", "SLRECEIPT"):
        h = ac.SLIP_ORIGINS[kind]
        assert h.build_request is not None and h.on_posted is not None and h.on_deleted is None  # "전표에서 삭제불가" 유형이라 on_deleted는 없다
    assert "PJCOST" not in ac.SLIP_ORIGINS and "SLPROGSAL" not in ac.SLIP_ORIGINS


# 머리를 고쳐 이미 저장한 행과 어긋나게 할 수 없다(거래처·통화·Local구분은 행의 프로젝트와 같아야 한다). 행이 하나도 없는 거래명세서는 저장하지 않는다
def test_head_edit_must_match_saved_rows(admin, db, pjt):
    from erp.modules.da.models import DaCust

    doc = new_invoice(admin, db, pjt)
    with db() as s:
        other = s.scalars(select(DaCust).order_by(DaCust.cust_cd).offset(1)).first().cust_seq
    r = admin.post(f"{INV}/save", json={"head": doc["head"] | {"cust_seq": other}, "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cust_seq"
    rows = doc["sheets"]["items"]["rows"]
    r = admin.post(f"{INV}/save", json={"head": doc["head"], "sheets": {"items": [x | {"_state": "D"} for x in rows]}})
    assert r.status_code == 422 and "행이 없습니다" in r.json()["errors"][0]["message"]
    assert len(open_invoice(admin, doc["head"]["inv_seq"])["sheets"]["items"]["rows"]) == 2  # 롤백됐다


# 검토 지적 3: 프로젝트 권한이 없으면 문서 키만으로 삭제·머리 저장·전표 액션·세금계산서 넘기기를 할 수 없다
def test_doc_actions_need_project_access(admin, db, pjt, make_user, login_as):
    from erp.modules.pj.models import SlPjtInvoice

    doc = new_invoice(admin, db, pjt)
    inv = doc["head"]["inv_seq"]
    make_user("invnoproj2", ["영업/수출"])
    c = login_as("invnoproj2")
    assert c.post(f"{INV}/delete", json={"key": {"inv_seq": inv}}).status_code == 403
    assert c.post(f"{INV}/save", json={"head": doc["head"] | {"note": "침입"}, "sheets": {}}).status_code == 403
    row = doc["sheets"]["items"]["rows"][0]
    assert c.post(f"{INV}/save", json={"head": doc["head"], "sheets": {"items": [row | {"_state": "D"}]}}).status_code == 403
    for a in ("slip", "slip_cancel", "ship"):
        assert c.post(f"{INV}/actions/{a}", json={"key": {"inv_seq": inv}}).status_code == 403, a
    assert c.post(f"{INV}/jump/to_tax_bill", json={"rows": [{"inv_seq": inv}]}).status_code == 403
    with db() as s:
        o = s.get(SlPjtInvoice, inv)
        assert o is not None and o.note != "침입" and not o.is_shipped
    assert len(open_invoice(admin, inv)["sheets"]["items"]["rows"]) == len(doc["sheets"]["items"]["rows"])


# 검토 지적 11: 판매단가는 0 이상이다
def test_price_must_not_be_negative(admin, db, pjt):
    doc = new_invoice(admin, db, pjt, units=[0])
    row = doc["sheets"]["items"]["rows"][0]
    r = admin.post(f"{INV}/save", json={"head": doc["head"], "sheets": {"items": [row | {"_state": "U", "price": "-5"}]}})
    assert r.status_code == 422 and any(e["field"] == "price" for e in r.json()["errors"]), r.text
    init = invoice_init(admin, [x for x in deliv_query(admin, pjt.pjt_seq) if x["unit_seq"] == pjt.unit_seqs[1]])
    item = dict(init["sheets"]["items"][0]) | {"price": "-1", "wh_seq": row["wh_seq"]}
    from .matkit import emp_dept

    emp, dept = emp_dept(db)
    r = admin.post(f"{INV}/save", json={"head": init["head"] | {"emp_seq": emp, "dept_seq": dept}, "sheets": {"items": [item]}})
    assert r.status_code == 422 and any(e["field"] == "price" for e in r.json()["errors"]), r.text
    assert open_invoice(admin, doc["head"]["inv_seq"])["sheets"]["items"]["rows"][0]["price"] == row["price"]


# 검토 지적 12: IF-PMS-09의 등급·출처는 프로젝트와 품목 중 높은 쪽이다(00 개요 4.6절)
def test_if_pms_09_grade_and_origin_take_higher_of_project_and_item(admin, db, pjt):
    from erp.modules.da.models import DaItem

    setup_pms(db)
    doc = new_invoice(admin, db, pjt, units=[0])
    with db() as s:
        it = s.get(DaItem, pjt.item_seq)
        it.sec_grade, it.data_origin = 4, 3
    ship(admin, doc["head"]["inv_seq"])
    body = outbox(db, "IF-PMS-09")[0][2]
    assert (body["sec_grade"], body["data_origin"]) == (4, 3)
