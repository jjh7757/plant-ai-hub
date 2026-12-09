"""재고현황 (ERP 04 5.6.1절): 기준일이 오늘이면 `lg_stock`, 과거면 원장을 합산한다."""

from datetime import date
from decimal import Decimal

from plant_common import clock

from tests.lg.ledgerhelp import make_stock
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/lg/FrmWLGStock"
D = date(2026, 12, 7)


def nums(r, *names):
    return tuple(Decimal(r[n]) for n in names)


def query(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def test_def_and_jump_cond_names(admin):  # 02의 [현재고] Jump가 보내는 조건 이름과 같아야 한다
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "재고현황" and d["kind"] == "조회"
    names = {f["name"] for f in d["cond"] + d["cond_more"]}
    assert {"item_seq", "pjt_seq", "wh_seq", "base_date", "only_stock", "incl_pjt", "asset_seq", "item_name", "item_no"} <= names
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWLGStock"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


def test_today_reads_stock_table_with_month_flows(admin, db):  # 5.6.1 기준일이 오늘이면 lg_stock
    today = clock.today()
    item, w1, w2, _ = make_stock(db, "T-LS-1", [("구매입고", 10, today, {}), ("프로젝트출고", 4, today, {}), ("구매입고", 5, today, {"wh": 2})])
    sh = query(admin, item_no="T-LS-1", base_date=today.isoformat())
    by_wh = {r["wh_seq"]: r for r in sh["rows"]}
    assert set(by_wh) == {w1, w2}
    r = by_wh[w1]
    assert nums(r, "in_qty", "out_qty", "stock_qty", "open_qty") == tuple(Decimal(x) for x in ("10.00000", "4.00000", "6.00000", "0.00000"))
    assert Decimal(r["common_qty"]) == 6 and Decimal(r["pjt_qty"]) == 0 and r["item_name"] == "T-LS-1 시험" and r["base_unit_nm"]
    assert Decimal(sh["total"]["stock_qty"]) == 11
    assert [r["wh_seq"] for r in query(admin, item_no="T-LS-1", wh_seq=w2)["rows"]] == [w2]  # 창고 조건


def test_past_date_sums_ledger_up_to_base_date(admin, db):  # 5.6.1 과거면 원장 합산: 기초(달 앞)·입고·출고, 기준일 뒤의 수불은 빠진다
    item, w1, _, _ = make_stock(db, "T-LS-2", [
        ("구매입고", 10, date(2026, 11, 20), {}), ("구매입고", 5, date(2026, 12, 2), {}), ("프로젝트출고", 3, date(2026, 12, 5), {}),
        ("구매입고", 100, date(2026, 12, 8), {})])
    r = query(admin, item_no="T-LS-2", base_date="2026-12-07")["rows"][0]
    assert nums(r, "open_qty", "in_qty", "out_qty", "stock_qty") == tuple(Decimal(x) for x in ("10.00000", "5.00000", "3.00000", "12.00000"))
    assert query(admin, item_no="T-LS-2", base_date="2026-11-30")["rows"][0]["stock_qty"] == "10"
    assert query(admin, item_no="T-LS-2", base_date="2026-11-10")["rows"] == []  # 그때는 재고도 수불도 없다


def test_only_stock_filter(admin, db):  # 재고 있는 것만
    make_stock(db, "T-LS-3", [("구매입고", 5, D, {}), ("프로젝트출고", 5, D, {})])
    assert len(query(admin, item_no="T-LS-3", base_date="2026-12-07")["rows"]) == 1  # 수불은 있으나 재고는 0
    assert query(admin, item_no="T-LS-3", base_date="2026-12-07", only_stock=True)["rows"] == []


def test_project_stock_included_and_jump_cond(admin, db):  # 프로젝트 재고 포함, 02의 [현재고] Jump 조건(pjt_seq)
    pjt = make_confirmed_project(admin, db, units=1)
    item, *_ = make_stock(db, "T-LS-4", [("구매입고", 10, D, {}), ("구매입고", 7, D, {"pjt_seq": pjt.pjt_seq})])
    base = dict(item_no="T-LS-4", base_date="2026-12-07")
    r = query(admin, **base)["rows"][0]  # 프로젝트 재고는 현재고에 안 들어가고 프로젝트재고 열에만 보인다
    assert nums(r, "stock_qty", "common_qty", "pjt_qty") == tuple(Decimal(x) for x in ("10.00000", "10.00000", "7.00000"))
    r = query(admin, incl_pjt=True, **base)["rows"][0]
    assert nums(r, "stock_qty", "common_qty", "pjt_qty") == tuple(Decimal(x) for x in ("17.00000", "10.00000", "7.00000"))
    r = query(admin, pjt_seq=pjt.pjt_seq, item_seq=item, base_date="2026-12-07")["rows"][0]  # Jump: 그 프로젝트의 재고만
    assert nums(r, "stock_qty", "common_qty", "pjt_qty") == tuple(Decimal(x) for x in ("7.00000", "0.00000", "7.00000"))


def test_project_data_permission_hides_project_stock(admin, db, make_user, login_as):  # 02 8.3 권한 없는 프로젝트의 재고는 세지 않는다
    pjt = make_confirmed_project(admin, db, units=1)
    make_stock(db, "T-LS-5", [("구매입고", 10, D, {}), ("구매입고", 7, D, {"pjt_seq": pjt.pjt_seq})])
    make_user("lg_stock_user", ["구매/수입"])
    c = login_as("lg_stock_user")
    r = query(c, item_no="T-LS-5", base_date="2026-12-07", incl_pjt=True)["rows"][0]
    assert nums(r, "stock_qty", "pjt_qty") == tuple(Decimal(x) for x in ("10.00000", "0.00000"))
    assert query(c, item_no="T-LS-5", base_date="2026-12-07", pjt_seq=pjt.pjt_seq)["rows"] == []


def test_asset_filter_and_read_only_screen(admin, db):  # 품목자산분류 조건, 조회 화면이라 저장은 없다
    make_stock(db, "T-LS-6", [("구매입고", 1, D, {})], asset="원자재")
    from erp.modules.da.models import DaItemAsset
    with db() as s:
        raw = s.query(DaItemAsset).filter_by(asset_name="원자재").one().asset_seq
        other = s.query(DaItemAsset).filter(DaItemAsset.asset_name != "원자재").first().asset_seq
    assert len(query(admin, item_no="T-LS-6", base_date="2026-12-07", asset_seq=raw)["rows"]) == 1
    assert query(admin, item_no="T-LS-6", base_date="2026-12-07", asset_seq=other)["rows"] == []
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code in (403, 404, 405, 422)
