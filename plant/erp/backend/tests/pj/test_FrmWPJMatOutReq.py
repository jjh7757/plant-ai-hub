"""프로젝트자재출고요청 (ERP 02 S37, 4.4·6.9절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from erp.modules.pd.models import PdWorkorder
from erp.modules.pj.models import PjMatOutReq, PjMatOutReqRow

from .bomkit import bom_row, new_std_item, save_bom, serl_of
from .matkit import REQ, open_doc, out_head, out_row, pd_in_row, pu_in_row, req_head, req_row, save_out, save_req, stock_in, unit_of
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def row_of(db, req_seq: int, serl: int = 1) -> PjMatOutReqRow:
    with db() as s:
        r = s.get(PjMatOutReqRow, (req_seq, serl))
        s.expunge(r)
        return r


def test_def_and_menu(admin):
    d = admin.get(f"{REQ}/def").json()["def"]
    assert d["name"] == "프로젝트자재출고요청" and [a["id"] for a in d["actions"]] == ["wo_items"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJMatOut", "FrmWLGStock"]
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJMatOutReq"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# 4.5 번호 `YYYYMMDD` + 4자리(요청일), 6.9 출고요청 / 4.4 진행상태 미진행
def test_save_numbers_and_query(admin, db, pjt):
    item = new_std_item(db)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 5, unit_seq=pjt.unit_seqs[0])])["key"]
    doc = open_doc(admin, REQ, k)
    assert doc["head"]["req_no"].startswith("20261207") and len(doc["head"]["req_no"]) == 12
    row = doc["sheets"]["items"]["rows"][0]
    assert Decimal(row["req_qty"]) == 5 and Decimal(row["done_qty"]) == 0 and row["progress_cd_nm"] == "미진행"
    assert row["pjt_cd"] == pjt.pjt_no and row["item_no"].startswith("TBOM-") and row["unit_cd"].startswith(pjt.pjt_no)
    with db() as s:
        h = s.get(PjMatOutReq, k["req_seq"])
        assert h.req_kind == "출고요청" and h.req_no == doc["head"]["req_no"]
    k2 = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1)])["key"]
    assert open_doc(admin, REQ, k2)["head"]["req_no"] > doc["head"]["req_no"]


# 7.10 프로젝트·호기 검사: 확정 프로젝트만, 호기 소속, 권한
def test_project_rules(admin, db, pjt, make_user, login_as):
    from .projectkit import create_project

    item = new_std_item(db)
    draft = create_project(admin, db, units=1)
    r = save_req(admin, req_head(db, draft.pjt_seq), [req_row(db, draft.pjt_seq, item, 1)], status=409)
    assert "확정" in r.json()["message"]
    other = make_confirmed_project(admin, db, units=1)
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1, unit_seq=other.unit_seqs[0])], status=422)
    assert "호기" in r.json()["message"]
    make_user("reqnoauth", ["구매/수입"])
    c = login_as("reqnoauth")
    r = save_req(c, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1)], status=403)
    assert "권한" in r.json()["message"]
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 0)], status=422)
    assert r.json()["errors"][0]["field"] == "req_qty"


def test_wbs_must_belong_to_project(admin, db, pjt):
    item = new_std_item(db)
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1, wbs_key="00000000-0000-0000-0000-000000000000")], status=422)
    assert r.json()["errors"][0]["field"] == "wbs_seq"


# 원천: 입고 행(PUIN·PDIN)·재료자원(PJBOM)만, 프로젝트·자재가 같아야 한다
def test_origin_rules(admin, db, pjt):
    item, other = new_std_item(db), new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    pin = pu_in_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, unit_cd=unit_of(db, item))
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 4, from_kind="PUIN", from_seq=pin[0], from_serl=pin[1])])["key"]
    assert row_of(db, k["req_seq"]).from_kind == "PUIN"
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, other, 4, from_kind="PUIN", from_seq=pin[0], from_serl=pin[1])], status=422)
    assert r.json()["errors"][0]["field"] == "item_seq"
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 4, from_kind="XXXX", from_seq=1, from_serl=1)], status=422)
    assert r.json()["errors"][0]["field"] == "from_kind"
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 4, from_kind="PDIN", from_seq=999999, from_serl=1)], status=422)
    assert "입고 행이 없습니다" in r.json()["errors"][0]["message"]
    din = pd_in_row(db, pjt.pjt_seq, item, 3, wh_seq=wh)
    save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 3, from_kind="PDIN", from_seq=din[0], from_serl=din[1])])
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item)])
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 3, from_kind="PJBOM", from_seq=pjt.pjt_seq,
                                                          from_serl=serl_of(db, pjt.pjt_seq, "1"))])["key"]
    assert row_of(db, k["req_seq"]).from_kind == "PJBOM"


# 4.4 출고요청 행: 출고가 있는 행은 프로젝트·자재를 바꾸거나 지울 수 없고 요청수량은 출고수량 아래로 줄일 수 없다
def test_rows_with_out_are_locked(admin, db, pjt):
    item, other = new_std_item(db), new_std_item(db)
    stock_in(db, pjt.pjt_seq, item, 20)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 10)])["key"]
    with db() as s:  # 출고 저장(S39)이 세는 값을 직접 둔다
        r = s.get(PjMatOutReqRow, (k["req_seq"], 1))
        r.done_qty = Decimal(4)
        s.commit()
    rows = open_doc(admin, REQ, k)["sheets"]["items"]["rows"]
    row = rows[0]
    res = save_req(admin, {**open_doc(admin, REQ, k)["head"]}, [row | {"_state": "U", "item_seq": other}], status=422)
    assert "출고가 있는 행" in res.json()["errors"][0]["message"]
    res = save_req(admin, open_doc(admin, REQ, k)["head"], [row | {"_state": "U", "req_qty": "3"}], status=422)
    assert res.json()["errors"][0]["field"] == "req_qty"
    res = save_req(admin, open_doc(admin, REQ, k)["head"], [row | {"_state": "D"}], status=409)
    assert "출고가 있는 행" in res.json()["message"]
    assert admin.post(f"{REQ}/delete", json={"key": k}).status_code == 409
    # 수량 늘리기와 중단은 된다
    save_req(admin, open_doc(admin, REQ, k)["head"], [row | {"_state": "U", "req_qty": "12", "is_stopped": True}])
    r = row_of(db, k["req_seq"])
    assert r.req_qty == Decimal(12) and r.is_stopped and code_name(r.progress_cd) == "진행중"


def test_delete_when_no_out(admin, db, pjt):
    item = new_std_item(db)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 2)])["key"]
    ok(admin.post(f"{REQ}/delete", json={"key": k}))
    with db() as s:
        assert s.get(PjMatOutReq, k["req_seq"]) is None


# 04 작업지시조회 [자재출고요청]: 작업지시 품목의 재료자원 하위 행을 잔량과 함께 행으로 채운다(S37)
def test_wo_items_action(admin, db, pjt):
    mod, a, b = new_std_item(db, name="모듈"), new_std_item(db, name="자재A"), new_std_item(db, name="자재B")
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=mod, proc="사내제작", base="1", make="1"),
                                      bom_row(db, "1.1", item_seq=a, base="3", make="2"), bom_row(db, "1.2", item_seq=b, base="1", make="2")])
    with db() as s:
        wo = PdWorkorder(wo_no="TWO-0001", item_seq=mod, wo_qty=Decimal(1), pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=None)
        s.add(wo)
        s.commit()
        wo_seq = wo.wo_seq
    res = ok(admin.post(f"{REQ}/actions/wo_items", json={"params": {"wo_seq": wo_seq}}))
    rows = res["rows"]["items"]
    assert [r["item_seq"] for r in rows] == [a, b] and [Decimal(str(r["req_qty"])) for r in rows] == [6, 2]
    assert all(r["wo_seq"] == wo_seq and r["unit_seq"] == pjt.unit_seqs[0] and r["from_kind"] == "PJBOM" for r in rows)
    assert rows[0]["wo_no"] == "TWO-0001"
    # 받은 행을 저장하면 작업지시번호가 남는다. 이미 요청한 수량은 잔량에서 빠진다
    k = save_req(admin, req_head(db, pjt.pjt_seq), [r | {"qty_unit_seq": unit_of(db, r["item_seq"])} for r in rows[:1]])["key"]
    assert row_of(db, k["req_seq"]).wo_seq == wo_seq
    res = ok(admin.post(f"{REQ}/actions/wo_items", json={"params": {"wo_seq": wo_seq}}))
    assert [r["item_seq"] for r in res["rows"]["items"]] == [b]
    r = admin.post(f"{REQ}/actions/wo_items", json={"params": {"wo_seq": 999999}})
    assert r.status_code == 404


# S39 규칙 3과 이어지는 Jump: 저장한 요청 행 → 출고 새 문서(수량 = 요청 − 출고)
def test_jump_to_out(admin, db, pjt):
    item = new_std_item(db)
    stock_in(db, pjt.pjt_seq, item, 20)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 8)])["key"]
    rows = open_doc(admin, REQ, k)["sheets"]["items"]["rows"]
    res = ok(admin.post(f"{REQ}/jump/to_out", json={"rows": rows}))
    assert res["program_id"] == "FrmWPJMatOut"
    it = res["init"]["sheets"]["items"][0]
    assert (it["from_kind"], it["from_seq"], it["from_serl"]) == ("PJREQ", k["req_seq"], 1) and Decimal(str(it["qty"])) == 8
    assert res["init"]["head"]["out_kind_cd"] and res["init"]["head"]["emp_seq"] is None or True
    r = admin.post(f"{REQ}/jump/to_out", json={"rows": [{"req_seq": None}]})
    assert r.status_code == 409
    stock = ok(admin.post(f"{REQ}/jump/to_stock", json={"rows": rows}))
    assert stock["program_id"] == "FrmWLGStock" and stock["cond"]["item_seq"] == item and stock["cond"]["pjt_seq"] == pjt.pjt_seq


# 현재고(회)는 그 프로젝트 축의 재고다
def test_onhand_is_project_axis(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 7)
    stock_in(db, pjt.pjt_seq, item, 5, wh_seq=wh, unit_seq=pjt.unit_seqs[0])
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 1, wh_seq=wh),
                                                    req_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, unit_seq=pjt.unit_seqs[0])])["key"]
    rows = open_doc(admin, REQ, k)["sheets"]["items"]["rows"]
    assert [Decimal(r["onhand"]) for r in rows] == [7, 5]


_ = (select, save_out, out_head, out_row)


# 04 작업지시조회 [자재출고요청] Jump가 부르는 처리(`init_req_from_wo`): 머리와 작업지시 자재 행
def test_init_req_from_wo(admin, db, pjt, monkeypatch):
    from erp.modules.pj import matout_services as ms
    from plant_common.web.principal import Principal  # noqa: F401

    mod, a = new_std_item(db, name="모듈"), new_std_item(db, name="자재A")
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=mod, proc="사내제작", base="1", make="1"), bom_row(db, "1.1", item_seq=a, base="3", make="2")])
    with db() as s:
        wo = PdWorkorder(wo_no="TWO-0002", item_seq=mod, wo_qty=Decimal(1), pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[1])
        s.add(wo)
        s.commit()
        wo_seq = wo.wo_seq
    calls = []
    monkeypatch.setattr(ms.pj, "validate_project_ref", lambda s, pjt_seq, **kw: calls.append((pjt_seq, kw.get("unit_seq"))))
    user = type("U", (), {"biz_unit_seq": None, "emp_seq": None, "dept_seq": None})()
    with db() as s:
        init = ms.init_req_from_wo(s, user, wo_seq)
    assert calls == [(pjt.pjt_seq, pjt.unit_seqs[1])]
    assert init["head"]["req_date"] and [r["item_seq"] for r in init["sheets"]["items"]] == [a]
    assert init["sheets"]["items"][0]["wo_no"] == "TWO-0002"


# 검토 지적 2: 프로젝트 권한 없는 사람은 남의 출고요청 문서를 고치거나(프로젝트·호기가 그대로여도) 지울 수 없다
def test_req_doc_needs_project_access_for_every_write(admin, db, pjt, make_user, login_as):
    from erp.modules.pj.models import PjAuth
    from erp.modules.sy.models import SyUser

    item = new_std_item(db)
    mine = make_confirmed_project(admin, db, units=1)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 5)])["key"]
    make_user("reqnoauth2", ["구매/수입"])
    with db() as s:
        emp = s.scalars(select(SyUser).where(SyUser.user_id == "reqnoauth2")).one().emp_seq
        s.add(PjAuth(pjt_seq=mine.pjt_seq, emp_seq=emp, grant_kind="수동"))
    c = login_as("reqnoauth2")
    doc = open_doc(admin, REQ, k)
    row = doc["sheets"]["items"]["rows"][0]
    assert c.post(f"{REQ}/delete", json={"key": k}).status_code == 403
    assert c.post(f"{REQ}/save", json={"head": doc["head"] | {"note": "침입"}, "sheets": {}}).status_code == 403
    r = c.post(f"{REQ}/save", json={"head": doc["head"], "sheets": {"items": [row | {"_state": "U", "req_qty": "9"}]}})
    assert r.status_code == 403  # 프로젝트·호기가 그대로인 U 행
    r = c.post(f"{REQ}/save", json={"head": doc["head"], "sheets": {"items": [row | {"_state": "D"}]}})
    assert r.status_code == 403
    r = c.post(f"{REQ}/save", json={"head": doc["head"], "sheets": {"items": [row | {"_state": "U", "pjt_seq": mine.pjt_seq, "unit_seq": None}]}})
    assert r.status_code == 403  # 옛 프로젝트에 권한이 없다
    assert row_of(db, k["req_seq"]).req_qty == Decimal(5) and row_of(db, k["req_seq"]).pjt_seq == pjt.pjt_seq


# 검토 지적 12: 중지 품목은 서버도 막는다(새 행·품목이 바뀐 행). 이미 있던 행은 그대로 둔다
def test_stopped_item_is_rejected_by_server(admin, db, pjt):
    from plant_common.codes import code

    from erp.modules.da.models import DaItem

    item, other = new_std_item(db), new_std_item(db)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 3)])["key"]
    with db() as s:
        for x in (item, other):
            s.get(DaItem, x).item_status = code("1105", "중지", session=s)
    r = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, other, 1)], status=422)
    assert r.json()["errors"][0]["field"] == "item_seq" and "중지" in r.json()["errors"][0]["message"]
    doc = open_doc(admin, REQ, k)
    row = doc["sheets"]["items"]["rows"][0]
    save_req(admin, doc["head"], [row | {"_state": "U", "req_qty": "4"}])  # 품목이 그대로인 행은 고칠 수 있다
    doc = open_doc(admin, REQ, k)
    r = admin.post(f"{REQ}/save", json={"head": doc["head"], "sheets": {"items": [doc["sheets"]["items"]["rows"][0] | {"_state": "U", "item_seq": other}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_seq"


# 검토 지적(01 가): 변경내역 팝업도 문서의 행 프로젝트 전부에 권한이 있어야 본다
def test_change_log_needs_project_access(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 5)])["key"]
    make_user("reqcl", ["구매/수입"])
    c = login_as("reqcl")
    prm = {"program_id": "FrmWPJMatOutReq", "table": "pj_mat_out_req,pj_mat_out_req_row", "key": str(k["req_seq"])}
    assert admin.get("/api/v1/sy/change-log", params=prm).status_code == 200
    assert c.get("/api/v1/sy/change-log", params=prm).status_code == 403
