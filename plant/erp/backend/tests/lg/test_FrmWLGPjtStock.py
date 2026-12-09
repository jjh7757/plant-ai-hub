"""프로젝트재고조회 (ERP 04 5.6.9절): 프로젝트 필수, 대체입출고는 따로 센다, 금액 열 없음."""

from datetime import date
from decimal import Decimal

from erp.modules.lg import services
from tests.lg.ledgerhelp import ctx, make_stock
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/lg/FrmWLGPjtStock"
D = date(2026, 12, 3)


def query(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond})


def rows_of(c, **cond):
    r = query(c, **cond)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_def_columns_without_amount(admin):  # 5.6.9 시트 열. 금액 열은 두지 않는다
    d = admin.get(f"{P}/def").json()["def"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["프로젝트번호", "프로젝트명", "호기품명", "품명", "품번", "규격", "단위", "입고수량", "출고수량", "대체입고", "대체출고", "현재고"]
    assert not any(c.get("amount") for c in d["sheets"][0]["columns"])
    assert [(f["name"], f["required"]) for f in d["cond"]][0] == ("pjt_seq", True)


def test_project_is_required(admin):  # 5.6.9 프로젝트*
    r = query(admin)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pjt_seq"


def test_in_out_transfer_and_stock(admin, db):  # 5.6.9 입고·출고·대체입고·대체출고·현재고(= 입고 + 대체입고 − 출고 − 대체출고)
    pjt = make_confirmed_project(admin, db, units=2)
    u1, u2 = pjt.unit_seqs
    item, *_ = make_stock(db, "T-PS-1", [
        ("구매입고", 10, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}), ("프로젝트출고", 3, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}),
        ("대체입고", 5, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}), ("대체출고", 2, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}),
        ("구매입고", 4, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u2}), ("구매입고", 99, D, {})])  # 공용재고는 나오지 않는다
    mine = {r["unit_seq"]: r for r in rows_of(admin, pjt_seq=pjt.pjt_seq, item_name="T-PS-1")}
    r = mine[u1]
    assert [Decimal(r[k]) for k in ("in_qty", "out_qty", "tr_in_qty", "tr_out_qty", "stock_qty")] == [10, 3, 5, 2, 10]
    assert r["pjt_no"] == pjt.pjt_no and r["pjt_name"] == pjt.pjt_name and r["unit_name"] and r["item_no"] == "T-PS-1" and r["base_unit_nm"]
    assert [Decimal(mine[u2][k]) for k in ("in_qty", "stock_qty")] == [4, 4]
    assert set(mine) == {u1, u2}
    only = rows_of(admin, pjt_seq=pjt.pjt_seq, unit_seq=u2, item_name="T-PS-1")
    assert [x["unit_seq"] for x in only] == [u2]  # 호기 조건
    total = query(admin, pjt_seq=pjt.pjt_seq, item_name="T-PS-1").json()["sheets"]["list"]["total"]
    assert Decimal(total["stock_qty"]) == 14


def test_unstocked_rows_and_asset_filter(admin, db):  # 재고관리를 하지 않는 행은 세지 않는다, 품목자산분류 조건
    pjt = make_confirmed_project(admin, db, units=1)
    make_stock(db, "T-PS-2", [("구매입고", 3, D, {"pjt_seq": pjt.pjt_seq})])
    with ctx(), db() as s:
        from erp.modules.da.models import DaItem
        from tests.lg.ledgerhelp import new_item, whs

        it = new_item(s, "T-PS-3", stocked=False)
        services.record_ledger(s, src_kind="PUIN", src_seq=8_700_001, src_serl=1, io_kind="구매입고", io_date=D, wh_seq=whs(s)[0].wh_seq,
                               item_seq=it.item_seq, qty=Decimal(4), pjt_seq=pjt.pjt_seq)
        s.commit()
        asset = s.get(DaItem, it.item_seq).asset_seq
    assert [r["item_no"] for r in rows_of(admin, pjt_seq=pjt.pjt_seq)] == ["T-PS-2"]  # T-PS-3은 재고관리를 안 한다
    assert [r["item_no"] for r in rows_of(admin, pjt_seq=pjt.pjt_seq, asset_seq=asset)] == ["T-PS-2"]


def test_no_project_permission_is_forbidden(admin, db, make_user, login_as):  # 02 8.3 권한 없는 프로젝트는 볼 수 없다
    pjt = make_confirmed_project(admin, db, units=1)
    make_stock(db, "T-PS-4", [("구매입고", 3, D, {"pjt_seq": pjt.pjt_seq})])
    make_user("lg_pjt_user", ["구매/수입"])
    c = login_as("lg_pjt_user")
    assert query(c, pjt_seq=pjt.pjt_seq).status_code == 403
    with db() as s:
        from erp.modules.pj.models import PjAuth
        from erp.modules.hr.models import HrEmp

        emp = s.query(HrEmp).filter_by(emp_no="Elg_pjt_user").one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq))
        s.commit()
    assert [r["item_no"] for r in rows_of(c, pjt_seq=pjt.pjt_seq)] == ["T-PS-4"]
