"""머리의 거래처·통화·환율만 바꿔 원천 일치 규칙(7.2절)과 금액(7.3절)을 우회하지 못한다: 발주·납품·입고.

머리가 바뀌면 화면이 보내지 않은 행까지 원천 일치를 다시 검사하고(어긋나면 막는다), 통화·환율이 바뀌면 전 행의 금액을 다시 계산한다.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pu.models import PuDelvRow, PuInRow, PuPoRow

from .pu_helpers import (
    biz_unit, ctx, cust, delv_head, delv_row, dept, emp, item, ledger_rows, make_appro, make_po, project, set_env, unit_ea, wh,
)

PO = "/api/v1/pu/FrmWPUPjtPo"
DV = "/api/v1/pu/FrmWPUPjtDelv"
IN = "/api/v1/pu/FrmWPUPjtIn"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        unit = unit_ea(s).unit_seq
        it = item(s, "머리변경 튜브")
        e = {"pjt": p.pjt_seq, "item": it.item_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq}
        e["a_usd"] = make_appro(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100", cur="USD")
        e["a_usd2"] = make_appro(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100", cur="USD")
        e["po_usd"] = make_po(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100", cur="USD")
        e["po_usd2"] = make_po(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100", cur="USD")
        return e


def po_head(env, **kw):
    return {"biz_unit_seq": env["bu"], "po_date": "2026-12-09", "dept_seq": env["dept"], "emp_seq": env["emp"],
            "in_out_kind": code("5003", "내수"), "cust_seq": env["c1"], "cur_code": "USD", "ex_rate": "1300", **kw}


def po_row(env, key, qty="10"):
    return {"_state": "A", "po_qty": qty, "due_date": "2026-12-31", "unit_code": env["unit"], "item_seq": env["item"], "price": "1000",
            "vat_rate": "10", "from_kind": "PUAPPRO", "from_seq": key[0], "from_serl": key[1]}


def doc(c, path, field, seq):
    return c.post(f"{path}/query", json={"cond": {}, "key": {field: seq}}).json()


def test_po_head_cust_change_rechecks_unsent_rows(admin, env):  # 7.2 품의 → 발주는 구매거래처·내외자구분·통화가 같은 행끼리
    r = admin.post(f"{PO}/save", json={"head": po_head(env), "sheets": {"items": [po_row(env, env["a_usd"]), po_row(env, env["a_usd2"])]}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["po_seq"]
    h = doc(admin, PO, "po_seq", seq)["head"]
    bad = admin.post(f"{PO}/save", json={"head": {**h, "_state": "U", "cust_seq": env["c2"]}, "sheets": {"items": []}})
    assert bad.status_code in (409, 422), bad.text
    assert doc(admin, PO, "po_seq", seq)["head"]["cust_seq"] == env["c1"]
    bad = admin.post(f"{PO}/save", json={"head": {**h, "_state": "U", "cur_code": "EUR"}, "sheets": {"items": []}})
    assert bad.status_code in (409, 422), bad.text


def test_po_head_ex_rate_change_recomputes_all_rows(admin, env, db):  # 7.3 환율이 바뀌면 전 행의 원화 금액과 머리 합계를 다시 계산
    r = admin.post(f"{PO}/save", json={"head": po_head(env), "sheets": {"items": [po_row(env, env["a_usd"]), po_row(env, env["a_usd2"])]}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["po_seq"]
    h = doc(admin, PO, "po_seq", seq)["head"]
    assert h["krw_amt_sum"] == 2 * 10 * 1000 * 1300
    ok = admin.post(f"{PO}/save", json={"head": {**h, "_state": "U", "ex_rate": "1400"}, "sheets": {"items": []}})
    assert ok.status_code == 200, ok.text
    d = doc(admin, PO, "po_seq", seq)
    assert [x["krw_amt"] for x in d["sheets"]["items"]["rows"]] == [10 * 1000 * 1400] * 2
    assert d["head"]["krw_amt_sum"] == 2 * 10 * 1000 * 1400 and d["head"]["ex_rate"] in ("1400", 1400, "1400.00000")


@pytest.fixture()
def delv(admin, env, db):
    set_env(db, "PU_AUTO_IN_NOINSP", "0")  # 자동입고를 끄고 만든다(입고가 있으면 납품 머리는 잠긴다)
    h = delv_head(env, cur_code="USD", ex_rate="1300")
    rows = [delv_row(env, env["po_usd"], "10", insp_kind=code("6030", "무검사")), delv_row(env, env["po_usd2"], "10", insp_kind=code("6030", "무검사"))]
    r = admin.post(f"{DV}/save", json={"head": h, "sheets": {"items": rows}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["delv_seq"]


def test_delv_head_change_rechecks_and_recomputes(admin, env, delv, db):
    h = doc(admin, DV, "delv_seq", delv)["head"]
    assert h["krw_amt_sum"] == 2 * 10 * 1000 * 1300
    bad = admin.post(f"{DV}/save", json={"head": {**h, "_state": "U", "cust_seq": env["c2"]}, "sheets": {"items": []}})
    assert bad.status_code in (409, 422), bad.text
    ok = admin.post(f"{DV}/save", json={"head": {**h, "_state": "U", "ex_rate": "1400"}, "sheets": {"items": []}})
    assert ok.status_code == 200, ok.text
    d = doc(admin, DV, "delv_seq", delv)
    assert [x["krw_amt"] for x in d["sheets"]["items"]["rows"]] == [10 * 1000 * 1400] * 2
    assert d["head"]["krw_amt_sum"] == 2 * 10 * 1000 * 1400


def test_in_head_change_rechecks_and_recomputes_ledger(admin, env, delv, db):
    d = doc(admin, DV, "delv_seq", delv)["sheets"]["items"]["rows"]
    head = {"biz_unit_seq": env["bu"], "in_date": "2026-12-11", "dept_seq": env["dept"], "emp_seq": env["emp"], "cust_seq": env["c1"],
            "in_out_kind": code("5003", "내수"), "cur_code": "USD", "ex_rate": "1300"}
    rows = [{"_state": "A", "in_qty": "10", "from_kind": "PUDELV", "from_seq": x["delv_seq"], "from_serl": x["serl"], "wh_seq": env["wh"]} for x in d]
    r = admin.post(f"{IN}/save", json={"head": head, "sheets": {"items": rows}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["in_seq"]
    h = doc(admin, IN, "in_seq", seq)["head"]
    bad = admin.post(f"{IN}/save", json={"head": {**h, "_state": "U", "cust_seq": env["c2"]}, "sheets": {"items": []}})
    assert bad.status_code in (409, 422), bad.text
    ok = admin.post(f"{IN}/save", json={"head": {**h, "_state": "U", "ex_rate": "1400"}, "sheets": {"items": []}})
    assert ok.status_code == 200, ok.text
    got = doc(admin, IN, "in_seq", seq)
    assert [x["krw_amt"] for x in got["sheets"]["items"]["rows"]] == [10 * 1000 * 1400] * 2
    with ctx(), db() as s:
        amts = sorted(int(x.amount) for x in ledger_rows(s, seq))
    assert amts == [10 * 1000 * 1400] * 2  # 수불 금액도 같이 바뀐다


_ = (PuDelvRow, PuInRow, PuPoRow, select)


def test_in_ledger_amount_equals_krw_amt_even_when_unit_price_rounds(admin, env, db):  # 03 7.6 정산 금액 = 입고 금액 = 수불 금액(수량 × 반올림 단가로 어긋나지 않는다)
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    with ctx(), db() as s:
        po = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["c1"], qty="30000", cur="USD")
    h = delv_head(env, cur_code="USD", ex_rate="11.1112")
    r = admin.post(f"{DV}/save", json={"head": h, "sheets": {"items": [delv_row(env, po, "30000", price="0.3", insp_kind=code("6030", "무검사"))]}})
    assert r.status_code == 200, r.text
    dk = (r.json()["key"]["delv_seq"], 1)
    head = {"biz_unit_seq": env["bu"], "in_date": "2026-12-11", "dept_seq": env["dept"], "emp_seq": env["emp"], "cust_seq": env["c1"],
            "in_out_kind": code("5003", "내수"), "cur_code": "USD", "ex_rate": "11.1112"}
    row = {"_state": "A", "in_qty": "30000", "in_price": "0.3", "from_kind": "PUDELV", "from_seq": dk[0], "from_serl": dk[1], "wh_seq": env["wh"]}
    r = admin.post(f"{IN}/save", json={"head": head, "sheets": {"items": [row]}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["in_seq"]
    doc_rows = doc(admin, IN, "in_seq", seq)["sheets"]["items"]["rows"]
    assert doc_rows[0]["krw_amt"] == 100_000
    with ctx(), db() as s:
        assert [int(x.amount) for x in ledger_rows(s, seq)] == [100_000]
    # 고쳐 쓰기: 환율을 바꾸면 수불 금액도 같이 바뀌고 입고 금액과 같다
    h = doc(admin, IN, "in_seq", seq)["head"]
    assert admin.post(f"{IN}/save", json={"head": {**h, "_state": "U", "ex_rate": "11.1113"}, "sheets": {"items": []}}).status_code == 200
    krw = doc(admin, IN, "in_seq", seq)["sheets"]["items"]["rows"][0]["krw_amt"]
    with ctx(), db() as s:
        assert [int(x.amount) for x in ledger_rows(s, seq)] == [krw]
    # 삭제하면 수불도 지워진다
    assert admin.post(f"{IN}/delete", json={"key": {"in_seq": seq}}).status_code == 200
    with ctx(), db() as s:
        assert ledger_rows(s, seq) == []
