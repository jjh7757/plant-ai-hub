"""창고별프로젝트재고조회 (ERP 04 5.6.9절): 창고 필수, 프로젝트 재고만, 창고·LotNo 열."""

from datetime import date
from decimal import Decimal

from tests.lg.ledgerhelp import make_stock
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/lg/FrmWLGWhPjtStock"
D = date(2026, 12, 3)


def query(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond})


def rows_of(c, **cond):
    r = query(c, **cond)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_def_columns_and_required_wh(admin):  # 5.6.9 (창고별) 앞 열 + 창고, LotNo / 조회조건 창고*, 프로젝트
    d = admin.get(f"{P}/def").json()["def"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels[:3] == ["프로젝트번호", "프로젝트명", "호기품명"] and labels[-3:] == ["현재고", "창고", "LotNo"] and "금액" not in labels
    assert [(f["name"], f["required"]) for f in d["cond"]] == [("wh_seq", True), ("pjt_seq", False)]
    r = query(admin)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "wh_seq"


def test_by_warehouse_and_lot(admin, db):  # 5.6.9 창고별·Lot별로 나뉜다, 공용재고는 나오지 않는다
    pjt = make_confirmed_project(admin, db, units=1)
    u = pjt.unit_seqs[0]
    item, w1, w2, lots = make_stock(db, "T-WP-1", [
        ("구매입고", 10, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u, "lot": 0}), ("구매입고", 5, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u, "lot": 1}),
        ("프로젝트출고", 2, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u, "lot": 0}),
        ("구매입고", 7, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u, "lot": 0, "wh": 2}), ("구매입고", 50, D, {"lot": 0})],
        lot=True, lot_nos=("A", "B"))
    r = rows_of(admin, wh_seq=w1)
    mine = {(x["lot_no"], x["wh_seq"]): Decimal(x["stock_qty"]) for x in r if x["item_seq"] == item}
    assert mine == {("T-WP-1-A", w1): 8, ("T-WP-1-B", w1): 5}
    a = [x for x in r if x["item_seq"] == item and x["lot_no"] == "T-WP-1-A"][0]
    assert Decimal(a["out_qty"]) == 2 and a["pjt_no"] == pjt.pjt_no and a["wh_nm"]
    other = {x["lot_no"]: Decimal(x["stock_qty"]) for x in rows_of(admin, wh_seq=w2) if x["item_seq"] == item}
    assert other == {"T-WP-1-A": 7}
    assert all(x["pjt_no"] for x in r)  # 프로젝트 재고만(공용 50은 없다)


def test_project_condition_and_permission(admin, db, make_user, login_as):  # 프로젝트 조건. 02 8.3 권한 없는 프로젝트는 뺀다(지정하면 403)
    p1 = make_confirmed_project(admin, db, units=1)
    p2 = make_confirmed_project(admin, db, units=1)
    item, w1, *_ = make_stock(db, "T-WP-2", [("구매입고", 3, D, {"pjt_seq": p1.pjt_seq}), ("구매입고", 4, D, {"pjt_seq": p2.pjt_seq})])
    mine = lambda c, **k: sorted(x["pjt_seq"] for x in rows_of(c, wh_seq=w1, **k) if x["item_seq"] == item)  # noqa: E731
    assert mine(admin) == sorted([p1.pjt_seq, p2.pjt_seq]) and mine(admin, pjt_seq=p2.pjt_seq) == [p2.pjt_seq]
    make_user("lg_whpjt_user", ["구매/수입"])
    c = login_as("lg_whpjt_user")
    assert mine(c) == []
    assert query(c, wh_seq=w1, pjt_seq=p1.pjt_seq).status_code == 403
