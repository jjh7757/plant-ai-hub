"""03 프로젝트 데이터 권한 (8.1절, 1.6절): 요청·품의·발주·납품·입고의 저장·삭제·처리·머리 조회가 권한 없는 프로젝트의 행을 막는다."""

import pytest

from erp.modules.pu.models import PuApproRow, PuPo, PuPoRow, PuReq, PuReqRow

from .pu_helpers import (
    cust, ctx, item, make_appro, make_delv, make_in, make_po, make_request, project, unit_ea, wh,
)

REQ = "/api/v1/pu/FrmWPUPjtReq"
APPRO = "/api/v1/pu/FrmWPUPjtAppro"
APPRO_LIST = "/api/v1/pu/FrmWPUPjtApproList"
PO = "/api/v1/pu/FrmWPUPjtPo"
DELV = "/api/v1/pu/FrmWPUPjtDelv"
IN = "/api/v1/pu/FrmWPUPjtIn"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        return {"pjt": p.pjt_seq, "item": item(s).item_seq, "unit": unit_ea(s).unit_seq, "cust": cust(s).cust_seq}


@pytest.fixture()
def outsider(make_user, login_as):
    """구매/수입 그룹(요청·품의·발주·납품·입고 쓰기)이지만 어떤 프로젝트의 권한도 없는 사용자."""
    make_user("pu_outsider", ["구매/수입"])
    return login_as("pu_outsider")


def q(c, path, key):
    return c.post(f"{path}/query", json={"cond": {}, "key": key})


def _rows(admin, path, key, sheet="items"):
    d = q(admin, path, key).json()
    return d["head"], d["sheets"][sheet]["rows"]


# ---------------------------------------------------------------- 요청


