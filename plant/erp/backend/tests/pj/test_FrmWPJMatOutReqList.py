"""프로젝트자재출고요청조회 (ERP 02 S38)."""

from decimal import Decimal

import pytest

from .bomkit import new_std_item
from .matkit import REQ_LIST, out_head, out_row, req_head, req_row, save_out, save_req, stock_in
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def query(c, **cond) -> list[dict]:
    return ok(c.post(f"{REQ_LIST}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def test_def(admin):
    d = admin.get(f"{REQ_LIST}/def").json()["def"]
    assert d["name"] == "프로젝트자재출고요청조회" and d["kind"] == "조회" and [j["target"] for j in d["jumps"]] == ["FrmWPJMatOut"]


# S38: 요청수량·출고수량·미출고수량·진행상태·중단
def test_rows_and_conditions(admin, db, pjt):
    a, b = new_std_item(db, name="요청조회가"), new_std_item(db, name="요청조회나")
    wh = stock_in(db, pjt.pjt_seq, a, 30, unit_seq=pjt.unit_seqs[0])
    stock_in(db, pjt.pjt_seq, b, 30, wh_seq=wh)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, a, 10, wh_seq=wh, unit_seq=pjt.unit_seqs[0]),
                                                    req_row(db, pjt.pjt_seq, b, 5, wh_seq=wh)])["key"]
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, a, 4, wh_seq=wh, unit_seq=pjt.unit_seqs[0], from_kind="PJREQ",
                                                        from_seq=k["req_seq"], from_serl=1)])
    rows = query(admin, pjt_seq=pjt.pjt_seq)
    assert [r["serl"] for r in rows] == [1, 2]
    r1, r2 = rows
    assert (Decimal(r1["req_qty"]), Decimal(r1["done_qty"]), Decimal(r1["undone_qty"]), r1["progress_cd_nm"]) == (10, 4, 6, "진행중")
    assert (Decimal(r2["undone_qty"]), r2["progress_cd_nm"], r2["is_stopped"]) == (5, "미진행", False)
    assert r1["req_no"].startswith("20261207") and r1["pjt_cd"] == pjt.pjt_no and r1["unit_cd"].startswith(pjt.pjt_no) and r1["item_nm"].startswith("요청조회가")
    # 조건
    assert [r["serl"] for r in query(admin, pjt_seq=pjt.pjt_seq, item_name="요청조회나")] == [2]
    assert [r["serl"] for r in query(admin, pjt_seq=pjt.pjt_seq, item_no=r1["item_no"])] == [1]
    assert [r["serl"] for r in query(admin, pjt_seq=pjt.pjt_seq, progress_cd=r2["progress_cd"])] == [2]
    assert query(admin, pjt_seq=pjt.pjt_seq, req_date_from="2026-12-08") == []
    assert len(query(admin, pjt_seq=pjt.pjt_seq, req_date_from="2026-12-07", req_date_to="2026-12-07")) == 2
    assert query(admin, type_seq=-1) == []
    # 중단
    doc = ok(admin.post("/api/v1/pj/FrmWPJMatOutReq/query", json={"cond": {}, "key": k}))
    save_req(admin, doc["head"], [doc["sheets"]["items"]["rows"][1] | {"_state": "U", "is_stopped": True}])
    assert query(admin, pjt_seq=pjt.pjt_seq)[1]["is_stopped"] is True


# S38 Jump [프로젝트자재출고]: 미진행·진행중 요청 행만(완료·중단은 거절), 수량 = 요청 − 출고
def test_jump_to_out(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 30)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 10, wh_seq=wh), req_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 3, wh_seq=wh, from_kind="PJREQ", from_seq=k["req_seq"], from_serl=1),
                                                out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh, from_kind="PJREQ", from_seq=k["req_seq"], from_serl=2)])
    rows = query(admin, pjt_seq=pjt.pjt_seq)
    res = ok(admin.post(f"{REQ_LIST}/jump/to_out", json={"rows": [rows[0]]}))
    it = res["init"]["sheets"]["items"][0]
    assert res["program_id"] == "FrmWPJMatOut" and Decimal(str(it["qty"])) == 7 and it["from_kind"] == "PJREQ" and it["wh_seq"] == wh
    r = admin.post(f"{REQ_LIST}/jump/to_out", json={"rows": [rows[1]]})  # 완료
    assert r.status_code == 409 and "모두 출고" in r.json()["message"]
    assert admin.post(f"{REQ_LIST}/jump/to_out", json={"rows": []}).status_code == 409


# 8.3 권한 없는 프로젝트의 요청 행은 나오지 않는다
def test_visibility(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1)])
    make_user("reqlistuser", ["구매/수입"])
    assert query(login_as("reqlistuser"), pjt_seq=pjt.pjt_seq) == []
