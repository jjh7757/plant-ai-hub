"""프로젝트출고대상조회(내자) (ERP 02 S36)."""

from decimal import Decimal

import pytest

from .bomkit import new_std_item
from .matkit import TARGET, OUT, REQ, out_head, out_row, pd_in_row, pu_in_row, req_head, req_row, save_out, save_req, stock_in, unit_of
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def query(c, **cond) -> list[dict]:
    return ok(c.post(f"{TARGET}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def test_def(admin):
    d = admin.get(f"{TARGET}/def").json()["def"]
    assert d["name"] == "프로젝트출고대상조회(내자)" and d["kind"] == "조회"
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJMatOutReq", "FrmWPJMatOut"]
    assert {"in_date_from", "in_kind", "pjt_no", "class_s_seq"} <= {f["name"] for f in d["cond"]}


# S36: 프로젝트가 지정된 입고 행(구매입고 03 + 생산입고 04), 재고수량은 04 현재고의 그 프로젝트·호기 축
def test_rows_from_purchase_and_production_in(admin, db, pjt):
    item, mod = new_std_item(db, name="입고자재"), new_std_item(db, name="모듈품")
    wh = stock_in(db, pjt.pjt_seq, item, 10, unit_seq=pjt.unit_seqs[0])
    pin = pu_in_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, unit_cd=unit_of(db, item), unit_seq=pjt.unit_seqs[0])
    stock_in(db, pjt.pjt_seq, mod, 4, wh_seq=wh)
    din = pd_in_row(db, pjt.pjt_seq, mod, 4, wh_seq=wh)
    rows = query(admin, pjt_seq=pjt.pjt_seq)
    by = {r["in_kind"]: r for r in rows}
    assert set(by) == {"구매입고", "생산입고"}
    p = by["구매입고"]
    assert (p["src_kind"], p["src_seq"], p["src_serl"]) == ("PUIN", pin[0], pin[1]) and p["pjt_no"] == pjt.pjt_no
    assert Decimal(p["in_qty"]) == 10 and Decimal(p["stock_qty"]) == 10 and p["unit_no"].startswith(pjt.pjt_no)
    assert (p["req_progress_cd_nm"], p["out_progress_cd_nm"]) == ("미진행", "미진행") and p["item_no"].startswith("TBOM-") and p["wh_cd"]
    assert (by["생산입고"]["src_kind"], by["생산입고"]["src_seq"]) == ("PDIN", din[0]) and Decimal(by["생산입고"]["stock_qty"]) == 4
    # 입고구분 조건
    assert [r["in_kind"] for r in query(admin, pjt_seq=pjt.pjt_seq, in_kind="생산입고")] == ["생산입고"]
    # 프로젝트가 없는 입고 행은 나오지 않는다
    pu_in_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, unit_cd=unit_of(db, item))
    assert len(query(admin, pjt_seq=pjt.pjt_seq)) == 3


# S36 조건: 입고일·자재명·프로젝트번호·소분류·자산분류
def test_conditions(admin, db, pjt):
    item = new_std_item(db, name="조건자재")
    wh = stock_in(db, pjt.pjt_seq, item, 5)
    pu_in_row(db, pjt.pjt_seq, item, 5, wh_seq=wh, unit_cd=unit_of(db, item))
    assert len(query(admin, pjt_seq=pjt.pjt_seq, in_date_from="2026-12-07", in_date_to="2026-12-07")) == 1
    assert query(admin, pjt_seq=pjt.pjt_seq, in_date_from="2026-12-08") == []
    assert query(admin, pjt_seq=pjt.pjt_seq, item_name="조건자재")[0]["item_nm"].startswith("조건자재")
    assert query(admin, pjt_seq=pjt.pjt_seq, item_name="없는자재") == []
    assert len(query(admin, pjt_no=pjt.pjt_no[:8])) >= 1
    assert query(admin, pjt_no="ZZZ") == []
    from sqlalchemy import select
    from erp.modules.da.models import DaItem

    with db() as s:
        it = s.get(DaItem, item)
        cls, asset = it.class_s_seq, it.asset_seq
    assert len(query(admin, pjt_seq=pjt.pjt_seq, class_s_seq=cls, asset_seq=asset)) == 1
    assert query(admin, pjt_seq=pjt.pjt_seq, class_s_seq=cls + 99999) == []
    _ = select