def test_req_outsider_cannot_update_delete_or_read_doc(admin, outsider, db, env):  # 8.1 기존 행의 프로젝트에 권한이 없으면 막는다
    with ctx(), db() as s:
        rk = make_request(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"])
    key = {"req_seq": rk[0]}
    h, rows = _rows(admin, REQ, key)
    row = rows[0]
    r = outsider.post(f"{REQ}/save", json={"head": {**h, "_state": "U"}, "sheets": {"items": [{**row, "_state": "U", "req_qty": "7"}]}})
    assert r.status_code == 403, r.text
    r = outsider.post(f"{REQ}/save", json={"head": {**h, "_state": "U"}, "sheets": {"items": [{**row, "_state": "D"}]}})
    assert r.status_code == 403, r.text
    assert outsider.post(f"{REQ}/delete", json={"key": key}).status_code == 403
    assert q(outsider, REQ, key).status_code == 403  # 머리(금액·번호)도 숨긴다
    got = q(outsider, REQ, None).json()
    assert got["head"] is None or got["head"]["req_seq"] != rk[0]
    with ctx(), db() as s:
        assert s.get(PuReq, rk[0]) is not None and s.get(PuReqRow, rk).req_qty == 100


# ---------------------------------------------------------------- 품의


def test_appro_outsider_cannot_update_delete_or_read_doc(admin, outsider, db, env):
    with ctx(), db() as s:
        ak = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"], confirmed=False)
    key = {"appro_seq": ak[0]}
    h, rows = _rows(admin, APPRO, key)
    row = rows[0]
    r = outsider.post(f"{APPRO}/save", json={"head": {**h, "_state": "U"}, "sheets": {"items": [{**row, "_state": "U", "appro_qty": "7"}]}})
    assert r.status_code == 403, r.text
    r = outsider.post(f"{APPRO}/save", json={"head": {**h, "_state": "U"}, "sheets": {"items": [{**row, "_state": "D"}]}})
    assert r.status_code == 403, r.text
    assert outsider.post(f"{APPRO}/delete", json={"key": key}).status_code == 403
    assert q(outsider, APPRO, key).status_code == 403
    got = q(outsider, APPRO, None).json()
    assert got["head"] is None or got["head"]["appro_seq"] != ak[0]
    r = outsider.post(f"{APPRO}/actions/bulk_apply", json={"rows": [], "head": {**h, "bulk_cur_code": "USD", "bulk_ex_rate": "1300"}, "sheets": {}})
    assert r.status_code == 403, r.text
    with ctx(), db() as s:
        assert s.get(PuApproRow, ak).appro_qty == 100


def test_appro_cancel_confirm_needs_project_access(admin, outsider, db, env):
    with ctx(), db() as s:
        ak = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
    r = outsider.post(f"{APPRO}/actions/cancel_confirm", json={"key": {"appro_seq": ak[0]}, "rows": [], "params": {}})
    assert r.status_code == 403 and "프로젝트" in r.json()["message"], r.text


def test_bulk_po_delete_needs_project_access(admin, outsider, db, env):  # [프로젝트구매발주삭제]도 문서 행 전부에 권한을 건다
    with ctx(), db() as s:
        ak = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        pk = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"], appro_key=ak, bulk=True)
    r = outsider.post(f"{APPRO_LIST}/actions/delete_po", json={"rows": [{"appro_seq": ak[0], "serl": ak[1]}]})
    assert r.status_code == 403 and "프로젝트" in r.json()["message"], r.text
    with ctx(), db() as s:
        assert s.get(PuPo, pk[0]) is not None
    assert admin.post(f"{APPRO_LIST}/actions/delete_po", json={"rows": [{"appro_seq": ak[0], "serl": ak[1]}]}).status_code == 200


# ---------------------------------------------------------------- 발주·납품·입고: 머리 조회와 처리 버튼


def test_po_outsider_cannot_read_head_or_use_actions(admin, outsider, db, env):
    with ctx(), db() as s:
        pk = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
    key = {"po_seq": pk[0]}
    assert q(outsider, PO, key).status_code == 403
    got = q(outsider, PO, None).json()
    assert got["head"] is None or got["head"]["po_seq"] != pk[0]
    r = outsider.post(f"{PO}/actions/current_stock", json={"rows": [{"po_seq": pk[0], "serl": 1, "item_seq": env["item"], "pjt_seq": env["pjt"]}]})
    assert r.status_code == 403, r.text
    r = outsider.post(f"{PO}/actions/split", json={"rows": [{"po_seq": pk[0], "serl": 1}], "params": {"parts": 2}})
    assert r.status_code == 403, r.text


def test_delv_and_in_outsider_cannot_read_head(admin, outsider, db, env):
    with ctx(), db() as s:
        pk = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        dk = make_delv(s, po_key=pk, qty="10", cust_seq=env["cust"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"])
        ik = make_in(s, delv_key=dk, qty="10", cust_seq=env["cust"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"])
    assert q(outsider, DELV, {"delv_seq": dk[0]}).status_code == 403
    assert q(outsider, IN, {"in_seq": ik[0]}).status_code == 403
    r = outsider.post(f"{DELV}/actions/lot_split", json={"rows": [{"delv_seq": dk[0], "serl": 1, "delv_qty": "10"}], "params": {"parts": 2}})
    assert r.status_code == 403, r.text
    assert q(admin, DELV, {"delv_seq": dk[0]}).status_code == 200


_ = (PuPoRow, wh)


# ---------------------------------------------------------------- 같은 행 키를 두 번 보내도 원천 수량을 넘지 않는다 (7.2절)


def test_bulk_po_duplicate_keys_do_not_exceed_appro_qty(admin, db, env):
    with ctx(), db() as s:
        ak = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"], qty="100")
    row = {"appro_seq": ak[0], "serl": ak[1]}
    r = admin.post(f"{APPRO_LIST}/actions/bulk_po", json={"rows": [row, row]})
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        from sqlalchemy import func, select

        total = s.scalar(select(func.sum(PuPoRow.po_qty)).where(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == ak[0]))
        assert total == 100
        assert s.get(PuApproRow, ak).po_qty == 100


def test_init_paths_ignore_duplicate_keys(admin, db, env):
    from erp.modules.pu import appro_services, in_services, po_bulk, po_services
    from plant_common.web import Principal

    with ctx(), db() as s:
        user = Principal(user_seq=1, user_id="admin", is_admin=True, dept_seq=None, emp_seq=None, biz_unit_seq=1)
        rk = make_request(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        init = appro_services.init_from_requests(s, user, [rk, rk])
        assert len(init["sheets"]["items"]) == 1
        ak = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        assert len(po_bulk.init_po_from_appro(s, user, [ak, ak])["sheets"]["items"]) == 1
        pk = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        assert len(po_services.init_delv_from_po(s, user, [pk, pk])["sheets"]["items"]) == 1
        dk = make_delv(s, po_key=pk, qty="10", cust_seq=env["cust"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"])
        assert len(in_services.init_in_from_delv(s, user, [dk, dk])["sheets"]["items"]) == 1
        s.rollback()


def test_document_codehelps_hide_docs_without_accessible_project_rows(db, env, make_user):  # 8.1 코드도움이 전 문서 번호를 내지 않는다
    from plant_common.screen.codehelp import HELPS, HelpRequest
    from plant_common.web import Principal
    from sqlalchemy import select

    from erp.modules.pj.models import PjAuth
    from erp.modules.sy.models import SyUser

    uid = make_user("pu_help", ["구매/수입"])
    with ctx(), db() as s:
        p2 = project(s)
        r1 = make_request(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"])
        r2 = make_request(s, pjt_seq=p2.pjt_seq, item_seq=env["item"], unit_code=env["unit"])
        r3 = make_request(s, pjt_seq=None, item_seq=env["item"], unit_code=env["unit"])  # 프로젝트 없는 요청은 누구나
        a1 = make_appro(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        po1 = make_po(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["cust"])
        d1 = make_delv(s, po_key=po1, qty="1", cust_seq=env["cust"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"])
        i1 = make_in(s, delv_key=d1, qty="1", cust_seq=env["cust"], item_seq=env["item"], unit_code=env["unit"], pjt_seq=env["pjt"])
        emp_seq = s.get(SyUser, uid).emp_seq
        user = Principal(user_seq=uid, user_id="pu_help", is_admin=False, dept_seq=None, emp_seq=emp_seq, biz_unit_seq=1)
        admin_user = Principal(user_seq=1, user_id="admin", is_admin=True, dept_seq=None, emp_seq=None, biz_unit_seq=1)

        def seqs(kind, who):
            return {x[f"{kind}_seq"] for x in HELPS[kind].fn(HelpRequest(session=s, user=who, q="", program_id=None, ctx={}))}

        for kind, key in (("pu_req", r1[0]), ("pu_appro", a1[0]), ("pu_po", po1[0]), ("pu_delv", d1[0]), ("pu_in", i1[0])):
            assert key in seqs(kind, admin_user) and key not in seqs(kind, user)
        assert r3[0] in seqs("pu_req", user) and r2[0] not in seqs("pu_req", user)
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=emp_seq))
        s.flush()
        assert r1[0] in seqs("pu_req", user) and r2[0] not in seqs("pu_req", user)
        s.rollback()
