"""Lot재고조회 (ERP 04 5.6.3절): 현재고가 있는 Lot, 보류 Lot은 ☐보류 Lot 포함을 켜야 나온다."""

from datetime import date
from decimal import Decimal

from erp.modules.lg.models import LgLot
from tests.lg.ledgerhelp import make_stock
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/lg/FrmWLGLotStock"
D = date(2026, 12, 3)


def rows_of(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_def_columns(admin):  # 5.6.3 시트 열과 조회조건
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "품명", "품번", "규격", "LotNo", "용해번호", "자재성적서번호", "제조사", "공급처", "입고일", "유효일", "창고", "프로젝트번호", "호기품명", "현재고", "보류"]
    assert [f["label"] for f in d["cond"]] == ["창고", "품명", "LotNo", "용해번호", "프로젝트", "보류 Lot 포함"]


def test_only_lots_with_stock_and_hold_filter(admin, db):  # 5.6.3 현재고가 있는 Lot만, 보류 Lot은 포함 조건이 있어야
    item, w1, w2, lots = make_stock(db, "T-LT-1", [
        ("구매입고", 10, D, {"lot": 0}), ("구매입고", 4, D, {"lot": 1, "wh": 2}), ("구매입고", 3, D, {"lot": 2}),
        ("프로젝트출고", 3, D, {"lot": 2})], lot=True, lot_nos=("A", "B", "C"))
    with db() as s:
        s.get(LgLot, lots[1]).is_hold = True
        s.get(LgLot, lots[0]).valid_date = date(2027, 6, 30)
        s.commit()
    r = rows_of(admin, item_name="T-LT-1")
    assert [(x["lot_no"], Decimal(x["stock_qty"]), x["wh_seq"]) for x in r] == [("T-LT-1-A", 10, w1)]  # C는 재고가 0, B는 보류
    assert r[0]["heat_no"] == "H-T-LT-1-A" and r[0]["valid_date"] == "2027-06-30" and r[0]["item_no"] == "T-LT-1" and r[0]["is_hold"] is False
    r = rows_of(admin, item_name="T-LT-1", incl_hold=True)
    assert [(x["lot_no"], x["is_hold"], x["wh_seq"]) for x in r] == [("T-LT-1-A", False, w1), ("T-LT-1-B", True, w2)]
    assert [x["lot_no"] for x in rows_of(admin, item_name="T-LT-1", incl_hold=True, wh_seq=w2)] == ["T-LT-1-B"]  # 창고
    assert [x["lot_no"] for x in rows_of(admin, item_name="T-LT-1", heat_no="H-T-LT-1-A")] == ["T-LT-1-A"]  # 용해번호
    assert [x["lot_no"] for x in rows_of(admin, item_name="T-LT-1", lot_no="-A")] == ["T-LT-1-A"]  # LotNo


def test_project_and_permission(admin, db, make_user, login_as):  # 프로젝트 조건, 02 8.3 권한 없는 프로젝트의 Lot 재고는 뺀다
    pjt = make_confirmed_project(admin, db, units=1)
    make_stock(db, "T-LT-2", [("구매입고", 5, D, {"lot": 0}), ("구매입고", 6, D, {"lot": 0, "pjt_seq": pjt.pjt_seq, "unit_seq": pjt.unit_seqs[0]})],
               lot=True, lot_nos=("A",))
    r = rows_of(admin, item_name="T-LT-2")
    assert len(r) == 2 and {x["pjt_no"] for x in r} == {None, pjt.pjt_no}
    r = rows_of(admin, item_name="T-LT-2", pjt_seq=pjt.pjt_seq)
    assert len(r) == 1 and Decimal(r[0]["stock_qty"]) == 6 and r[0]["unit_name"]
    make_user("lg_lot_user", ["구매/수입"])
    assert [x["pjt_no"] for x in rows_of(login_as("lg_lot_user"), item_name="T-LT-2")] == [None]