# S36: 출고요청수량·출고수량과 두 진행상태(입고수량 대비). 입고 행에서 요청·출고를 만들면 그 행의 값이 오른다
def test_request_and_out_progress(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    pin = pu_in_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, unit_cd=unit_of(db, item))
    ref = {"from_kind": "PUIN", "from_seq": pin[0], "from_serl": pin[1]}
    save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 4, wh_seq=wh, **ref)])
    r = query(admin, pjt_seq=pjt.pjt_seq)[0]
    assert Decimal(r["req_qty"]) == 4 and Decimal(r["out_qty"]) == 0 and (r["req_progress_cd_nm"], r["out_progress_cd_nm"]) == ("진행중", "미진행")
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, **ref)])  # 입고 행에서 바로 출고
    r = query(admin, pjt_seq=pjt.pjt_seq)[0]
    assert Decimal(r["out_qty"]) == 10 and r["out_progress_cd_nm"] == "완료" and Decimal(r["stock_qty"]) == 0
    assert Decimal(r["req_qty"]) == 4


# S36 Jump: 고른 입고 행 → 출고요청(요청수량 = 입고수량 − 이미 요청한 수량) / 출고(수량 = 입고수량 − 이미 출고한 수량)
def test_jumps(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    pu_in_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, unit_cd=unit_of(db, item))
    row = query(admin, pjt_seq=pjt.pjt_seq)[0]
    res = ok(admin.post(f"{TARGET}/jump/to_out_req", json={"rows": [row]}))
    assert res["program_id"] == "FrmWPJMatOutReq"
    it = res["init"]["sheets"]["items"][0]
    assert (it["from_kind"], it["from_seq"], it["from_serl"]) == ("PUIN", row["src_seq"], row["src_serl"])
    assert Decimal(str(it["req_qty"])) == 10 and it["item_seq"] == item and it["wh_seq"] == wh and res["init"]["head"]["req_date"]
    # 그 init 그대로 저장하면 요청이 서고, 다시 넘기면 잔량이 줄어든다
    k = save_req(admin, req_head(db, pjt.pjt_seq), [it | {"req_qty": "6"}])["key"]
    assert k
    again = ok(admin.post(f"{TARGET}/jump/to_out_req", json={"rows": [query(admin, pjt_seq=pjt.pjt_seq)[0]]}))
    assert Decimal(str(again["init"]["sheets"]["items"][0]["req_qty"])) == 4
    out = ok(admin.post(f"{TARGET}/jump/to_out", json={"rows": [row]}))
    assert out["program_id"] == "FrmWPJMatOut"
    oit = out["init"]["sheets"]["items"][0]
    assert Decimal(str(oit["qty"])) == 10 and out["init"]["head"]["out_kind_cd"]
    k = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=out["init"]["head"]["out_kind_cd"]), [oit])["key"]  # 관리자는 사원이 없어 담당자를 채운다
    assert k
    r = admin.post(f"{TARGET}/jump/to_out", json={"rows": [query(admin, pjt_seq=pjt.pjt_seq)[0]]})
    assert r.status_code == 409 and "넘길 수 있는 입고 행이 없습니다" in r.json()["message"]
    assert admin.post(f"{TARGET}/jump/to_out_req", json={"rows": []}).status_code == 409


# 8.3 권한 없는 프로젝트의 입고 행은 나오지 않는다
def test_project_visibility(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 3)
    pu_in_row(db, pjt.pjt_seq, item, 3, wh_seq=wh, unit_cd=unit_of(db, item))
    make_user("tgtuser", ["구매/수입"])
    c = login_as("tgtuser")
    assert query(c, pjt_seq=pjt.pjt_seq) == []
    assert len(query(admin, pjt_seq=pjt.pjt_seq)) == 1


_ = (OUT, REQ)
