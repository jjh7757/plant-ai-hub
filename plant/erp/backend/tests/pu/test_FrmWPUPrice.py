"""구매단가등록 (ERP 03 5.1절, 3.1·7.5절)."""

from datetime import date

import pytest
from sqlalchemy import select

from erp.modules.pu.models import PuPrice
from erp.modules.pu.services import lookup_purchase_price

from .pu_helpers import biz_unit, cust, ctx, item, unit_ea

P = "/api/v1/pu/FrmWPUPrice"


def _ids(db):
    with ctx(), db() as s:
        it = item(s)
        it2 = item(s, "시험 강관")
        return {"bu": biz_unit(s).biz_unit_seq, "item": it.item_seq, "item2": it2.item_seq, "unit": unit_ea(s).unit_seq,
                "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq}


def _row(ids, **kw):
    base = {"_state": "A", "biz_unit_seq": ids["bu"], "item_seq": ids["item"], "pu_unit": ids["unit"], "cust_seq": ids["c1"],
            "cur_code": "KRW", "price": "48000", "valid_from": "2026-01-01"}
    base.update(kw)
    return base


def _save(admin, rows):
    return admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _query(admin, ids, **cond):
    return admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": ids["bu"], **cond}}).json()["sheets"]["sheet1"]["rows"]


def test_definition_matches_design(admin):  # 5.1 조회조건·시트 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["cond"]] == ["사업단위", "적용기준일", "품목자산분류", "품명", "품번", "구매거래처", "통화", "미사용포함"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["품명", "품번", "규격", "구매단위", "구매거래처", "통화", "단가", "부가세포함여부", "적용시작일", "적용종료일",
                      "기본거래처", "제조사", "확정", "미사용", "비고"]


def test_save_and_query(admin, db):
    ids = _ids(db)
    r = _save(admin, [_row(ids, is_default=True, is_confirmed=True, maker="강관 협력사")])
    assert r.status_code == 200, r.text
    rows = _query(admin, ids, item_no="TPU-")
    mine = [x for x in rows if x["item_seq"] == ids["item"]]
    assert len(mine) == 1 and mine[0]["price"] == "48000" and mine[0]["cur_code"] == "KRW" and mine[0]["item_nm"] == "시험 튜브"
    assert mine[0]["item_no"].startswith("TPU-") and mine[0]["spec"] == "규격X" and mine[0]["is_default"] is True


def test_lookup_uses_same_table_and_rules(admin, db):  # 5.1 확정 단가만 기본값 / 3.1·7.5절 같은 조회
    ids = _ids(db)
    _save(admin, [_row(ids, is_default=True)])  # 확정 안 함
    with ctx(), db() as s:
        assert lookup_purchase_price(s, ids["item"], date(2026, 6, 1)) is None
    seq = _query(admin, ids, item_no="TPU-")[0]["price_seq"]
    row = [x for x in _query(admin, ids) if x["price_seq"] == seq][0]
    row.update({"_state": "U", "is_confirmed": True})
    assert _save(admin, [row]).status_code == 200
    with ctx(), db() as s:
        p = lookup_purchase_price(s, ids["item"], date(2026, 6, 1))
        assert p is not None and p.cust_seq == ids["c1"] and p.price == 48000 and p.price_seq == seq
        assert lookup_purchase_price(s, ids["item"], date(2025, 12, 31)) is None  # 적용 시작 전
        assert lookup_purchase_price(s, ids["item"], date(2026, 6, 1), cust_seq=ids["c2"]) is None  # 다른 거래처 단가 없음


def test_overlapping_period_rejected(admin, db):  # 5.1 규칙 1
    ids = _ids(db)
    assert _save(admin, [_row(ids, valid_to="2026-06-30")]).status_code == 200
    r = _save(admin, [_row(ids, valid_from="2026-06-30", price="50000")])
    assert r.status_code == 422, r.text
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "valid_from")
    assert _save(admin, [_row(ids, valid_from="2026-07-01", price="50000")]).status_code == 200  # 이어 붙이면 된다


