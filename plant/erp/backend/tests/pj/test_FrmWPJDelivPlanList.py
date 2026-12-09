"""프로젝트납품예정내역조회 (ERP 02 S46, 4.4·7.10절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjProject

from .projectkit import make_confirmed_project, ok
from .salekit import COND, DELIV, deliv_query, invoice_init, new_invoice, ship


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def test_def_and_required_conditions(admin):
    d = admin.get(f"{DELIV}/def").json()["def"]
    assert d["name"] == "프로젝트납품예정내역조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJInvoice"]  # 납품지연사유(2차)·구매요청(03의 2차)은 없다
    cond = {c["name"]: c for c in d["cond"]}
    assert cond["deliv_date_from"]["required"] and cond["deliv_date_to"]["required"]  # 납품예정일 ★
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")} == {"krw_price", "krw_amt"}
    r = admin.post(f"{DELIV}/query", json={"cond": {}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"deliv_date_from", "deliv_date_to"}


# S46: 납품품목 행(호기별), 납품수량·기납품수량·잔량·원화단가·금액·진행상태, 조건
def test_rows_and_conditions(admin, db, pjt):
    rows = deliv_query(admin, pjt.pjt_seq)
    assert [(r["unit_seq"], r["qty"], r["deliv_qty"], r["remain_qty"], r["krw_price"], r["krw_amt"]) for r in rows] == [
        (u, "1", "0", "1", "500000", 500000) for u in pjt.unit_seqs]
    r = rows[0]
    assert r["pjt_cd"] == pjt.pjt_no and r["unit_cd"] == f"{pjt.pjt_no}-01" and r["progress_cd_nm"] == "미진행" and r["bill_basis_cd_nm"] == "매출과연계"
    assert r["deliv_plan_date"] == "2027-06-30" and r["cust_cd"] and r["dom_exp_cd_nm"] == "국내" and r["asset_cd"] and r["item_no"] == pjt.pjt_no
    q = lambda **c: [x for x in deliv_query(admin, pjt.pjt_seq, **c)]  # noqa: E731
    assert q(pjt_no="ZZZ") == [] and len(q(pjt_no=pjt.pjt_no[:6])) == 2 and len(ok(admin.post(f"{DELIV}/query", json={"cond": COND | {"pjt_seq": pjt.pjt_seq}}))["sheets"]["list"]["rows"]) == 2
    assert q(deliv_date_from="2027-07-01", deliv_date_to="2027-07-31") == []  # 납품예정일 기간
    assert q(item_name="없는품명") == [] and len(q(item_name=pjt.pjt_name)) == 2 and len(q(item_no=pjt.pjt_no)) == 2
    assert q(inspect_date_from="2030-01-01") == []  # 검수예정일(비어 있는 행은 빠진다)
    assert q(dom_exp_cd=code("1103", "해외")) == [] and len(q(dom_exp_cd=code("1103", "국내"))) == 2
    assert q(cust_seq=-1) == [] and q(resp_dept_seq=-1) == []


# S46: 납품 처리한 수량은 기납품수량·잔량에 보이고 납품완료(잔량 0) 행은 조건을 켜야 나온다. 취소하면 되돌아온다
def test_delivered_rows_need_include_complete(admin, db, pjt):
    doc = new_invoice(admin, db, pjt, units=[0])
    ship(admin, doc["head"]["inv_seq"])
    assert [r["unit_seq"] for r in deliv_query(admin, pjt.pjt_seq)] == [pjt.unit_seqs[1]]
    rows = deliv_query(admin, pjt.pjt_seq, incl_complete=True)
    done = next(r for r in rows if r["unit_seq"] == pjt.unit_seqs[0])
    assert (done["deliv_qty"], done["remain_qty"], done["progress_cd_nm"]) == ("1", "0", "완료")
    ship(admin, doc["head"]["inv_seq"])  # 출고취소
    assert len(deliv_query(admin, pjt.pjt_seq)) == 2


# 확정 프로젝트만(작성 전 제외), 완료·중단 프로젝트는 조건을 켜야 나온다
def test_status_and_project_conditions(admin, db, pjt):
    from .projectkit import create_project

    draft = create_project(admin, db, units=1)
    assert deliv_query(admin, draft.pjt_seq) == []  # 확정 전
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", "완료", session=s)
        s.commit()
    assert deliv_query(admin, pjt.pjt_seq) == []
    assert len(deliv_query(admin, pjt.pjt_seq, incl_done=True)) == 2 and deliv_query(admin, pjt.pjt_seq, incl_stop=True) == []
    # 완료 프로젝트의 납품품목은 새 거래명세서로 넘길 수 없다(4.2절: 새 문서에는 확정 프로젝트만)
    r = admin.post(f"{DELIV}/jump/to_invoice", json={"rows": deliv_query(admin, pjt.pjt_seq, incl_done=True)})
    assert r.status_code == 409


# Jump: 수량 = 잔량, 머리 = 프로젝트의 매출처·통화·내외구분·매출시점
def test_jump_init(admin, db, pjt):
    init = invoice_init(admin, deliv_query(admin, pjt.pjt_seq))
    h = init["head"]
    assert h["curr_cd"] == "KRW" and h["local_cd"] and h["cust_seq"] and h["sales_point_cd"] == code("7006", "세금계산서매출")
    assert [(r["qty"], r["unit_seq"], r["from_kind"], r["from_seq"]) for r in init["sheets"]["items"]] == [
        ("1", u, "PJDELV", pjt.pjt_seq) for u in pjt.unit_seqs]
    assert init["sheets"]["items"][0]["total_amt"] == "550000"
    assert admin.post(f"{DELIV}/jump/to_invoice", json={"rows": []}).status_code == 409


# 8.3 권한 없는 프로젝트는 나오지 않는다
def test_visibility(admin, db, pjt, make_user, login_as):
    make_user("delivlistuser", ["영업/수출"])
    c = login_as("delivlistuser")
    rows = ok(c.post(f"{DELIV}/query", json={"cond": COND}))["sheets"]["list"]["rows"]
    assert [r for r in rows if r["pjt_seq"] == pjt.pjt_seq] == []
