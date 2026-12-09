"""프로젝트재고금액상세조회 (ERP 06 5.20절, 7.1·7.2절). `co_pjt_stock_price`에 행을 직접 넣고 04 수불 원장과 나란히 본다."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoPjtStockPrice

from tests.co.resultkit import acc_unit, make_run
from tests.lg.ledgerhelp import make_stock
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/co/FrmWCOPjtStockList"
EARLY, LATE = "202611", "202612"


def _price(s, run, item, pool, **kw):
    s.add(CoPjtStockPrice(run_seq=run, item_seq=item, pool_pjt_seq=pool, eval_method="프로젝트개별법", **kw))


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    u1 = pjt.unit_seqs[0]
    # 수불: 11월 구매입고 4(@1,000), 12월 구매입고 5(@1,100), 12월 프로젝트출고 3(단가·금액은 아직 비었다). 공용 재고도 하나
    item1, *_ = make_stock(db, "T-PSL-1", [
        ("구매입고", 4, date(2026, 11, 10), {"pjt_seq": pjt.pjt_seq, "unit_seq": u1, "unit_price": Decimal("1000")}),
        ("구매입고", 5, date(2026, 12, 3), {"pjt_seq": pjt.pjt_seq, "unit_seq": u1, "unit_price": Decimal("1100")}),
        ("프로젝트출고", 3, date(2026, 12, 5), {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}),
        ("구매입고", 8, date(2026, 12, 3), {"unit_price": Decimal("500")})])
    # 원천 키가 겹치면 수불 기록이 앞 행을 고쳐 쓰므로(make_stock은 종류별로 키를 새로 매긴다) 다른 종류(생산입고)로 넣는다
    item2, *_ = make_stock(db, "T-PSL-2", [("생산입고", 2, date(2026, 12, 4), {"pjt_seq": pjt.pjt_seq, "unit_seq": u1})])
    with db() as s:
        acc = acc_unit(s)
        r1, r2 = make_run(s, acc, EARLY), make_run(s, acc, LATE)
        _price(s, r1, item1, pjt.pjt_seq, begin_qty=Decimal("1"), begin_amt=1000, in_qty=Decimal("4"), in_amt=4000, end_qty=Decimal("5"), end_amt=5000,
               out_qty=Decimal(0), out_amt=0, unit_price=Decimal("1000"))
        _price(s, r2, item1, pjt.pjt_seq, begin_qty=Decimal("5"), begin_amt=5000, in_qty=Decimal("5"), in_amt=5500, trans_in_qty=Decimal("2"),
               trans_in_amt=2200, out_qty=Decimal("3"), out_amt=3000, other_out_qty=Decimal("1"), other_out_amt=1000, trans_out_qty=Decimal("1"),
               trans_out_amt=1000, end_qty=Decimal("7"), end_amt=7500, unit_price=Decimal("1000"))
        _price(s, r2, item1, 0, begin_qty=Decimal(0), begin_amt=0, in_qty=Decimal("8"), in_amt=4000, end_qty=Decimal("8"), end_amt=4000)  # 공용 풀
        _price(s, r2, item2, pjt.pjt_seq, is_qty_only=True, begin_qty=Decimal(0), prod_in_qty=Decimal("2"), end_qty=Decimal("2"))  # 사내제작(수량관리)
    return {"acc": acc, "pjt": pjt, "item1": item1, "item2": item2, "u1": u1}


def _q(c, env, fr=EARLY, to=LATE, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"], "yyyymm_from": fr, "yyyymm_to": to, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def _rows(c, env, **kw):
    return {(x["item_no"], x["pjt_seq"]): x for x in _q(c, env, **kw)["rows"]}


def test_def(admin):  # 5.20 조회조건·시트 열
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "조회기간(부터)", "조회기간(까지)", "품목자산분류", "품목소분류", "품명", "품번", "프로젝트",
                                              "공용재고 포함", "품목자산별로보기"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["품명", "품번", "규격", "단위", "프로젝트번호", "기초수량", "기초금액", "구매수량", "구매금액", "대체입고수량", "대체입고금액", "생산수량(수량관리)",
                    "출고수량", "출고금액", "기타출고수량", "기타출고금액", "대체출고수량", "대체출고금액", "재고수량(A)", "결산 후 재고수량(B)", "차이수량(A-B)",
                    "재고금액(C)", "결산 후 재고금액(D)", "차이금액(C-D)"]
    assert d["sheets"][0]["total_row"] and d["sheets"][0]["dblclick_jump"] == "to_ledger" and [j["target"] for j in d["jumps"]] == ["FrmWLGLedgerList"]


def test_period_sums_follow_the_rules(admin, env):  # 5.20: 기초 = 첫 달, 흐름 = 합, 결산 후 = 마지막 달 기말
    pjt = env["pjt"]
    r = _rows(admin, env)[("T-PSL-1", pjt.pjt_seq)]
    assert [Decimal(r[k]) for k in ("begin_qty", "in_qty", "trans_in_qty", "out_qty", "other_out_qty", "trans_out_qty", "end_qty")] == [1, 9, 2, 3, 1, 1, 7]
    assert [r[k] for k in ("begin_amt", "in_amt", "trans_in_amt", "out_amt", "other_out_amt", "trans_out_amt", "end_amt")] == [1000, 9500, 2200, 3000, 1000, 1000, 7500]
    assert r["pjt_no"] == pjt.pjt_no


def test_ledger_vs_closing_columns(admin, env):  # 5.20 재고수량(A)·재고금액(C)는 수불 원장, (B)·(D)는 결산 후. 차이 = A−B, C−D
    r = _rows(admin, env)[("T-PSL-1", env["pjt"].pjt_seq)]
    # 수불: 4 + 5 − 3 = 6, 금액은 입고만 있다(출고 금액은 06이 단가계산 뒤 되쓴다) 4,000 + 5,500
    assert Decimal(r["stock_qty"]) == 6 and Decimal(r["end_qty"]) == 7 and Decimal(r["diff_qty"]) == -1
    assert (r["stock_amt"], r["end_amt"], r["diff_amt"]) == (9500, 7500, 2000)
    # 기간을 12월로 좁히면 기초·합이 그 달 값이다. 재고(A)는 기간 끝 달 말일까지의 누계라 같다
    r2 = _rows(admin, env, fr=LATE)[("T-PSL-1", env["pjt"].pjt_seq)]
    assert (Decimal(r2["begin_qty"]), r2["begin_amt"], Decimal(r2["in_qty"]), Decimal(r2["stock_qty"])) == (5, 5000, 5, 6)
    # 11월 말까지만 보면 그때의 수불 누계(4)와 11월 기말(5)
    r3 = _rows(admin, env, to=EARLY)[("T-PSL-1", env["pjt"].pjt_seq)]
    assert (Decimal(r3["stock_qty"]), r3["stock_amt"], Decimal(r3["end_qty"]), r3["end_amt"]) == (4, 4000, 5, 5000)


def test_before_price_calc_out_amount_is_zero(admin, env, db):  # 5.20 규칙: 단가계산 전에 조회하면 출고금액이 0원
    with db() as s:
        row = s.scalars(select(CoPjtStockPrice).where(CoPjtStockPrice.item_seq == env["item1"], CoPjtStockPrice.pool_pjt_seq == env["pjt"].pjt_seq,
                                                      CoPjtStockPrice.begin_qty == 5)).one()
        row.out_amt = 0
        row.other_out_amt = 0
        row.trans_out_amt = 0
    r = _rows(admin, env)[("T-PSL-1", env["pjt"].pjt_seq)]
    assert (r["out_amt"], r["other_out_amt"], r["trans_out_amt"]) == (0, 0, 0)


def test_quantity_managed_items_have_no_amounts(admin, env):  # 7.2: 사내제작 품목은 수량만(금액 칸 비움)
    r = _rows(admin, env)[("T-PSL-2", env["pjt"].pjt_seq)]
    assert Decimal(r["prod_in_qty"]) == 2 and Decimal(r["end_qty"]) == 2
    assert all(r[k] is None for k in ("begin_amt", "in_amt", "out_amt", "stock_amt", "end_amt", "diff_amt"))


def test_common_stock_and_filters(admin, env):  # 5.20 ☐공용재고 포함, 품목 조건
    pjt = env["pjt"]
    assert set(k[1] for k in _rows(admin, env)) == {pjt.pjt_seq}  # 기본은 프로젝트 재고만
    both = _rows(admin, env, include_common=True)
    assert ("T-PSL-1", None) in both and both[("T-PSL-1", None)]["pjt_no"] is None
    assert Decimal(both[("T-PSL-1", None)]["stock_qty"]) == 8 and Decimal(both[("T-PSL-1", None)]["end_qty"]) == 8  # 공용 풀의 수불
    assert set(_rows(admin, env, item_name="PSL-2")) == {("T-PSL-2", pjt.pjt_seq)}
    assert set(_rows(admin, env, item_no="T-PSL-1")) == {("T-PSL-1", pjt.pjt_seq)}
    assert _rows(admin, env, pjt_seq=pjt.pjt_seq + 999) == {}
    assert len(_rows(admin, env, pjt_seq=pjt.pjt_seq)) == 2
    assert _rows(admin, env, item_name="없는품명") == {}


def test_filter_by_item_asset(admin, env, db):
    from erp.modules.da.models import DaItem

    with db() as s:
        a = s.get(DaItem, env["item1"]).asset_seq
        assert a == s.get(DaItem, env["item2"]).asset_seq
    assert len(_rows(admin, env, asset_seq=a)) == 2
    assert _rows(admin, env, asset_seq=a + 999) == {}


def test_view_by_item_asset(admin, env, db):  # 5.20 ☐품목자산별로보기
    from erp.modules.da.models import DaItem, DaItemAsset

    sh = _q(admin, env, by_asset=True)
    assert len(sh["rows"]) == 1
    g = sh["rows"][0]
    with db() as s:
        asset = s.get(DaItemAsset, s.get(DaItem, env["item1"]).asset_seq).asset_name
    assert g["item_name"] == asset and g["item_no"] is None and g["item_seq"] is None and g["pjt_no"] is None
    assert Decimal(g["in_qty"]) == 9 and Decimal(g["end_qty"]) == 9  # 두 품목의 합(7 + 2)
    assert g["in_amt"] is not None and g["end_amt"] == 7500  # 수량관리 품목만 합쳐진 것이 아니면 금액도 보인다(7,500 + 수량관리 0)


def test_total_row(admin, env):  # 5.20 합계 행
    sh = _q(admin, env)
    total = sh["total"]
    assert total["item_name"] == "2건"
    assert Decimal(total["in_qty"]) == 9 and Decimal(total["prod_in_qty"]) == 2 and Decimal(total["end_qty"]) == 9
    assert total["in_amt"] == 9500 and total["end_amt"] == 7500  # 수량관리 행의 금액(빈칸)은 0으로 더한다


def test_no_run_in_period_gives_empty(admin, env):
    sh = _q(admin, env, fr="202701", to="202701")
    assert sh["rows"] == [] and "total" not in sh


def test_condition_validation(admin, env):
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"]}}).status_code == 422  # 조회기간*
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"], "yyyymm_from": "202612", "yyyymm_to": "202611"}})
    assert r.status_code == 422 and "조회기간" in r.json()["message"]


def test_jump_to_ledger_list(admin, env):  # 5.20 행 더블클릭 → 04의 수불원장조회
    pjt = env["pjt"]
    rows = _q(admin, env)["rows"]
    row = next(x for x in rows if x["item_no"] == "T-PSL-1")
    r = admin.post(f"{P}/jump/to_ledger", json={"rows": [row]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["program_id"] == "FrmWLGLedgerList"
    assert body["cond"] == {"item_name": row["item_name"], "item_no": "T-PSL-1", "io_date_from": "2026-11-01", "io_date_to": "2026-12-31", "pjt_seq": pjt.pjt_seq}
    q = admin.post("/api/v1/lg/FrmWLGLedgerList/query", json={"cond": body["cond"]})  # 그 조건이 수불원장조회에서 그대로 조회된다
    assert q.status_code == 200 and len(q.json()["sheets"]["list"]["rows"]) == 3  # 11월 입고, 12월 입고, 12월 출고
    common = _q(admin, env, include_common=True)["rows"]
    crow = next(x for x in common if x["item_no"] == "T-PSL-1" and not x["pjt_seq"])
    assert "pjt_seq" not in admin.post(f"{P}/jump/to_ledger", json={"rows": [crow]}).json()["cond"]  # 공용 재고는 프로젝트 조건이 없다
    grouped = _q(admin, env, by_asset=True)["rows"]
    assert admin.post(f"{P}/jump/to_ledger", json={"rows": grouped}).status_code == 422  # 품목자산별 합계 행은 품목이 없다
    assert admin.post(f"{P}/jump/to_ledger", json={"rows": []}).status_code == 422


def test_project_data_authority(admin, make_user, login_as, env):  # 02 8.3: 권한 없는 프로젝트의 행은 빠지고 공용 재고는 보인다
    make_user("co_cost4", ["원가"])
    c = login_as("co_cost4")
    assert _rows(c, env) == {}
    assert set(_rows(c, env, include_common=True)) == {("T-PSL-1", None)}
    assert len(_rows(admin, env, include_common=True)) == 3


def test_permissions(admin, make_user, login_as, env):  # 8절
    make_user("co_acc12", ["회계"])
    acc_c = login_as("co_acc12")  # 읽기 권한으로 조회된다. 프로젝트 데이터 권한이 없으니 프로젝트 재고 행은 빠진다(02 8.3)
    assert set(_rows(acc_c, env, include_common=True)) == {("T-PSL-1", None)}
    make_user("co_pm12", ["프로젝트"])
    assert login_as("co_pm12").get(f"{P}/def").status_code == 403