def test_overlap_inside_same_request(admin, db):
    ids = _ids(db)
    r = _save(admin, [_row(ids, valid_to="2026-06-30"), _row(ids, valid_from="2026-03-01", price="1")])
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1


def test_same_valid_from_rejected_even_when_unused(admin, db):  # DB 유일 (품목, 거래처, 통화, 적용시작일)
    ids = _ids(db)
    _save(admin, [_row(ids, is_unused=True)])
    r = _save(admin, [_row(ids)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_from"


def test_unused_row_does_not_block_new_period(admin, db):  # 미사용 단가는 겹침 검사에서 뺀다
    ids = _ids(db)
    _save(admin, [_row(ids, is_unused=True)])
    assert _save(admin, [_row(ids, valid_from="2026-02-01", price="52000")]).status_code == 200


def test_one_default_supplier_per_item_period(admin, db):  # 5.1 규칙 2
    ids = _ids(db)
    assert _save(admin, [_row(ids, is_default=True)]).status_code == 200
    r = _save(admin, [_row(ids, cust_seq=ids["c2"], is_default=True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_default"
    assert _save(admin, [_row(ids, cust_seq=ids["c2"], is_default=False)]).status_code == 200  # 기본이 아니면 같이 있어도 된다
    assert _save(admin, [_row(ids, item_seq=ids["item2"], is_default=True)]).status_code == 200  # 다른 품목은 따로


def test_validations(admin, db):
    ids = _ids(db)
    r = _save(admin, [_row(ids, valid_to="2025-01-01")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_to"
    r = _save(admin, [_row(ids, cur_code="WON1")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cur_code"
    r = _save(admin, [_row(ids, price="-1")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "price"
    r = _save(admin, [_row(ids, price=None)])  # 필수(라우터)
    assert r.status_code == 422


def test_query_filters(admin, db):
    ids = _ids(db)
    _save(admin, [_row(ids, valid_to="2026-06-30"), _row(ids, valid_from="2026-07-01", price="51000", is_unused=True)])
    mine = lambda rows: [x for x in rows if x["item_seq"] == ids["item"]]  # noqa: E731
    assert len(mine(_query(admin, ids))) == 1  # 미사용 제외
    assert len(mine(_query(admin, ids, include_unused=True))) == 2
    assert len(mine(_query(admin, ids, base_date="2026-03-01", include_unused=True))) == 1
    assert mine(_query(admin, ids, base_date="2027-01-01")) == []
    assert len(mine(_query(admin, ids, cust_seq=ids["c1"], cur_code="krw"))) == 1


def test_delete_and_update(admin, db):
    ids = _ids(db)
    _save(admin, [_row(ids)])
    row = [x for x in _query(admin, ids) if x["item_seq"] == ids["item"]][0]
    upd = {**row, "_state": "U", "price": "49000"}
    assert _save(admin, [upd]).status_code == 200
    row = [x for x in _query(admin, ids) if x["item_seq"] == ids["item"]][0]
    assert row["price"] == "49000"
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 200
    with ctx(), db() as s:
        assert s.scalars(select(PuPrice).where(PuPrice.item_seq == ids["item"])).first() is None


def test_permissions(make_user, login_as, db):  # 8.1 구매팀 읽고쓰기, 그 밖은 읽기, 협력사는 없음
    make_user("pu_buyer", ["구매/수입"])
    make_user("pu_acct", ["회계"])
    make_user("pu_vendor", ["협력사"], ext=True)
    assert login_as("pu_buyer").get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert login_as("pu_acct").get(f"{P}/def").json()["auth"]["can_rw"] is False
    ids = _ids(db)
    r = login_as("pu_acct").post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(ids)]}})
    assert r.status_code == 403
    assert login_as("pu_vendor").get(f"{P}/def").status_code == 403
