"""프로젝트자재출고조회 (ERP 02 S40)."""

from decimal import Decimal

import pytest

from erp.modules.pj import services as pj

from .bomkit import new_std_item
from .matkit import OUT_LIST, out_head, out_row, save_out, stock_in
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def query(c, **cond) -> dict:
    return ok(c.post(f"{OUT_LIST}/query", json={"cond": cond}))["sheets"]["list"]


def test_def(admin):
    d = admin.get(f"{OUT_LIST}/def").json()["def"]
    assert d["name"] == "프로젝트자재출고조회" and d["kind"] == "조회" and d["sheets"][0]["total_row"] is True


# S40: 출고 행, 첫 행 합계, 조건
def test_rows_total_and_conditions(admin, db, pjt):
    a, b = new_std_item(db, name="출고조회가"), new_std_item(db, name="출고조회나")
    wh = stock_in(db, pjt.pjt_seq, a, 30, unit_seq=pjt.unit_seqs[0])
    stock_in(db, pjt.pjt_seq, b, 30, wh_seq=wh)
    k1 = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, a, 5, wh_seq=wh, unit_seq=pjt.unit_seqs[0]),
                                                     out_row(db, pjt.pjt_seq, b, 2, wh_seq=wh)])["key"]
    save_out(admin, out_head(db, pjt.pjt_seq, out_date="2026-12-09"), [out_row(db, pjt.pjt_seq, b, 4, wh_seq=wh)])
    res = query(admin, pjt_seq=pjt.pjt_seq)
    rows = res["rows"]
    assert [Decimal(r["qty"]) for r in rows] == [4, 5, 2]  # 출고일 내림차순
    r = rows[1]
    assert r["out_no"].startswith("20261208") and r["out_kind_cd_nm"] == "프로젝트출고" and r["pjt_cd"] == pjt.pjt_no
    assert r["unit_cd"].startswith(pjt.pjt_no) and r["item_no"].startswith("TBOM-") and r["wh_cd"] and Decimal(r["ret_qty"]) == 0
    assert Decimal(res["total"]["qty"]) == 11 and Decimal(res["total"]["ret_qty"]) == 0
    # 06이 결산 때 채운 단가·금액이 보이고 합계에 든다
    with db() as s:
        pj.write_back_out_price(s, k1["out_seq"], 1, Decimal("100"), 500)
        pj.write_back_out_price(s, k1["out_seq"], 2, Decimal("50"), 100)
        s.commit()
    res = query(admin, pjt_seq=pjt.pjt_seq)
    assert res["total"]["out_amt"] == 600 and [x["out_amt"] for x in res["rows"] if x["out_no"] == r["out_no"]] == [500, 100]
    # 조건
    assert len(query(admin, pjt_seq=pjt.pjt_seq, out_date_from="2026-12-09")["rows"]) == 1
    assert len(query(admin, pjt_seq=pjt.pjt_seq, out_date_to="2026-12-08")["rows"]) == 2
    assert [x["serl"] for x in query(admin, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])["rows"]] == [1]
    assert len(query(admin, pjt_seq=pjt.pjt_seq, item_name="출고조회나")["rows"]) == 2
    assert len(query(admin, pjt_seq=pjt.pjt_seq, wh_seq=wh)["rows"]) == 3 and query(admin, pjt_seq=pjt.pjt_seq, wh_seq=-5)["rows"] == []
    assert len(query(admin, pjt_no=pjt.pjt_no)["rows"]) == 3 and query(admin, pjt_no="ZZZ")["rows"] == []
    assert len(query(admin, pjt_seq=pjt.pjt_seq, out_kind_cd=r["out_kind_cd"])["rows"]) == 3


# 금액 권한이 없으면 서버가 출고단가·금액을 null로 보낸다(화면 틀 규칙). 정의에 금액 칸으로 표시돼 있어야 한다
def test_amount_columns_declared(admin):
    d = admin.get(f"{OUT_LIST}/def").json()["def"]
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")} == {"out_price", "out_amt"}
    d = admin.get("/api/v1/pj/FrmWPJMatOut/def").json()["def"]
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")} == {"out_price", "out_amt"}


# 8.3 권한 없는 프로젝트의 출고 행은 나오지 않는다
def test_visibility(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 5)
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)])
    make_user("outlistuser2", ["구매/수입"])
    assert query(login_as("outlistuser2"), pjt_seq=pjt.pjt_seq)["rows"] == []
